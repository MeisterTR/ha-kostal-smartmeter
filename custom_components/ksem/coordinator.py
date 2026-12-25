"""Data update coordinators of the Kostal Smartmeter integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from pymodbus.exceptions import ModbusException

from .api import InvalidAuth, KsemClient
from .const import DOMAIN, MODBUS_INTERVAL, SMARTMETER_INTERVAL, WALLBOX_INTERVAL
from .helper import parse_wallbox_state
from .modbus_helper import KsemModbusClient

if TYPE_CHECKING:
    from .number import KsemQuotaNumber
    from .select import KsemMinChargingPowerSelect

_LOGGER = logging.getLogger(__name__)

# Errors of REST calls apart from a rejected login. ValueError covers
# malformed JSON bodies.
REST_ERRORS = (aiohttp.ClientError, TimeoutError, ValueError)
# Optional REST data: logged and shown as "unknown", never fatal
_OPTIONAL_ERRORS = (*REST_ERRORS, InvalidAuth)

type KsemConfigEntry = ConfigEntry[KsemData]


@dataclass
class KsemData:
    """Runtime data of a config entry."""

    client: KsemClient
    modbus_client: KsemModbusClient
    smartmeter: KsemSmartmeterCoordinator
    wallbox: KsemWallboxCoordinator
    modbus: KsemModbusCoordinator
    serial: str
    device_info: DeviceInfo
    # Device registry ID of the meter, parent of the wallbox device
    meter_device_id: str | None = None
    # None until a wallbox is known; helper.wallbox_device_info() fills it
    wallbox_device_info: DeviceInfo | None = None
    # Quota entities ("minpv", "mincharge"), fed by the charge mode WebSocket
    quota_entities: dict[str, KsemQuotaNumber | KsemMinChargingPowerSelect] = field(
        default_factory=dict
    )


def _update_failed(key: str, err: Exception) -> UpdateFailed:
    return UpdateFailed(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders={"error": str(err) or type(err).__name__},
    )


def _auth_failed(err: Exception) -> ConfigEntryAuthFailed:
    return ConfigEntryAuthFailed(
        translation_domain=DOMAIN, translation_key="invalid_auth"
    )


class KsemSmartmeterCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Device usage (CPU, memory) from the REST API."""

    config_entry: KsemConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: KsemConfigEntry, client: KsemClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="ksem_smartmeter",
            update_interval=SMARTMETER_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.get_device_status()
        except InvalidAuth as err:
            raise _auth_failed(err) from err
        except REST_ERRORS as err:
            raise _update_failed("update_failed", err) from err


class KsemWallboxCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Wallbox list, details, state, phase switching and energy flow.

    The wallbox list is required (without it: UpdateFailed); everything else
    is best effort and becomes None ("unknown") when it can't be read.
    """

    config_entry: KsemConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: KsemConfigEntry, client: KsemClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="ksem_wallbox",
            update_interval=WALLBOX_INTERVAL,
        )
        self.client = client
        # The firmware knows the consumer groups, see _battery_usage()
        self._has_consumer_groups = False

    async def _async_update_data(self) -> dict[str, Any]:
        client = self.client
        try:
            evse_list = await client.get_evse_list()
        except InvalidAuth as err:
            raise _auth_failed(err) from err
        except REST_ERRORS as err:
            # A KSEM without an ENECTOR does not run its e-mobility service and
            # answers 502 for good (issue #34). It is asked again with the next
            # update, so a wallbox added later is still found.
            if getattr(err, "status", None) == HTTPStatus.BAD_GATEWAY and not (
                self.data or {}
            ).get("evse"):
                _LOGGER.debug("No wallbox: %s", err)
                return {"evse": []}
            raise _update_failed("wallbox_list_failed", err) from err

        result = []
        for evse in evse_list or []:
            wb = dict(evse)
            wb["state"] = evse.get("state", "")
            uuid = wb.get("uuid")
            main_state, _sub = parse_wallbox_state(wb.get("state") or "")
            main_state = (main_state or "").lower()

            # The list already reports a communication error: skip the details
            if "error" in main_state or main_state == "offline" or not uuid:
                wb["available"] = False
                wb["details"] = None
                result.append(wb)
                continue

            try:
                details = await asyncio.wait_for(
                    client.get_evse_details(uuid), timeout=5.0
                )
            except _OPTIONAL_ERRORS as err:
                _LOGGER.debug("Wallbox details of %s not available: %s", uuid, err)
                wb["available"] = False
                wb["details"] = None
            else:
                wb["available"] = True
                wb["details"] = details
                # Details must not overwrite the list's own state/label/uuid
                for key, value in (details or {}).items():
                    wb.setdefault(key, value)
            result.append(wb)

        # Optional data: None means "unknown", never a made-up default
        try:
            res = await client.get_phase_switching()
            phase_usage = (res or {}).get("phase_usage")
        except _OPTIONAL_ERRORS as err:
            _LOGGER.debug("Phase switching not available: %s", err)
            phase_usage = None
        consumer_groups, config = await self._battery_usage()
        try:
            evse_state = await client.get_evse_state()
        except _OPTIONAL_ERRORS as err:
            _LOGGER.debug("E-mobility state not available: %s", err)
            evse_state = None

        return {
            "evse": result,  # may be empty: system without a wallbox
            "phase_usage_state": phase_usage,
            "consumer_groups": consumer_groups,
            "energyflow_config": config,
            "evse_state": evse_state,
        }

    async def _battery_usage(self) -> tuple[dict | None, dict | None]:
        """Return (consumer groups, old energy flow configuration).

        At most one of them is set. The old setting is only read when the
        firmware does not know the consumer groups: newer firmware (seen on
        2.8.1) still serves it, but ignores it. So a timeout or a server error
        gives "unknown", and once the groups were seen there is no way back.
        """
        client = self.client
        try:
            groups = await client.get_consumer_groups()
        except _OPTIONAL_ERRORS as err:
            _LOGGER.debug("Consumer groups not available: %s", err)
            missing = getattr(err, "status", None) == HTTPStatus.NOT_FOUND
            # No such service: the web server may also answer with a page
            if self._has_consumer_groups or not (
                missing or isinstance(err, ValueError)
            ):
                return None, None
        else:
            if isinstance(groups, dict):
                self._has_consumer_groups = True
                return groups, None
            return None, None
        try:
            return None, await client.get_energyflow_config()
        except _OPTIONAL_ERRORS as err:
            _LOGGER.debug("Energy flow configuration not available: %s", err)
            return None, None


class KsemModbusCoordinator(DataUpdateCoordinator[dict[int, Any]]):
    """Meter and wallbox registers via Modbus TCP, keyed by address."""

    config_entry: KsemConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: KsemConfigEntry,
        modbus_client: KsemModbusClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="ksem_modbus_all",
            update_interval=MODBUS_INTERVAL,
        )
        self.modbus_client = modbus_client

    async def _async_update_data(self) -> dict[int, Any]:
        try:
            return await self.modbus_client.read_all()
        except (OSError, ModbusException) as err:
            raise _update_failed("modbus_failed", err) from err

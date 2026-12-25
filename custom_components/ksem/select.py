"""Charge mode, minimum charging power and phase switching of the wallbox."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta
from typing import Any

import homeassistant.util.dt as dt_util
from aiohttp import WSMsgType
from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import KsemClient, solar_plus_quotas
from .const import DOMAIN
from .coordinator import KsemConfigEntry, KsemData, KsemWallboxCoordinator
from .entity import KsemWallboxEntity, ksem_command
from .helper import first_evse_from_coordinator, setup_wallbox_entities

_LOGGER = logging.getLogger(__name__)

# Writes go to one device: one at a time
PARALLEL_UPDATES = 1

# The KSEM can take up to 3 minutes to actually execute a phase switch.
# Until then we keep showing the just-selected target value optimistically,
# so the 30s coordinator poll doesn't flip the UI back to the old value.
PHASE_SWITCH_PENDING_TIMEOUT = timedelta(seconds=200)

# The charge mode stream only sends on changes. Pings detect a connection
# the KSEM dropped silently; without them the mode would freeze unnoticed.
WS_HEARTBEAT = 55
WS_RECONNECT_DELAY = 30

# Charge mode of the REST API -> option (state key of the translations).
# Time Mode is not a mode of its own: the KSEM sends the mode of the current
# time slot with "controlledby": 1 (0 = set by hand, 2 = tariff). Selecting a
# mode here sends 0 and thereby ends Time Mode, as in the KSEM web interface.
MODE_MAP = {
    "lock": "lock",
    "grid": "power",
    "pv": "solar_pure",
    "hybrid": "solar_plus",
}
REVERSE_MODE_MAP = {v: k for k, v in MODE_MAP.items()}

PHASE_MAP = {0: "three_phases", 1: "one_phase", 2: "automatic"}
REVERSE_PHASE_MAP = {v: k for k, v in PHASE_MAP.items()}

# Minimum charging power of the Solar Plus mode in percent of the maximum.
# The KSEM knows only these steps (Modbus register 41172, web interface:
# Min., 50 %, 75 %, Max.).
MIN_CHARGING_POWER_MAP = {
    0: "minimum",
    50: "percent_50",
    75: "percent_75",
    100: "maximum",
}
REVERSE_MIN_CHARGING_POWER_MAP = {v: k for k, v in MIN_CHARGING_POWER_MAP.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KsemConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the selects."""
    data = entry.runtime_data

    def _entities(_wb: dict, device_info: DeviceInfo) -> list[SelectEntity]:
        min_charge = KsemMinChargingPowerSelect(entry.entry_id, data, device_info)
        # The charge mode WebSocket pushes its value into it
        data.quota_entities["mincharge"] = min_charge
        return [
            KsemChargeModeSelect(entry.entry_id, data, device_info),
            min_charge,
            KsemPhaseSwitchSelect(
                entry.entry_id, data.client, data.wallbox, device_info
            ),
        ]

    setup_wallbox_entities(entry, _entities, async_add_entities)


class KsemPhaseSwitchSelect(KsemWallboxEntity, SelectEntity):
    """Phase switching (only one wallbox)."""

    _attr_translation_key = "phase_switching"
    # Set once, not in daily use: kept out of the controls of auto dashboards
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        entry_id: str,
        client: KsemClient,
        coordinator: KsemWallboxCoordinator,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator, device_info, f"{entry_id}_ksem_phase_switch")
        self._attr_options = list(PHASE_MAP.values())
        self._client = client
        # Target value and when it was selected, until the KSEM confirms it
        self._pending: tuple[int, datetime] | None = None

    @property
    def current_option(self) -> str | None:
        # None = could not be read; showing "3 Phases" then would be a guess
        val = (self.coordinator.data or {}).get("phase_usage_state")

        if self._pending is not None:
            target, since = self._pending
            if val == target:
                # KSEM has picked up the switch -> drop the optimistic value
                self._pending = None
            elif dt_util.utcnow() - since < PHASE_SWITCH_PENDING_TIMEOUT:
                # Switch may still be in progress (up to 3 min) -> keep showing
                # the target value instead of the still-stale coordinator value
                return PHASE_MAP.get(target)
            else:
                _LOGGER.warning(
                    "Phase switch to %s not confirmed after %s, showing actual value",
                    PHASE_MAP.get(target),
                    PHASE_SWITCH_PENDING_TIMEOUT,
                )
                self._pending = None

        return PHASE_MAP.get(val)

    @ksem_command
    async def async_select_option(self, option: str) -> None:
        new_value = REVERSE_PHASE_MAP[option]
        await self._client.set_phase_switching(new_value)

        self._pending = (new_value, dt_util.utcnow())
        self.async_write_ha_state()


class KsemMinChargingPowerSelect(KsemWallboxEntity, SelectEntity):
    """Minimum charging power of the Solar Plus mode.

    Was a number entity with steps of 25 %, which allowed 25 %, a value the
    KSEM does not offer. The value comes from the charge mode WebSocket.
    """

    _attr_translation_key = "min_charging_power"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, entry_id: str, data: KsemData, device_info: DeviceInfo) -> None:
        # Same unique ID as the old number entity
        super().__init__(
            data.wallbox, device_info, f"{entry_id}_ksem_mincharginpowerquota"
        )
        self._attr_options = list(MIN_CHARGING_POWER_MAP.values())
        self._client = data.client
        self._value: int | None = None
        self.update_value(solar_plus_quotas(data.client.last_chargemode)[0])

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        wb = first_evse_from_coordinator(self.coordinator)
        return bool(wb and wb.get("available", True))

    @property
    def current_option(self) -> str | None:
        if self._value is None:
            return None
        return MIN_CHARGING_POWER_MAP.get(self._value)

    @ksem_command
    async def async_select_option(self, option: str) -> None:
        value = REVERSE_MIN_CHARGING_POWER_MAP[option]
        # Refused with ChargeModeUnknown while the charge mode is not known,
        # with SolarPlusNotActive in the other modes
        await self._client.set_charge_mode(mincharginpowerquota=value)
        self._value = value
        self.async_write_ha_state()

    def update_value(self, value: Any) -> None:
        """Take a value from the WebSocket."""
        if value is None:
            return
        self._value = int(value)
        if self._value not in MIN_CHARGING_POWER_MAP:
            _LOGGER.warning(
                "Minimum charging power %s %% from the KSEM is none of %s",
                self._value,
                list(MIN_CHARGING_POWER_MAP),
            )
        if self.hass:  # WebSocket may deliver before the entity is added
            self.async_write_ha_state()


class KsemChargeModeSelect(KsemWallboxEntity, SelectEntity):
    """Charge mode (only one wallbox), pushed by the KSEM over a WebSocket.

    The mode itself comes from the WebSocket; the coordinator only drives
    availability.
    """

    _attr_translation_key = "charge_mode"

    def __init__(self, entry_id: str, data: KsemData, device_info: DeviceInfo) -> None:
        super().__init__(data.wallbox, device_info, f"{entry_id}_ksem_charge_mode")
        self._attr_options = list(MODE_MAP.values())
        self._data = data
        self._client = data.client
        self._api_mode: str | None = None
        self._ws_task: asyncio.Task | None = None
        # Unknown modes already logged: warn once each
        self._unknown_modes: set[str] = set()

    @property
    def current_option(self) -> str | None:
        return MODE_MAP.get(self._api_mode) if self._api_mode else None

    @ksem_command
    async def async_select_option(self, option: str) -> None:
        mode = REVERSE_MODE_MAP[option]
        # With a mode given, set_charge_mode() can't raise ChargeModeUnknown
        await self._client.set_charge_mode(mode=mode)
        self._api_mode = mode
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._ws_task = self.hass.async_create_background_task(
            self._listen_websocket(), f"{DOMAIN} charge mode websocket"
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._ws_task and not self._ws_task.done():
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
        self._ws_task = None
        await super().async_will_remove_from_hass()

    def _handle_ws_message(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        if not (data.get("topic") or "").endswith("chargemode"):
            return

        msg_data = data.get("msg") or {}
        # Cache first: set_charge_mode() relies on it for unchanged values
        self._client.last_chargemode = msg_data

        mode = msg_data.get("mode")
        if mode and mode != self._api_mode:
            _LOGGER.debug("Charge mode from WebSocket: %s", mode)
            if mode not in MODE_MAP and mode not in self._unknown_modes:
                self._unknown_modes.add(mode)
                _LOGGER.warning(
                    "Charge mode %r from the KSEM is unknown and shows as "
                    "unknown; please report it with the active mode in the "
                    "KSEM web interface",
                    mode,
                )
            self._api_mode = mode
            self.async_write_ha_state()

        quotas = self._data.quota_entities
        min_charge, min_pv = solar_plus_quotas(msg_data)
        if "minpv" in quotas and min_pv is not None:
            quotas["minpv"].update_value(min_pv)
        if "mincharge" in quotas and min_charge is not None:
            quotas["mincharge"].update_value(min_charge)

    async def _listen_websocket(self) -> None:
        url = (
            f"ws://{self._client.host}"
            "/api/data-transfer/ws/json/json/local/config/e-mobility/chargemode"
        )
        session = async_get_clientsession(self.hass)
        failures = 0  # warn once per outage, not every 30 s

        while True:
            # The coordinators renew the token every 30 s when it expires
            token = getattr(self._client.token, "access_token", None)
            if not token:
                _LOGGER.debug("No token for the charge mode WebSocket yet, retrying")
                await asyncio.sleep(WS_RECONNECT_DELAY)
                continue

            try:
                async with session.ws_connect(
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    heartbeat=WS_HEARTBEAT,
                ) as ws:
                    await ws.send_str(f"Bearer {token}")
                    if failures:
                        _LOGGER.info("Charge mode WebSocket connected again")
                    failures = 0
                    _LOGGER.debug("Charge mode WebSocket connected")

                    async for msg in ws:
                        if msg.type == WSMsgType.TEXT:
                            try:
                                data = json.loads(msg.data)
                            except ValueError as err:
                                _LOGGER.debug("WebSocket JSON decode error: %s", err)
                                continue
                            self._handle_ws_message(data)
                        elif msg.type == WSMsgType.ERROR:
                            _LOGGER.debug("Charge mode WebSocket error: %s", msg)
                            break
            except Exception as err:  # noqa: BLE001  (CancelledError passes)
                failures += 1
                _LOGGER.log(
                    logging.WARNING if failures == 1 else logging.DEBUG,
                    "Charge mode WebSocket failed (the mode keeps its last value "
                    "until the connection is back): %s",
                    err,
                )

            _LOGGER.debug(
                "Charge mode WebSocket closed, reconnecting in %s s",
                WS_RECONNECT_DELAY,
            )
            await asyncio.sleep(WS_RECONNECT_DELAY)

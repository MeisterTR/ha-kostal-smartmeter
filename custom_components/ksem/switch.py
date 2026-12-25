"""Switches of the wallbox: battery usage during PV, pause charging."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import DEVICE_TYPE_BATTERY, DEVICE_TYPE_EV, KsemClient
from .const import DOMAIN
from .coordinator import (
    KsemConfigEntry,
    KsemModbusCoordinator,
    KsemWallboxCoordinator,
)
from .entity import KsemEntity, KsemWallboxEntity, ksem_command
from .helper import setup_wallbox_entities

# Writes go to one device: one at a time
PARALLEL_UPDATES = 1

# Manufacturer-independent EVSE status (Modbus 49200): paused by the user
EVSE_STATUS = 49200
EVSE_PAUSED_MANUAL = 14
# How long the switch shows the requested state until the KSEM confirms it.
# On the device the EVSE status followed a pause command within about 30 s.
PENDING_SECONDS = 60


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KsemConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switches."""
    data = entry.runtime_data
    coordinator = data.wallbox

    def _entities(_wb: dict, device_info: DeviceInfo) -> list[SwitchEntity]:
        entities: list[SwitchEntity] = [
            BatteryUsageSwitch(coordinator, data.client, device_info, entry.entry_id)
        ]
        entities.extend(
            KsemChargePauseSwitch(
                coordinator,
                data.modbus,
                data.client,
                device_info,
                entry.entry_id,
                evse["uuid"],
            )
            for evse in (coordinator.data or {}).get("evse") or []
            if evse.get("uuid")
        )
        return entities

    setup_wallbox_entities(entry, _entities, async_add_entities)


class BatteryUsageSwitch(KsemWallboxEntity, SwitchEntity):
    """Whether the wallbox may use the home battery.

    In Solar Pure Mode only, or in every mode if the KSEM controls the battery
    (PLENTICORE G3, see README). Unavailable while the KSEM reports no such
    setting.
    """

    _attr_translation_key = "battery_usage_during_pv"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: KsemWallboxCoordinator,
        client: KsemClient,
        device_info: DeviceInfo,
        entry_id: str,
    ) -> None:
        # Unique per config entry, if the integration is installed multiple times
        super().__init__(coordinator, device_info, f"{entry_id}_ksem_battery_usage")
        self._client = client

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data or {}
        if data.get("consumer_groups") is not None:
            wallbox = self._group(DEVICE_TYPE_EV)
            if not wallbox.get("can_use_battery"):
                return None
            return bool(wallbox.get("use_battery"))
        if (config := data.get("energyflow_config")) is not None:
            return bool(config.get("batteryusage", False))
        return None

    def _group(self, device_type: str) -> dict[str, Any]:
        groups = (self.coordinator.data or {}).get("consumer_groups") or {}
        for group in groups.get("consumerGroups") or []:
            if group.get("type") == device_type:
                return group
        return {}

    def _battery_has_priority(self) -> bool:
        """The battery is served first: the KSEM locks the setting to off."""
        groups = (self.coordinator.data or {}).get("consumer_groups") or {}
        if not groups.get("allowsUserPrioritization"):
            return False
        wallbox = self._group(DEVICE_TYPE_EV).get("priority")
        battery = self._group(DEVICE_TYPE_BATTERY).get("priority")
        # The lower number comes first
        return wallbox is not None and battery is not None and battery < wallbox

    async def _set_battery_usage(self, enabled: bool) -> None:
        if enabled and self._battery_has_priority():
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="battery_has_priority"
            )
        # Write where the shown state comes from
        if (self.coordinator.data or {}).get("consumer_groups") is not None:
            await self._client.set_battery_usage(enabled)
        else:
            await self._client.set_battery_usage_legacy(enabled)
        await self.coordinator.async_request_refresh()

    @ksem_command
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_battery_usage(True)

    @ksem_command
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_battery_usage(False)


class KsemChargePauseSwitch(KsemEntity[KsemWallboxCoordinator], SwitchEntity):
    """Pause charging of one wallbox.

    On = the user paused charging. The state comes from the Modbus EVSE
    status (read every 10 s, "paused manually"), not from the REST wallbox
    list: that one is read every 30 s and contains "Paused" for every kind
    of pause, Lock Mode included. With several wallboxes the Modbus block
    belongs to one of them only, so the REST list is used then.

    After a command the switch shows the requested state until the KSEM
    confirms it, at most PENDING_SECONDS; before, it flipped back for up to
    a minute because the first read after the command still had the old
    state.
    """

    _attr_translation_key = "pause_charging"

    def __init__(
        self,
        coordinator: KsemWallboxCoordinator,
        modbus: KsemModbusCoordinator,
        client: KsemClient,
        device_info: DeviceInfo,
        entry_id: str,
        uuid: str,
    ) -> None:
        super().__init__(coordinator, device_info, f"{entry_id}_pause_{uuid}")
        self._modbus = modbus
        self._client = client
        self._uuid = uuid
        # (requested state, monotonic deadline) while a command is unconfirmed
        self._pending: tuple[bool, float] | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._modbus.async_add_listener(self._handle_coordinator_update)
        )

    def _evse(self) -> dict[str, Any] | None:
        for wb in (self.coordinator.data or {}).get("evse") or []:
            if wb.get("uuid") == self._uuid:
                return wb
        return None

    def _reported(self) -> bool | None:
        """The pause state as the KSEM reports it."""
        wb = self._evse()
        if not wb:
            return None
        evses = (self.coordinator.data or {}).get("evse") or []
        code = (self._modbus.data or {}).get(EVSE_STATUS)
        if len(evses) == 1 and self._modbus.last_update_success and code is not None:
            return int(code) == EVSE_PAUSED_MANUAL
        return "Paused" in (wb.get("state") or "")

    @callback
    def _handle_coordinator_update(self) -> None:
        if self._pending is not None:
            wanted, deadline = self._pending
            if self._reported() == wanted or time.monotonic() > deadline:
                self._pending = None
        super()._handle_coordinator_update()

    @property
    def available(self) -> bool:
        return super().available and self._evse() is not None

    @property
    def is_on(self) -> bool | None:
        if self._pending is not None:
            return self._pending[0]
        return self._reported()

    async def _set_pause(self, pause: bool) -> None:
        await self._client.set_pause_charging(self._uuid, pause)
        self._pending = (pause, time.monotonic() + PENDING_SECONDS)
        self.async_write_ha_state()
        await self._modbus.async_request_refresh()
        await self.coordinator.async_request_refresh()

    @ksem_command
    async def async_turn_on(self, **kwargs: Any) -> None:
        # Switch on = pause active
        await self._set_pause(True)

    @ksem_command
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_pause(False)

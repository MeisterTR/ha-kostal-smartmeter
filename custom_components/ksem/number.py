"""PV power quota of the Solar Plus charge mode.

The minimum charging power is a select (see select.py): the KSEM only
accepts four steps.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import KsemClient, solar_plus_quotas
from .coordinator import KsemConfigEntry, KsemWallboxCoordinator
from .entity import KsemWallboxEntity, ksem_command
from .helper import first_evse_from_coordinator, setup_wallbox_entities

# Writes go to one device: one at a time
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KsemConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the quota numbers."""
    data = entry.runtime_data

    def _entities(_wb: dict, device_info: DeviceInfo) -> list[KsemQuotaNumber]:
        min_pv = KsemQuotaNumber(
            data.wallbox,
            data.client,
            device_info,
            f"{entry.entry_id}_ksem_minpvpowerquota",
            key="minpvpowerquota",
            translation_key="min_pv_power",
            # 0-100 % in steps of 10 (Modbus register 41170)
            step=10,
            initial=solar_plus_quotas(data.client.last_chargemode)[1],
        )
        # select.py pushes WebSocket updates into it
        data.quota_entities["minpv"] = min_pv
        return [min_pv]

    setup_wallbox_entities(entry, _entities, async_add_entities)


class KsemQuotaNumber(KsemWallboxEntity, NumberEntity):
    """Quota of the hybrid charge mode in percent.

    The value comes from the charge mode WebSocket (see select.py); the
    coordinator only drives availability. Until the first WebSocket message
    the value is unknown instead of a misleading 0.
    """

    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_unit_of_measurement = PERCENTAGE
    # Set once, not in daily use: kept out of the controls of auto dashboards
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: KsemWallboxCoordinator,
        client: KsemClient,
        device_info: DeviceInfo,
        unique_id: str,
        *,
        key: str,
        translation_key: str,
        step: int,
        initial: Any,
    ) -> None:
        super().__init__(coordinator, device_info, unique_id)
        self._client = client
        self._key = key
        self._attr_translation_key = translation_key
        self._attr_native_step = step
        self._value = int(initial) if initial is not None else None

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        wb = first_evse_from_coordinator(self.coordinator)
        return bool(wb and wb.get("available", True))

    @property
    def native_value(self) -> int | None:
        return self._value

    @ksem_command
    async def async_set_native_value(self, value: float) -> None:
        # Refused with ChargeModeUnknown while the charge mode is not known,
        # with SolarPlusNotActive in the other modes
        await self._client.set_charge_mode(**{self._key: int(value)})
        self._value = int(value)
        self.async_write_ha_state()

    def update_value(self, value: Any) -> None:
        self._value = int(value)
        if self.hass:  # WebSocket may deliver before the entity is added
            self.async_write_ha_state()

"""Vehicle connected and charging, from the EVSE status of the wallbox."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KsemConfigEntry, KsemModbusCoordinator
from .entity import KsemEntity
from .helper import setup_wallbox_entities, wallbox_identifier

# Coordinator entities: no parallel update limit needed
PARALLEL_UPDATES = 0

# Manufacturer-independent EVSE status (Modbus register 49200)
EVSE_STATUS = 49200
EVSE_UNKNOWN = 0
EVSE_NO_VEHICLE = 1
EVSE_CHARGING = 10
# The KSEM does not reach the wallbox or it has a fault: nothing is known
# about the vehicle
EVSE_ERRORS = (20, 21, 22, 24)


@dataclass(frozen=True, kw_only=True)
class KsemBinarySensorDescription(BinarySensorEntityDescription):
    """A binary sensor derived from the EVSE status code."""

    is_on_fn: Callable[[int], bool]


BINARY_SENSORS = (
    KsemBinarySensorDescription(
        key="vehicle_connected",
        translation_key="vehicle_connected",
        device_class=BinarySensorDeviceClass.PLUG,
        is_on_fn=lambda code: code != EVSE_NO_VEHICLE,
    ),
    KsemBinarySensorDescription(
        key="charging",
        translation_key="charging",
        device_class=BinarySensorDeviceClass.BATTERY_CHARGING,
        is_on_fn=lambda code: code == EVSE_CHARGING,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KsemConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    data = entry.runtime_data

    def _entities(wb: dict, device_info: DeviceInfo) -> list[Entity]:
        return [
            KsemEvseBinarySensor(
                data.modbus, description, device_info, wallbox_identifier(wb)
            )
            for description in BINARY_SENSORS
        ]

    setup_wallbox_entities(entry, _entities, async_add_entities)


class KsemEvseBinarySensor(KsemEntity[KsemModbusCoordinator], BinarySensorEntity):
    """On/off state from the EVSE status code; unknown while it is unknown."""

    entity_description: KsemBinarySensorDescription

    def __init__(
        self,
        coordinator: KsemModbusCoordinator,
        description: KsemBinarySensorDescription,
        device_info: DeviceInfo,
        ident: str,
    ) -> None:
        super().__init__(
            coordinator, device_info, f"{ident}_obis_{EVSE_STATUS}_{description.key}"
        )
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        code = (self.coordinator.data or {}).get(EVSE_STATUS)
        if code is None or int(code) in (EVSE_UNKNOWN, *EVSE_ERRORS):
            return None
        return self.entity_description.is_on_fn(int(code))

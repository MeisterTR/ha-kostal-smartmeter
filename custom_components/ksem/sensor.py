"""Sensors of the meter (REST and Modbus) and of the wallbox."""

from __future__ import annotations

import logging
import re
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfInformation,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import slugify

from .coordinator import (
    KsemConfigEntry,
    KsemModbusCoordinator,
    KsemSmartmeterCoordinator,
    KsemWallboxCoordinator,
)
from .entity import KsemEntity, KsemWallboxEntity
from .helper import (
    first_evse_from_coordinator,
    parse_wallbox_state,
    setup_wallbox_entities,
    wallbox_identifier,
)
from .modbus_map import SENSOR_DEFINITIONS

_LOGGER = logging.getLogger(__name__)

# Coordinator entities: no parallel update limit needed
PARALLEL_UPDATES = 0

# Device usage of the meter (REST), keyed by the API field
SMARTMETER_SENSORS = tuple(
    SensorEntityDescription(
        key=key,
        translation_key=translation_key,
        native_unit_of_measurement=unit,
        device_class=device_class,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    )
    for key, translation_key, unit, device_class in (
        ("CpuLoad", "cpu_load", PERCENTAGE, None),
        (
            "CpuTemp",
            "cpu_temperature",
            UnitOfTemperature.CELSIUS,
            SensorDeviceClass.TEMPERATURE,
        ),
        (
            "RamFree",
            "ram_free",
            UnitOfInformation.KILOBYTES,
            SensorDeviceClass.DATA_SIZE,
        ),
        (
            "RamTotal",
            "ram_total",
            UnitOfInformation.KILOBYTES,
            SensorDeviceClass.DATA_SIZE,
        ),
        (
            "FlashAppFree",
            "flash_app_free",
            UnitOfInformation.BYTES,
            SensorDeviceClass.DATA_SIZE,
        ),
        (
            "FlashAppTotal",
            "flash_app_total",
            UnitOfInformation.BYTES,
            SensorDeviceClass.DATA_SIZE,
        ),
        (
            "FlashDataFree",
            "flash_data_free",
            UnitOfInformation.BYTES,
            SensorDeviceClass.DATA_SIZE,
        ),
        (
            "FlashDataTotal",
            "flash_data_total",
            UnitOfInformation.BYTES,
            SensorDeviceClass.DATA_SIZE,
        ),
    )
)

# Units of counters that only grow (resets are detected by HA)
TOTAL_UNITS = ("Wh", "kWh", "VAh", "varh")

_PHASE_NAME = re.compile(r"^(?P<base>.+) (?P<phase>L[123])$")


def modbus_translation(name: str) -> tuple[str, dict[str, str] | None]:
    """Translation key and placeholders for the English name of a register.

    "Voltage L1" -> ("voltage_phase", {"phase": "L1"}), so the three phases
    share one translation.
    """
    if match := _PHASE_NAME.match(name):
        return f"{slugify(match['base'])}_phase", {"phase": match["phase"]}
    return slugify(name), None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KsemConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    data = entry.runtime_data

    entities: list[SensorEntity] = [
        KsemSmartmeterSensor(
            data.smartmeter, description, data.device_info, data.serial
        )
        for description in SMARTMETER_SENSORS
    ]

    entities.extend(
        KsemObisModbusSensor(data.modbus, addr, spec, data.device_info, data.serial)
        for addr, spec in SENSOR_DEFINITIONS.items()
        if spec["device"] != "wallbox"
    )

    async_add_entities(entities)

    def _wallbox_entities(wb: dict, wb_info: DeviceInfo) -> list[SensorEntity]:
        return [
            KsemWallboxSensor(data.wallbox, wb.get("uuid"), wb_info),
            KsemEvseAvailablePowerSensor(data.wallbox, wb_info),
            *(
                KsemEvseChargingPowerSensor(data.wallbox, wb_info, phase)
                for phase in ("l1", "l2", "l3")
            ),
            *(
                KsemObisModbusSensor(
                    data.modbus, addr, spec, wb_info, wallbox_identifier(wb)
                )
                for addr, spec in SENSOR_DEFINITIONS.items()
                if spec["device"] == "wallbox"
            ),
        ]

    setup_wallbox_entities(entry, _wallbox_entities, async_add_entities)


def _evse_state(coordinator: KsemWallboxCoordinator) -> dict[str, Any]:
    return (coordinator.data or {}).get("evse_state") or {}


def _mw_to_w(value: float | None) -> int | None:
    return None if value is None else round(value / 1000)


class KsemSmartmeterSensor(KsemEntity[KsemSmartmeterCoordinator], SensorEntity):
    """CPU and memory of the meter."""

    def __init__(
        self,
        coordinator: KsemSmartmeterCoordinator,
        description: SensorEntityDescription,
        device_info: DeviceInfo,
        serial: str,
    ) -> None:
        super().__init__(
            coordinator, device_info, f"{serial}_{description.key.lower()}"
        )
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return (self.coordinator.data or {}).get(self.entity_description.key)


class KsemEvseAvailablePowerSensor(KsemEntity[KsemWallboxCoordinator], SensorEntity):
    """Charging power the KSEM grants the wallbox (curtailment set point)."""

    _attr_translation_key = "available_charging_power"
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, coordinator: KsemWallboxCoordinator, device_info: DeviceInfo
    ) -> None:
        # Not unique per entry; kept so existing entities stay
        super().__init__(coordinator, device_info, "ksem_evse_available_power")

    @property
    def available(self) -> bool:
        return super().available and bool(_evse_state(self.coordinator))

    @property
    def native_value(self) -> int | None:
        curtail = _evse_state(self.coordinator).get("CurtailmentSetpoint") or {}
        try:
            total_ma = sum(curtail.get(p, 0) for p in ("l1", "l2", "l3"))
        except TypeError:
            return None
        return round((total_ma / 1000) * 230)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = _evse_state(self.coordinator)
        curtail = state.get("CurtailmentSetpoint") or {}
        power = state.get("EvChargingPower") or {}
        grid = state.get("GridPowerLimit") or {}
        pv = state.get("PVPowerLimit") or {}
        return {
            "Curtailment_L1": curtail.get("l1", 0),
            "Curtailment_L2": curtail.get("l2", 0),
            "Curtailment_L3": curtail.get("l3", 0),
            "Curtailment_total": curtail.get("total", 0),
            "ChargingPower_L1": _mw_to_w(power.get("l1", 0)),
            "ChargingPower_L2": _mw_to_w(power.get("l2", 0)),
            "ChargingPower_L3": _mw_to_w(power.get("l3", 0)),
            "ChargingPower_total": _mw_to_w(power.get("total", 0)),
            "OverloadProtectionActive": state.get("OverloadProtectionActive"),
            "GridPowerLimit": grid.get("Power"),
            "GridLimitActive": grid.get("Active"),
            "PVPowerLimit": pv.get("Power"),
            "PVLimitActive": pv.get("Active"),
        }


class KsemEvseChargingPowerSensor(KsemEntity[KsemWallboxCoordinator], SensorEntity):
    """Charging power of one phase from the e-mobility state.

    The KSEM sends mW (api.md and its web interface). On a KSEM G2 the value
    stayed 0 while charging in Power Mode (Dec 2026); the Modbus "Charging
    power" and currents are correct.
    """

    _attr_translation_key = "charging_power_phase"
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    # The Modbus "Charging power" is the verified total
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: KsemWallboxCoordinator, device_info: DeviceInfo, phase: str
    ) -> None:
        super().__init__(coordinator, device_info, f"ksem_evse_charging_power_{phase}")
        self._phase = phase  # "l1", "l2", "l3"
        self._attr_translation_placeholders = {"phase": phase.upper()}

    @property
    def available(self) -> bool:
        return super().available and bool(_evse_state(self.coordinator))

    @property
    def native_value(self) -> Any:
        power = _evse_state(self.coordinator).get("EvChargingPower") or {}
        return _mw_to_w(power.get(self._phase))


class KsemWallboxSensor(KsemWallboxEntity, SensorEntity):
    """Live wallbox state.

    The KSEM REST ``state`` field is a compound value of the form
    ``state<Main>SubState<Sub>``. The sensor state is the *main* part
    (e.g. "Charging", "Finished", "Paused"); the sub-state and the raw
    value are exposed as attributes.
    """

    _attr_translation_key = "wallbox_state"
    # Untranslated KSEM text ("Connected", "Paused" ...): the Modbus "Status"
    # and "EVSE status" show the same, translated. On the device it read
    # "Connected" without a car, so it is not the vehicle state.
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(
        self,
        coordinator: KsemWallboxCoordinator,
        uuid: str | None,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator, device_info, f"{uuid}_state")
        self._uuid = uuid

    def _current_evse(self) -> dict[str, Any] | None:
        """Find this wallbox in the coordinator data (by uuid, else first)."""
        for wb in (self.coordinator.data or {}).get("evse") or []:
            if wb.get("uuid") == self._uuid:
                return wb
        return first_evse_from_coordinator(self.coordinator)

    @property
    def native_value(self) -> str | None:
        """Return the main wallbox state parsed from the compound value."""
        wb = self._current_evse()
        if not wb:
            return None
        main, _sub = parse_wallbox_state(wb.get("state", ""))
        return main or "Unknown"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        wb = self._current_evse()
        raw = wb.get("state", "") if wb else ""
        _main, sub = parse_wallbox_state(raw)
        return {"sub_state": sub, "raw_state": raw or None}


class KsemObisModbusSensor(KsemEntity[KsemModbusCoordinator], SensorEntity):
    """A Modbus register of the meter or the wallbox."""

    def __init__(
        self,
        coordinator: KsemModbusCoordinator,
        address: int,
        spec: dict[str, Any],
        device_info: DeviceInfo,
        ident: str,
    ) -> None:
        super().__init__(coordinator, device_info, f"{ident}_obis_{address}")
        self._address = address
        self._mapping: dict[int, str] | None = spec.get("map")
        key, placeholders = modbus_translation(spec["name"])
        self._attr_translation_key = key
        if placeholders:
            self._attr_translation_placeholders = placeholders
        self._attr_entity_registry_enabled_default = spec.get("enabled_default", True)
        if category := spec.get("entity_category"):
            self._attr_entity_category = EntityCategory(category)

        device_class = spec.get("device_class")
        if device_class == "enum":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = list(self._mapping.values()) if self._mapping else []
            return

        self._attr_device_class = (
            SensorDeviceClass(device_class) if device_class else None
        )
        self._attr_native_unit_of_measurement = spec.get("unit")
        if spec.get("unit") in TOTAL_UNITS:
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        elif device_class or spec.get("unit"):
            self._attr_state_class = SensorStateClass.MEASUREMENT
        # Codes without a unit (charge mode, curtailment flag): no statistics
        if (precision := spec.get("display_precision")) is not None:
            self._attr_suggested_display_precision = precision
        if suggested_unit := spec.get("suggested_unit"):
            self._attr_suggested_unit_of_measurement = suggested_unit

    @property
    def available(self) -> bool:
        # A register the KSEM refuses (its firmware lacks it) is unavailable,
        # not "unknown"
        return super().available and not self.coordinator.modbus_client.is_unsupported(
            self._address
        )

    @property
    def native_value(self) -> Any:
        val = (self.coordinator.data or {}).get(self._address)
        if not self._mapping:
            return val
        if val is None:
            return None
        mapped = self._mapping.get(int(val))
        if mapped is None:
            _LOGGER.warning(
                "%s: unmapped code %s (address %s)",
                self.entity_id,
                val,
                self._address,
            )
            # Return None (HA shows "unknown") instead of an undeclared
            # enum option, which HA would reject and freeze the sensor.
            return None
        return mapped

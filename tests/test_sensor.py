"""Sensor platform."""

import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from custom_components.ksem import sensor as sensor_platform
from custom_components.ksem.modbus_map import SENSOR_DEFINITIONS
from custom_components.ksem.sensor import SMARTMETER_SENSORS, modbus_translation

from .conftest import ALL_PLATFORMS, BASE, DOMAIN, ENTRY_ID, SERIAL, UUID


@pytest.fixture
def platforms() -> list[Platform]:
    return [Platform.SENSOR]


async def _refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_all_sensors(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    """Names, unique IDs, device/state classes, units and values."""
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize(
    ("raw", "state", "sub_state"),
    [
        ("stateChargingSubStateChargingNormal", "Charging", "Charging Normal"),
        ("stateOffline", "Offline", None),
        ("", "Unknown", None),
    ],
)
async def test_wallbox_state(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem,
    evse_list: list[dict],
    freezer: FrozenDateTimeFactory,
    raw: str,
    state: str,
    sub_state: str | None,
) -> None:
    evse_list[0]["state"] = raw
    await _refresh(hass, freezer)
    entity = hass.states.get("sensor.wallbox_raw_state")
    assert entity.state == state
    assert entity.attributes["sub_state"] == sub_state
    assert entity.attributes["raw_state"] == (raw or None)


async def test_wallbox_state_follows_uuid(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem,
    evse_list: list[dict],
    freezer: FrozenDateTimeFactory,
) -> None:
    """With two wallboxes the sensor keeps showing its own one."""
    mock_ksem.get(f"{BASE}/api/evse-kostal/evse/other/details", json={})
    evse_list.insert(
        0, {"label": "Other", "uuid": "other", "state": "stateChargingSubStateX"}
    )
    await _refresh(hass, freezer)
    assert hass.states.get("sensor.wallbox_raw_state").state == "Finished"

    # Own wallbox gone: falls back to the first one listed
    del evse_list[1]
    await _refresh(hass, freezer)
    assert hass.states.get("sensor.wallbox_raw_state").state == "Charging"

    evse_list.clear()
    await _refresh(hass, freezer)
    assert hass.states.get("sensor.wallbox_raw_state").state == STATE_UNAVAILABLE


async def test_available_charging_power(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    evse_state: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    entity = hass.states.get("sensor.wallbox_available_charging_power")
    # 3 x 16 A x 230 V
    assert entity.state == "11040"
    assert entity.attributes["Curtailment_L1"] == 16000
    assert entity.attributes["ChargingPower_total"] == 6900
    assert entity.attributes["PVPowerLimit"] == 4200
    assert entity.attributes["PVLimitActive"] is True
    assert entity.attributes["GridLimitActive"] is False

    evse_state["CurtailmentSetpoint"] = {"l1": 6000}
    await _refresh(hass, freezer)
    assert hass.states.get("sensor.wallbox_available_charging_power").state == "1380"

    evse_state["CurtailmentSetpoint"] = {"l1": "broken", "l2": 1}
    await _refresh(hass, freezer)
    assert (
        hass.states.get("sensor.wallbox_available_charging_power").state
        == STATE_UNKNOWN
    )

    evse_state.clear()
    await _refresh(hass, freezer)
    assert (
        hass.states.get("sensor.wallbox_available_charging_power").state
        == STATE_UNAVAILABLE
    )
    assert hass.states.get("sensor.wallbox_charging_power_l1").state == (
        STATE_UNAVAILABLE
    )


async def test_charging_power_per_phase(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    evse_state: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    assert hass.states.get("sensor.wallbox_charging_power_l2").state == "2300"
    evse_state["EvChargingPower"] = {"l1": 9600}  # mW
    await _refresh(hass, freezer)
    assert hass.states.get("sensor.wallbox_charging_power_l1").state == "10"
    assert hass.states.get("sensor.wallbox_charging_power_l2").state == STATE_UNKNOWN


async def test_enum_unmapped_code(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: AsyncMock,
    modbus_data: dict,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An unknown code shows unknown instead of breaking the enum sensor."""
    assert hass.states.get("sensor.wallbox_status").state == "connected"
    modbus_data[49206] = 99
    modbus_data[49200] = None
    await _refresh(hass, freezer)
    assert hass.states.get("sensor.wallbox_status").state == STATE_UNKNOWN
    assert hass.states.get("sensor.wallbox_evse_status").state == STATE_UNKNOWN
    assert "unmapped code 99 (address 49206)" in caplog.text


async def test_missing_values_unknown(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A register that was not read is unknown, the others keep working."""
    mock_modbus.read_all.return_value = {0: 1.5}
    await _refresh(hass, freezer)
    assert hass.states.get("sensor.smartmeter_active_power_import").state == "1.5"
    assert hass.states.get("sensor.smartmeter_active_power_export").state == (
        STATE_UNKNOWN
    )


async def test_unsupported_register_unavailable(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A register the KSEM refuses as unknown is unavailable, not unknown."""
    mock_modbus.is_unsupported.side_effect = lambda address: address == 49202
    await _refresh(hass, freezer)
    assert hass.states.get("sensor.wallbox_error_code").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.wallbox_status").state == "connected"


@pytest.mark.parametrize(
    ("domain", "unique_id", "object_id"),
    [
        (SENSOR_DOMAIN, f"{SERIAL}_obis_49206", "enector_status"),
        (
            NUMBER_DOMAIN,
            f"{ENTRY_ID}_ksem_mincharginpowerquota",
            "wallbox_min_charging_power",
        ),
    ],
)
async def test_old_entities_removed(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_ksem,
    mock_modbus,
    mock_websocket,
    entity_registry: er.EntityRegistry,
    domain: str,
    unique_id: str,
    object_id: str,
) -> None:
    """Replaced entities of earlier releases are removed.

    Wallbox values no longer go to the meter; the min charging power number is
    now a select.
    """
    mock_config_entry.add_to_hass(hass)
    old = entity_registry.async_get_or_create(
        domain,
        DOMAIN,
        unique_id,
        config_entry=mock_config_entry,
        suggested_object_id=object_id,
    )
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get(old.entity_id) is None
    assert hass.states.get(old.entity_id) is None


@pytest.mark.default_entities
async def test_disabled_by_default(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Rarely used values are created disabled, the main ones enabled."""
    entries = er.async_entries_for_config_entry(
        entity_registry, init_integration.entry_id
    )
    disabled = {e.entity_id for e in entries if e.disabled_by}
    assert all(
        e.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        for e in entries
        if e.disabled_by
    )
    for entity_id in (
        "sensor.smartmeter_cpu_load",
        "sensor.smartmeter_voltage_l1",
        "sensor.smartmeter_reactive_power_import",
        "sensor.smartmeter_active_energy_import_l2",
        "sensor.smartmeter_power_factor",
        "sensor.wallbox_charging_power_l1",
        "sensor.wallbox_maximum_supported_current",
        "sensor.wallbox_max_charging_current_limit_l1",
        "sensor.smartmeter_active_charge_mode",
        "sensor.wallbox_raw_state",
    ):
        assert entity_id in disabled, entity_id
    for entity_id in (
        "sensor.smartmeter_active_power_import",
        "sensor.smartmeter_active_energy_export",
        "sensor.smartmeter_home_consumption",
        "sensor.wallbox_charging_power",
        "sensor.wallbox_charging_current_l1",
        "sensor.wallbox_available_charging_power",
        "sensor.wallbox_error_code",
        "select.wallbox_charge_mode",
        "switch.wallbox_pause_charging",
    ):
        assert entity_id not in disabled, entity_id
    # Modbus, device usage, REST phases, REST raw state
    assert len(disabled) == 62 + 8 + 3 + 1


def test_every_name_translated() -> None:
    """Each translation key in use has an English and a German name.

    The English names are those of earlier releases (except "Raw state"),
    so entity IDs of new English installations stay the same.
    """
    base = Path(sensor_platform.__file__).parent
    en = json.loads((base / "translations" / "en.json").read_text())
    de = json.loads((base / "translations" / "de.json").read_text())
    strings = json.loads((base / "strings.json").read_text())
    assert strings == en
    for spec in SENSOR_DEFINITIONS.values():
        key, placeholders = modbus_translation(spec["name"])
        name = en["entity"]["sensor"][key]["name"].format(**(placeholders or {}))
        assert name == spec["name"]
        assert key in de["entity"]["sensor"]
        # Every state of an enum sensor has a name in both languages
        for state in (spec.get("map") or {}).values():
            for lang in (en, de):
                assert state in lang["entity"]["sensor"][key]["state"], (key, state)
    for description in SMARTMETER_SENSORS:
        assert description.translation_key in de["entity"]["sensor"]
    assert de["entity"].keys() == en["entity"].keys()
    for platform, names in en["entity"].items():
        assert names.keys() == de["entity"][platform].keys(), platform
        for key, entry in names.items():
            assert entry.get("state", {}).keys() == (
                de["entity"][platform][key].get("state", {}).keys()
            ), key
    assert de["exceptions"].keys() == en["exceptions"].keys()


@pytest.mark.parametrize("platforms", [ALL_PLATFORMS])
async def test_unique_ids_stable(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Unique IDs of earlier releases must not change (history, entity IDs)."""
    expected = {
        "sensor.smartmeter_cpu_load": "71234567_cpuload",
        "sensor.smartmeter_active_power_import": "71234567_obis_0",
        "sensor.wallbox_status": f"wallbox-{UUID}_obis_49206",
        "select.wallbox_min_charging_power": f"{ENTRY_ID}_ksem_mincharginpowerquota",
        "sensor.wallbox_raw_state": f"{UUID}_state",
        "sensor.wallbox_available_charging_power": "ksem_evse_available_power",
        "sensor.wallbox_charging_power_l1": "ksem_evse_charging_power_l1",
    }
    for entity_id, unique_id in expected.items():
        assert entity_registry.async_get(entity_id).unique_id == unique_id

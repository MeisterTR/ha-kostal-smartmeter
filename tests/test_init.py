"""Setup, unload and the coordinators."""

from datetime import timedelta
from unittest.mock import AsyncMock

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    load_json_array_fixture,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.ksem import async_remove_config_entry_device

from .conftest import BASE, DOMAIN, SERIAL, UUID, mock_response, register_ksem


def _calls(aioclient_mock: AiohttpClientMocker, path: str) -> int:
    return sum(1 for c in aioclient_mock.mock_calls if c[1].path == path)


async def _refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let all three coordinators poll once more."""
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: AsyncMock,
) -> None:
    entry = init_integration
    assert entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    mock_modbus.disconnect.assert_awaited_once()


async def test_devices(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    entry_id = init_integration.entry_id
    devices = dr.async_entries_for_config_entry(device_registry, entry_id)
    assert len(devices) == 2
    meter = device_registry.async_get_device_by_identifier((DOMAIN, SERIAL), entry_id)
    wallbox = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"wallbox-{UUID}"), entry_id
    )
    assert meter.name == "Smartmeter"
    assert meter.manufacturer == "Kostal"
    assert meter.model == "KSEM"
    assert meter.hw_version == "G2"
    assert meter.sw_version == "2.6.1"
    assert meter.serial_number == SERIAL
    assert meter.configuration_url == "http://10.0.0.60"
    assert meter.connections == {(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff")}

    assert wallbox.name == "Wallbox"
    assert wallbox.model == "ac-3_7_11"
    assert wallbox.serial_number == "WB123"
    assert wallbox.sw_version == "FW: 2023.21"
    assert wallbox.via_device_id == meter.id

    # Every wallbox entity, from all platforms, sits on that one device
    on_wallbox = {
        e.entity_id for e in er.async_entries_for_device(entity_registry, wallbox.id)
    }
    assert {
        "sensor.wallbox_raw_state",
        "sensor.wallbox_status",
        "sensor.wallbox_charging_power",
        "select.wallbox_charge_mode",
        "number.wallbox_min_pv_power",
        "switch.wallbox_pause_charging",
        "switch.wallbox_battery_usage_during_pv",
    } <= on_wallbox
    ids = [
        e.entity_id
        for e in er.async_entries_for_config_entry(
            entity_registry, init_integration.entry_id
        )
    ]
    assert len(ids) == len(set(ids))
    assert not [i for i in ids if i.endswith("_2")]


async def test_details_do_not_overwrite_list(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """The details' own state/label must not replace those of the list."""
    coordinator = init_integration.runtime_data.wallbox
    wb = coordinator.data["evse"][0]
    assert wb["state"] == "stateFinishedSubStateChargingEnabled"
    assert wb["label"] == "Wallbox"
    assert wb["serial"] == "WB123"
    assert hass.states.get("sensor.wallbox_raw_state").state == "Finished"


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (TimeoutError(), ConfigEntryState.SETUP_RETRY),
        (aiohttp.ClientError(), ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_unreachable_retries(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus: AsyncMock,
    exc: Exception,
    expected: ConfigEntryState,
) -> None:
    aioclient_mock.post(f"{BASE}/api/web-login/token", exc=exc)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is expected


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_wrong_password_fails_for_good(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus: AsyncMock,
    status: int,
) -> None:
    aioclient_mock.post(f"{BASE}/api/web-login/token", status=status)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    _assert_reauth_started(hass, mock_config_entry)


def _assert_reauth_started(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]
    assert flows[0]["context"]["entry_id"] == entry.entry_id


async def test_password_changed_while_running(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The KSEM rejects the token and the login: ask for the new password."""
    mock_ksem.clear_requests()
    mock_ksem.post(f"{BASE}/api/web-login/token", status=401)
    mock_ksem.get(f"{BASE}/api/device-settings/deviceusage", status=401)
    mock_ksem.get(f"{BASE}/api/e-mobility/evselist", status=401)
    await _refresh(hass, freezer)
    _assert_reauth_started(hass, init_integration)


async def test_smartmeter_status_failure_retries(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus: AsyncMock,
    mock_websocket,
) -> None:
    mock_ksem.clear_requests()
    mock_ksem.post(
        f"{BASE}/api/web-login/token",
        json={"access_token": "tok", "expires_in": 3600},
    )
    mock_ksem.get(f"{BASE}/api/device-settings", json={"Serial": SERIAL})
    mock_ksem.get(f"{BASE}/api/device-settings/deviceusage", status=503)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.parametrize("device_settings", [{}])
async def test_no_serial_no_mac(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Without serial the entry ID keeps the identifiers valid."""
    entry = init_integration
    entry_id = entry.entry_id
    assert entry.state is ConfigEntryState.LOADED
    meter = device_registry.async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry_id
    )
    assert meter is not None
    assert meter.connections == set()
    wallbox = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"wallbox-{UUID}"), entry_id
    )
    assert wallbox.via_device_id == meter.id


@pytest.mark.parametrize("evse_list", [[]])
async def test_system_without_wallbox(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    devices = dr.async_entries_for_config_entry(
        device_registry, init_integration.entry_id
    )
    assert [d.name for d in devices] == ["Smartmeter"]
    domains = {
        e.domain
        for e in er.async_entries_for_config_entry(
            entity_registry, init_integration.entry_id
        )
    }
    assert domains == {"sensor"}
    # No wallbox values that never get a state (issue #34)
    assert hass.states.get("sensor.smartmeter_charging_power") is None
    assert hass.states.get("binary_sensor.smartmeter_vehicle_connected") is None
    assert hass.states.get("sensor.wallbox_raw_state") is None


@pytest.mark.parametrize(
    "evse_list",
    [
        [{"label": "Wallbox", "uuid": UUID, "state": "stateOffline"}],
        [{"label": "Wallbox", "uuid": UUID, "state": "stateCommunicationError"}],
        [{"label": "Wallbox", "state": "stateConnected"}],
    ],
    ids=["offline", "error", "no-uuid"],
)
async def test_details_skipped(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
) -> None:
    """Offline/broken wallboxes are not asked for details."""
    assert _calls(mock_ksem, f"/api/evse-kostal/evse/{UUID}/details") == 0
    coordinator = init_integration.runtime_data.wallbox
    wb = coordinator.data["evse"][0]
    assert wb["available"] is False
    assert wb["details"] is None
    assert hass.states.get("number.wallbox_min_pv_power").state == STATE_UNAVAILABLE


@pytest.mark.parametrize("exc", [TimeoutError(), aiohttp.ClientError(), ValueError()])
async def test_details_failure_marks_wallbox_unavailable(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus: AsyncMock,
    mock_websocket,
    exc: Exception,
) -> None:
    aioclient_mock.get(f"{BASE}/api/evse-kostal/evse/{UUID}/details", exc=exc)
    register_ksem(
        aioclient_mock,
        evse_list=[{"label": "Wallbox", "uuid": UUID, "state": "stateConnected"}],
    )
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    coordinator = mock_config_entry.runtime_data.wallbox
    wb = coordinator.data["evse"][0]
    assert wb["available"] is False
    assert wb["details"] is None
    # The list itself is fine, so the state sensor still works
    assert hass.states.get("sensor.wallbox_raw_state").state == "Connected"
    assert hass.states.get("switch.wallbox_pause_charging").state == "off"
    assert hass.states.get("number.wallbox_min_pv_power").state == STATE_UNAVAILABLE


@pytest.mark.parametrize("exc", [TimeoutError(), aiohttp.ClientError(), ValueError()])
async def test_optional_data_unknown_not_guessed(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus: AsyncMock,
    mock_websocket,
    exc: Exception,
) -> None:
    """Failing optional calls give unknown/unavailable, never a default."""
    for path in (
        "/api/e-mobility/config/phaseswitching",
        "/api/flow-control/limit-receiver-groups",
        "/api/kostal-energyflow/configuration",
        "/api/e-mobility/state",
    ):
        aioclient_mock.get(f"{BASE}{path}", exc=exc)
    register_ksem(
        aioclient_mock,
        evse_list=[{"label": "Wallbox", "uuid": UUID, "state": "stateConnected"}],
    )
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get("select.wallbox_phase_switching").state == STATE_UNKNOWN
    assert (
        hass.states.get("switch.wallbox_battery_usage_during_pv").state
        == STATE_UNAVAILABLE
    )
    assert (
        hass.states.get("sensor.wallbox_available_charging_power").state
        == STATE_UNAVAILABLE
    )
    assert hass.states.get("sensor.wallbox_charging_power_l1").state == (
        STATE_UNAVAILABLE
    )


@pytest.mark.parametrize("status", [500, 502])
async def test_wallbox_appears_later(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus: AsyncMock,
    mock_websocket,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    freezer: FrozenDateTimeFactory,
    status: int,
) -> None:
    """Wallbox entities are added once, as soon as the KSEM lists the wallbox."""
    evse_list = load_json_array_fixture("evselist.json")
    listed = False

    async def _evselist(method, url, data):
        if listed:
            return mock_response("get", url.path, json=evse_list)
        return mock_response("get", url.path, status=status)

    aioclient_mock.get(f"{BASE}/api/e-mobility/evselist", side_effect=_evselist)
    register_ksem(aioclient_mock)

    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.wallbox_raw_state") is None
    assert hass.states.get("select.wallbox_charge_mode") is None

    listed = True
    await _refresh(hass, freezer)
    await _refresh(hass, freezer)

    assert hass.states.get("sensor.wallbox_raw_state").state == "Finished"
    assert hass.states.get("select.wallbox_charge_mode") is not None
    # The late wallbox device is linked to the meter as well
    entry_id = mock_config_entry.entry_id
    meter = device_registry.async_get_device_by_identifier((DOMAIN, SERIAL), entry_id)
    wallbox = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"wallbox-{UUID}"), entry_id
    )
    assert wallbox.via_device_id == meter.id
    assert hass.states.get("number.wallbox_min_pv_power") is not None
    assert hass.states.get("switch.wallbox_pause_charging") is not None
    ids = [
        e.entity_id
        for e in er.async_entries_for_config_entry(
            entity_registry, mock_config_entry.entry_id
        )
    ]
    assert len(ids) == len(set(ids))
    assert not [i for i in ids if i.endswith("_2")]

    # The listeners are gone after unload: no more polling
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    before = len(aioclient_mock.mock_calls)
    await _refresh(hass, freezer)
    assert len(aioclient_mock.mock_calls) == before


async def test_coordinator_failures_make_entities_unavailable(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    mock_modbus: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    assert hass.states.get("sensor.smartmeter_cpu_load").state == "12"
    mock_ksem.clear_requests()
    mock_ksem.post(f"{BASE}/api/web-login/token", exc=aiohttp.ClientError())
    mock_modbus.read_all.side_effect = ConnectionError("down")
    await _refresh(hass, freezer)

    for entity_id in (
        "sensor.smartmeter_cpu_load",
        "sensor.wallbox_raw_state",
        "sensor.smartmeter_active_power_import",
        "select.wallbox_charge_mode",
        "switch.wallbox_pause_charging",
    ):
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE, entity_id


async def test_modbus_down_at_setup(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus: AsyncMock,
    mock_websocket,
) -> None:
    """Modbus failing must not block setup; only Modbus entities go unavailable."""
    mock_modbus.read_all.side_effect = ConnectionError("no modbus")
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert (
        hass.states.get("sensor.smartmeter_active_power_import").state
        == STATE_UNAVAILABLE
    )
    assert hass.states.get("sensor.wallbox_evse_status").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.wallbox_raw_state").state == "Finished"


async def test_remove_device(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Only a wallbox the KSEM no longer lists can be removed."""
    entry = init_integration
    meter = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL), entry.entry_id
    )
    wallbox = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"wallbox-{UUID}"), entry.entry_id
    )
    old = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "wallbox-gone")}
    )
    assert not await async_remove_config_entry_device(hass, entry, meter)
    assert not await async_remove_config_entry_device(hass, entry, wallbox)
    assert await async_remove_config_entry_device(hass, entry, old)


async def test_no_emobility_service_is_no_error(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A KSEM without an ENECTOR answers 502: nothing in the log (issue #34)."""
    aioclient_mock.get(f"{BASE}/api/e-mobility/evselist", status=502)
    register_ksem(aioclient_mock)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.runtime_data.wallbox.last_update_success
    assert not [
        r for r in caplog.records if "ksem" in r.name and r.levelname == "ERROR"
    ]


async def test_wallbox_lost_with_502_is_unavailable(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """With a known wallbox a 502 is a failure, not "no wallbox"."""
    mock_ksem.clear_requests()
    mock_ksem.get(f"{BASE}/api/e-mobility/evselist", status=502)
    register_ksem(mock_ksem)
    await _refresh(hass, freezer)
    assert hass.states.get("select.wallbox_charge_mode").state == STATE_UNAVAILABLE


async def test_old_entry_gets_unique_id(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_modbus: AsyncMock,
    mock_websocket,
) -> None:
    """Entries of 0.4.0 have none; reauth and reconfigure need it."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={"host": "10.0.0.60", "password": "pw"}, unique_id=None
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.unique_id == SERIAL

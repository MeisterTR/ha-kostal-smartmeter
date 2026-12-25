"""Switch platform: pause charging, battery usage during PV."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)
from syrupy.assertion import SnapshotAssertion

from .conftest import BASE, UUID, register_ksem

PAUSE = "switch.wallbox_pause_charging"
BATTERY = "switch.wallbox_battery_usage_during_pv"


@pytest.fixture
def platforms() -> list[Platform]:
    return [Platform.SWITCH]


async def _refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _call(hass: HomeAssistant, service: str, entity_id: str) -> None:
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


def _last_put(aioclient_mock: AiohttpClientMocker, path: str):
    return [
        c for c in aioclient_mock.mock_calls if c[0] == "PUT" and c[1].path == path
    ][-1]


async def test_all_switches(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize(
    ("service", "pause"), [(SERVICE_TURN_ON, True), (SERVICE_TURN_OFF, False)]
)
async def test_pause_charging(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    service: str,
    pause: bool,
) -> None:
    before = len(mock_ksem.mock_calls)
    await _call(hass, service, PAUSE)
    await hass.async_block_till_done()
    put = _last_put(mock_ksem, f"/api/e-mobility/evse/{UUID}/setcharging")
    assert put[2] == {"pause": pause}
    # and the state is read back right away
    paths = [c[1].path for c in mock_ksem.mock_calls[before:]]
    assert "/api/e-mobility/evselist" in paths


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (14, STATE_ON),  # paused manually
        (17, STATE_OFF),  # Lock Mode: paused, but not by the user
        (15, STATE_OFF),  # waiting for the charge to start
        (10, STATE_OFF),  # charging
    ],
)
async def test_pause_state_from_evse_status(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    modbus_data: dict,
    evse_list: list,
    freezer: FrozenDateTimeFactory,
    code: int,
    expected: str,
) -> None:
    """One wallbox: the Modbus EVSE status decides, not the REST state."""
    evse_list[0]["state"] = "statePausedSubStateLockMode"
    modbus_data[49200] = code
    await _refresh(hass, freezer)
    assert hass.states.get(PAUSE).state == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("statePausedSubStateManual", STATE_ON),
        ("stateChargingSubStatePausedByUser", STATE_ON),
        ("stateCharging", STATE_OFF),
        ("", STATE_OFF),
    ],
)
async def test_pause_state_from_rest_without_modbus(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    modbus_data: dict,
    evse_list: list,
    freezer: FrozenDateTimeFactory,
    raw: str,
    expected: str,
) -> None:
    """Without an EVSE status the REST list is used."""
    del modbus_data[49200]
    evse_list[0]["state"] = raw
    await _refresh(hass, freezer)
    assert hass.states.get(PAUSE).state == expected


async def test_pause_state_from_rest_with_two_wallboxes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    modbus_data: dict,
    evse_list: list,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The Modbus block belongs to one wallbox only: REST decides then."""
    modbus_data[49200] = 14
    evse_list[0]["state"] = "stateCharging"
    # offline: the coordinator skips its details, which the mock doesn't have
    evse_list.append({"label": "Second", "uuid": "second", "state": "stateOffline"})
    await _refresh(hass, freezer)
    assert hass.states.get(PAUSE).state == STATE_OFF


async def test_pause_shows_request_until_confirmed(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    modbus_data: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    """After a command the requested state stays until the KSEM confirms it.

    Before, the first read after the command still had the old state and the
    switch flipped back for up to a minute.
    """
    modbus_data[49200] = 10
    await _call(hass, SERVICE_TURN_ON, PAUSE)
    assert hass.states.get(PAUSE).state == STATE_ON
    # the KSEM has not switched yet: still shown as requested
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(PAUSE).state == STATE_ON
    # confirmed: from now on the reported state counts again
    modbus_data[49200] = 14
    await _refresh(hass, freezer)
    assert hass.states.get(PAUSE).state == STATE_ON
    modbus_data[49200] = 10
    await _refresh(hass, freezer)
    assert hass.states.get(PAUSE).state == STATE_OFF


async def test_pause_request_expires(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    modbus_data: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A command the KSEM never confirms is no longer shown after 60 s."""
    modbus_data[49200] = 17  # Lock Mode: a pause does not show as manual
    await _call(hass, SERVICE_TURN_ON, PAUSE)
    assert hass.states.get(PAUSE).state == STATE_ON
    await _refresh(hass, freezer)
    assert hass.states.get(PAUSE).state == STATE_ON
    await _refresh(hass, freezer)
    assert hass.states.get(PAUSE).state == STATE_OFF


async def test_pause_unavailable_when_wallbox_gone(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    evse_list: list,
    freezer: FrozenDateTimeFactory,
) -> None:
    evse_list[0]["uuid"] = "replaced"
    evse_list[0]["state"] = "stateOffline"
    await _refresh(hass, freezer)
    assert hass.states.get(PAUSE).state == STATE_UNAVAILABLE


GROUPS = "/api/flow-control/limit-receiver-groups"
LEGACY = "/api/kostal-energyflow/configuration"


def _gets(aioclient_mock: AiohttpClientMocker, path: str) -> int:
    return sum(c[0] == "GET" and c[1].path == path for c in aioclient_mock.mock_calls)


@pytest.mark.parametrize(
    ("service", "enabled"), [(SERVICE_TURN_ON, True), (SERVICE_TURN_OFF, False)]
)
async def test_battery_usage(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    consumer_groups: dict,
    freezer: FrozenDateTimeFactory,
    service: str,
    enabled: bool,
) -> None:
    assert hass.states.get(BATTERY).state == STATE_ON
    await _call(hass, service, BATTERY)
    put = _last_put(mock_ksem, "/api/flow-control/config/battery-usage")
    assert put[2] == {"type": "DEVICE_TYPE_ELECTRIC_VEHICLE", "use_battery": enabled}
    # The setting firmware 2.8.1 ignores is neither written nor read
    assert not [c for c in mock_ksem.mock_calls if c[1].path.startswith(LEGACY)]

    consumer_groups["consumerGroups"][0]["use_battery"] = False
    await _refresh(hass, freezer)
    assert hass.states.get(BATTERY).state == STATE_OFF


async def test_battery_usage_not_offered(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    consumer_groups: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Unavailable where the KSEM web interface hides the setting, too."""
    consumer_groups["consumerGroups"][0]["can_use_battery"] = False
    await _refresh(hass, freezer)
    assert hass.states.get(BATTERY).state == STATE_UNAVAILABLE

    del consumer_groups["consumerGroups"][0]
    await _refresh(hass, freezer)
    assert hass.states.get(BATTERY).state == STATE_UNAVAILABLE

    consumer_groups["consumerGroups"] = None
    await _refresh(hass, freezer)
    assert hass.states.get(BATTERY).state == STATE_UNAVAILABLE


async def test_battery_usage_refused_while_battery_has_priority(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    consumer_groups: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The KSEM web interface locks the setting then (seen on 2.8.1)."""
    wallbox, battery = consumer_groups["consumerGroups"]
    consumer_groups["allowsUserPrioritization"] = True
    wallbox.update(priority=1, use_battery=False)
    battery["priority"] = 0
    await _refresh(hass, freezer)
    assert hass.states.get(BATTERY).state == STATE_OFF

    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, SERVICE_TURN_ON, BATTERY)
    assert err.value.translation_key == "battery_has_priority"
    assert not [c for c in mock_ksem.mock_calls if c[0] == "PUT"]

    # Wallbox first: allowed again
    wallbox["priority"], battery["priority"] = 0, 1
    await _refresh(hass, freezer)
    await _call(hass, SERVICE_TURN_ON, BATTERY)
    put = _last_put(mock_ksem, "/api/flow-control/config/battery-usage")
    assert put[2]["use_battery"] is True


async def _setup_switch(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    with patch("custom_components.ksem.PLATFORMS", [Platform.SWITCH]):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    "answer",
    [{"status": 404}, {"text": "<!DOCTYPE html>"}],
    ids=["not-found", "web-page"],
)
@pytest.mark.parametrize(
    ("config", "state"),
    [({"batteryusage": True}, STATE_ON), ({}, STATE_OFF)],
)
async def test_battery_usage_old_firmware(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus,
    mock_websocket,
    answer: dict,
    config: dict,
    state: str,
) -> None:
    """Firmware without consumer groups: the old setting is used."""
    aioclient_mock.get(f"{BASE}{GROUPS}", **answer)
    aioclient_mock.get(f"{BASE}{LEGACY}", json=config)
    register_ksem(aioclient_mock)
    await _setup_switch(hass, mock_config_entry)
    assert hass.states.get(BATTERY).state == state

    for service, body in ((SERVICE_TURN_ON, "true"), (SERVICE_TURN_OFF, "false")):
        await _call(hass, service, BATTERY)
        put = _last_put(aioclient_mock, f"{LEGACY}/batteryusage")
        assert put[2] == body
        assert put[3]["Content-Type"] == "text/plain"


@pytest.mark.parametrize(
    "answer",
    [{"exc": TimeoutError()}, {"status": 503}, {"json": []}],
    ids=["timeout", "http-503", "unexpected"],
)
async def test_battery_usage_error_is_not_old_firmware(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus,
    mock_websocket,
    answer: dict,
) -> None:
    """A failing request must not bring back the ignored setting."""
    aioclient_mock.get(f"{BASE}{GROUPS}", **answer)
    register_ksem(aioclient_mock)
    await _setup_switch(hass, mock_config_entry)
    assert hass.states.get(BATTERY).state == STATE_UNAVAILABLE
    assert _gets(aioclient_mock, LEGACY) == 0


async def test_battery_usage_groups_seen_once(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A 404 later (KSEM restarting) does not mean old firmware."""
    mock_ksem.clear_requests()
    mock_ksem.get(f"{BASE}{GROUPS}", status=404)
    register_ksem(mock_ksem)
    await _refresh(hass, freezer)
    assert hass.states.get(BATTERY).state == STATE_UNAVAILABLE
    assert _gets(mock_ksem, LEGACY) == 0

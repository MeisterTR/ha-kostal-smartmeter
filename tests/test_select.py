"""Select platform: charge mode (WebSocket) and phase switching."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.select import (
    ATTR_OPTION,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.select import (
    DOMAIN as SELECT_DOMAIN,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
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

from custom_components.ksem import select as select_platform

from .conftest import HOST, FakeSession, ws_settle

CHARGE_MODE = "select.wallbox_charge_mode"
PHASES = "select.wallbox_phase_switching"
MIN_CHARGE = "select.wallbox_min_charging_power"
TOPIC = "config/e-mobility/chargemode"


@pytest.fixture
def platforms() -> list[Platform]:
    return [Platform.SELECT]


def _puts(aioclient_mock: AiohttpClientMocker, path: str) -> list:
    return [c for c in aioclient_mock.mock_calls if c[0] == "PUT" and c[1].path == path]


async def _select(hass: HomeAssistant, entity_id: str, option: str) -> None:
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: entity_id, ATTR_OPTION: option},
        blocking=True,
    )


async def _refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_all_selects(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


async def test_websocket_connects_with_token(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_websocket: FakeSession
) -> None:
    await ws_settle(hass)
    url, kwargs = mock_websocket.calls[0]
    assert url == (
        f"ws://{HOST}/api/data-transfer/ws/json/json/local/config/e-mobility/chargemode"
    )
    assert kwargs["headers"] == {"Authorization": "Bearer tok"}
    assert kwargs["heartbeat"] == 55
    assert mock_websocket.ws.sent == ["Bearer tok"]


async def test_charge_mode_from_websocket(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_websocket: FakeSession
) -> None:
    await ws_settle(hass)
    assert hass.states.get(CHARGE_MODE).state == STATE_UNKNOWN

    for mode, option in (
        ("lock", "lock"),
        ("grid", "power"),
        ("pv", "solar_pure"),
        ("hybrid", "solar_plus"),
    ):
        mock_websocket.ws.push_json({"topic": TOPIC, "msg": {"mode": mode}})
        await ws_settle(hass)
        assert hass.states.get(CHARGE_MODE).state == option

    cache = init_integration.runtime_data.client.last_chargemode
    assert cache == {"mode": "hybrid"}


async def test_websocket_ignores_junk(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_websocket: FakeSession
) -> None:
    await ws_settle(hass)
    ws = mock_websocket.ws
    ws.push(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="{no json"))
    ws.push_json(["not", "a", "dict"])
    ws.push_json({"topic": "config/e-mobility/other", "msg": {"mode": "pv"}})
    ws.push_json({"msg": {"mode": "pv"}})
    ws.push_json({"topic": TOPIC, "msg": None})
    ws.push(SimpleNamespace(type=aiohttp.WSMsgType.BINARY, data=b"x"))
    await ws_settle(hass)
    assert hass.states.get(CHARGE_MODE).state == STATE_UNKNOWN
    assert len(mock_websocket.calls) == 1  # still the same connection

    ws.push_json({"topic": TOPIC, "msg": {"mode": "grid"}})
    await ws_settle(hass)
    assert hass.states.get(CHARGE_MODE).state == "power"


async def test_websocket_reconnects(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_websocket: FakeSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Closed, broken or failing connections are retried; one warning each."""
    await ws_settle(hass)
    mock_websocket.ws.push_json({"topic": TOPIC, "msg": {"mode": "pv"}})
    mock_websocket.ws.push(None)  # KSEM closes the stream
    await ws_settle(hass)
    assert len(mock_websocket.calls) == 2

    mock_websocket.ws.push(SimpleNamespace(type=aiohttp.WSMsgType.ERROR, data=None))
    await ws_settle(hass)
    assert len(mock_websocket.calls) == 3

    mock_websocket.connect_results = [
        aiohttp.ClientError("refused"),
        aiohttp.ClientError("refused"),
    ]
    mock_websocket.ws.push(None)
    await ws_settle(hass)
    await ws_settle(hass)
    assert len(mock_websocket.calls) == 6
    assert caplog.text.count("Charge mode WebSocket failed") == 2
    warnings = [
        r for r in caplog.records if "Charge mode WebSocket failed" in r.message
    ]
    assert [r.levelname for r in warnings] == ["WARNING", "DEBUG"]
    assert "Charge mode WebSocket connected again" in caplog.text
    # The last known mode stays while reconnecting
    assert hass.states.get(CHARGE_MODE).state == "solar_pure"


async def test_websocket_waits_for_token(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_websocket: FakeSession
) -> None:
    await ws_settle(hass)
    client = init_integration.runtime_data.client
    token, client.token = client.token, None
    mock_websocket.ws.push(None)
    await ws_settle(hass)
    assert len(mock_websocket.calls) == 1

    client.token = token
    await ws_settle(hass)
    assert len(mock_websocket.calls) == 2


async def test_websocket_stops_on_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_websocket: FakeSession
) -> None:
    await ws_settle(hass)
    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()
    mock_websocket.ws.push(None)
    await ws_settle(hass)
    assert len(mock_websocket.calls) == 1


async def test_select_charge_mode(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    mock_websocket: FakeSession,
) -> None:
    """A new mode keeps the quotas from the WebSocket."""
    await ws_settle(hass)
    mock_websocket.ws.push_json(
        {
            "topic": TOPIC,
            "msg": {
                "mode": "hybrid",
                "mincharginpowerquota": 25,
                "minpvpowerquota": 40,
            },
        }
    )
    await ws_settle(hass)

    await _select(hass, CHARGE_MODE, "solar_pure")
    assert hass.states.get(CHARGE_MODE).state == "solar_pure"
    put = _puts(mock_ksem, "/api/e-mobility/config/chargemode")[-1]
    assert put[2] == {
        "mode": "pv",
        "mincharginpowerquota": 0,
        "minpvpowerquota": 100,
        "lastminchargingpowerquota": 25,
        "lastminpvpowerquota": 40,
        "controlledby": 0,
    }


@pytest.mark.parametrize("option", ["lock", "solar_plus"])
async def test_select_charge_mode_without_websocket(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    option: str,
) -> None:
    """Refused before the first message: the quotas in the KSEM are unknown."""
    before = hass.states.get(CHARGE_MODE).state
    with pytest.raises(HomeAssistantError) as err:
        await _select(hass, CHARGE_MODE, option)
    assert err.value.translation_key == "charge_mode_unknown"
    assert not _puts(mock_ksem, "/api/e-mobility/config/chargemode")
    assert hass.states.get(CHARGE_MODE).state == before


async def test_phase_switching(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The new value shows while the KSEM switches (up to 3 minutes)."""
    assert hass.states.get(PHASES).state == "automatic"

    await _select(hass, PHASES, "one_phase")
    assert _puts(mock_ksem, "/api/e-mobility/config/phaseswitching")[-1][2] == {
        "phase_usage": 1
    }
    # Applied as well, not only stored (issue #35)
    assert _puts(mock_ksem, "/api/e-mobility/phaseusage")[-1][2] == {"phase_usage": 1}
    assert hass.states.get(PHASES).state == "one_phase"

    # KSEM still reports the old value: keep the pending one
    await _refresh(hass, freezer)
    assert hass.states.get(PHASES).state == "one_phase"

    await _select(hass, PHASES, "three_phases")
    assert _puts(mock_ksem, "/api/e-mobility/config/phaseswitching")[-1][2] == {
        "phase_usage": 0
    }


async def test_phase_switching_confirmed(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    phase_switching: dict,
    freezer: FrozenDateTimeFactory,
) -> None:
    await _select(hass, PHASES, "one_phase")
    phase_switching["phase_usage"] = 1
    await _refresh(hass, freezer)
    assert hass.states.get(PHASES).state == "one_phase"
    # Confirmed: the pending value is dropped, so a change made on the KSEM
    # itself shows at once
    phase_switching["phase_usage"] = 0
    await _refresh(hass, freezer)
    assert hass.states.get(PHASES).state == "three_phases"


async def test_phase_switching_timeout(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _select(hass, PHASES, "one_phase")
    for _ in range(6):  # 186 s: still pending
        await _refresh(hass, freezer)
    assert hass.states.get(PHASES).state == "one_phase"
    freezer.tick(timedelta(seconds=15))  # 201 s
    await _refresh(hass, freezer)
    assert hass.states.get(PHASES).state == "automatic"
    assert "Phase switch to one_phase not confirmed" in caplog.text


async def test_selects_unavailable_without_wallbox(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    evse_list: list,
    freezer: FrozenDateTimeFactory,
) -> None:
    evse_list.clear()
    await _refresh(hass, freezer)
    assert hass.states.get(CHARGE_MODE).state == STATE_UNAVAILABLE
    assert hass.states.get(PHASES).state == STATE_UNAVAILABLE


async def test_unknown_charge_mode_warns_once(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_websocket: FakeSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Time Mode: its value is not documented, so it shows as unknown."""
    await ws_settle(hass)
    for mode in ("time", "pv", "time"):
        mock_websocket.ws.push_json({"topic": TOPIC, "msg": {"mode": mode}})
        await ws_settle(hass)
    assert hass.states.get(CHARGE_MODE).state == STATE_UNKNOWN
    assert caplog.text.count("Charge mode 'time' from the KSEM is unknown") == 1


@pytest.mark.parametrize(
    ("quota", "option"),
    [(0, "minimum"), (50, "percent_50"), (75, "percent_75"), (100, "maximum")],
)
async def test_min_charging_power_from_websocket(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_websocket: FakeSession,
    quota: int,
    option: str,
) -> None:
    await ws_settle(hass)
    assert hass.states.get(MIN_CHARGE).state == STATE_UNKNOWN
    mock_websocket.ws.push_json(
        {"topic": TOPIC, "msg": {"mode": "hybrid", "mincharginpowerquota": quota}}
    )
    await ws_settle(hass)
    assert hass.states.get(MIN_CHARGE).state == option


async def test_min_charging_power_off_step(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_websocket: FakeSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """25 % (possible with the old number entity) is no option: unknown."""
    await ws_settle(hass)
    mock_websocket.ws.push_json(
        {"topic": TOPIC, "msg": {"mode": "hybrid", "mincharginpowerquota": 25}}
    )
    await ws_settle(hass)
    assert hass.states.get(MIN_CHARGE).state == STATE_UNKNOWN
    assert "Minimum charging power 25 % from the KSEM is none of" in caplog.text


async def test_select_min_charging_power(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    mock_websocket: FakeSession,
) -> None:
    """The new value is sent with the mode and PV quota of the WebSocket."""
    await ws_settle(hass)
    mock_websocket.ws.push_json(
        {
            "topic": TOPIC,
            "msg": {
                "mode": "hybrid",
                "mincharginpowerquota": 100,
                "minpvpowerquota": 40,
            },
        }
    )
    await ws_settle(hass)

    await _select(hass, MIN_CHARGE, "percent_75")
    put = _puts(mock_ksem, "/api/e-mobility/config/chargemode")[-1]
    assert put[2]["mode"] == "hybrid"
    assert put[2]["mincharginpowerquota"] == 75
    assert put[2]["minpvpowerquota"] == 40
    assert hass.states.get(MIN_CHARGE).state == "percent_75"


async def test_min_charging_power_refused_while_mode_unknown(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
) -> None:
    """Sending it without the mode would switch the wallbox to lock."""
    with pytest.raises(HomeAssistantError) as err:
        await _select(hass, MIN_CHARGE, "maximum")
    assert err.value.translation_key == "charge_mode_unknown"
    assert _puts(mock_ksem, "/api/e-mobility/config/chargemode") == []
    assert hass.states.get(MIN_CHARGE).state == STATE_UNKNOWN


async def test_min_charging_power_initial_from_cache(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus,
    mock_websocket,
) -> None:
    """Created after a WebSocket message, it starts with its value."""
    real_setup = select_platform.async_setup_entry

    async def _setup(hass, entry, add):
        entry.runtime_data.client.last_chargemode = {
            "mode": "hybrid",
            "mincharginpowerquota": 50,
        }
        await real_setup(hass, entry, add)

    mock_config_entry.add_to_hass(hass)
    with (
        patch("custom_components.ksem.PLATFORMS", [Platform.SELECT]),
        patch("custom_components.ksem.select.async_setup_entry", _setup),
    ):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(MIN_CHARGE).state == "percent_50"

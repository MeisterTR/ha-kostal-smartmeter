"""Shared fixtures: a mocked KSEM (REST, Modbus, charge mode WebSocket)."""

from __future__ import annotations

import asyncio
import json
import pathlib
from collections.abc import AsyncGenerator, Generator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, PropertyMock, patch

import pytest
from aiohttp import WSMsgType
from homeassistant.const import CONF_HOST, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    load_json_array_fixture,
    load_json_object_fixture,
)
from pytest_homeassistant_custom_component.syrupy import (
    HomeAssistantSnapshotExtension,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from syrupy.assertion import SnapshotAssertion
from yarl import URL

import custom_components

# pytest-homeassistant-custom-component ships its own ``custom_components``
# package (testing_config), which would otherwise shadow ours.
_OURS = str(pathlib.Path(__file__).resolve().parents[1] / "custom_components")
if _OURS not in list(custom_components.__path__):
    custom_components.__path__ = [_OURS, *custom_components.__path__]

DOMAIN = "ksem"
HOST = "10.0.0.60"
BASE = f"http://{HOST}"
SERIAL = "71234567"
UUID = "0b6bef8f-c578-4ab3-9ce2-a05418f7ca3"
ENTRY_ID = "01JKSEMTESTENTRY000000000"
ALL_PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


@pytest.fixture
def snapshot(snapshot: SnapshotAssertion) -> SnapshotAssertion:
    """Use the Home Assistant snapshot extension (``tests/snapshots``).

    syrupy and pytest-homeassistant-custom-component both define this
    fixture; which plugin wins depends on the load order, which differs
    between machines. Defined here, it always wins, as in HA core.
    """
    return snapshot.use_extension(HomeAssistantSnapshotExtension)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow loading custom integrations in every test."""
    yield


@pytest.fixture(autouse=True)
def _enable_all_entities(request: pytest.FixtureRequest) -> Generator[None]:
    """Create every entity enabled, as core's ``entity_registry_enabled_by_default``.

    Tests of the defaults themselves use the marker ``default_entities``.
    """
    if request.node.get_closest_marker("default_entities"):
        yield
        return
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        new_callable=PropertyMock,
        return_value=True,
    ):
        yield


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """A config entry as the config flow creates it."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="KSEM",
        data={CONF_HOST: HOST, CONF_PASSWORD: "pw"},
        unique_id=SERIAL,
        entry_id=ENTRY_ID,
    )


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Skip the real setup after a config flow created the entry."""
    with patch("custom_components.ksem.async_setup_entry", return_value=True) as mock:
        yield mock


@pytest.fixture
def device_settings() -> dict[str, Any]:
    return load_json_object_fixture("device_settings.json")


@pytest.fixture
def evse_list() -> list[dict[str, Any]]:
    return load_json_array_fixture("evselist.json")


@pytest.fixture
def evse_state() -> dict[str, Any]:
    return load_json_object_fixture("emobility_state.json")


@pytest.fixture
def consumer_groups() -> dict[str, Any]:
    return load_json_object_fixture("consumer_groups.json")


def _live(payload: Any):
    async def _respond(method, url, data):
        return AiohttpClientMockResponse(method, url, json=payload)

    return _respond


def register_ksem(
    aioclient_mock: AiohttpClientMocker,
    device_settings: dict[str, Any] | None = None,
    evse_list: list[dict[str, Any]] | None = None,
    evse_state: dict[str, Any] | None = None,
    phase_switching: dict[str, Any] | None = None,
    consumer_groups: dict[str, Any] | None = None,
) -> AiohttpClientMocker:
    """Register every REST endpoint the integration uses.

    The first matching mock wins, so a test registers deviating answers
    before calling this.
    """
    if device_settings is None:
        device_settings = load_json_object_fixture("device_settings.json")
    if evse_list is None:
        evse_list = load_json_array_fixture("evselist.json")
    if evse_state is None:
        evse_state = load_json_object_fixture("emobility_state.json")
    if phase_switching is None:
        phase_switching = load_json_object_fixture("phaseswitching.json")
    if consumer_groups is None:
        consumer_groups = load_json_object_fixture("consumer_groups.json")
    aioclient_mock.post(
        f"{BASE}/api/web-login/token",
        json={"access_token": "tok", "token_type": "bearer", "expires_in": 3600},
    )
    aioclient_mock.get(f"{BASE}/api/device-settings", json=device_settings)
    aioclient_mock.get(
        f"{BASE}/api/device-settings/deviceusage",
        json=load_json_object_fixture("deviceusage.json"),
    )
    # Served live, so tests can change the data between polls
    aioclient_mock.get(f"{BASE}/api/e-mobility/evselist", side_effect=_live(evse_list))
    aioclient_mock.get(
        f"{BASE}/api/evse-kostal/evse/{UUID}/details",
        json=load_json_object_fixture("evse_details.json"),
    )
    aioclient_mock.get(
        f"{BASE}/api/e-mobility/config/phaseswitching",
        side_effect=_live(phase_switching),
    )
    aioclient_mock.get(
        f"{BASE}/api/flow-control/limit-receiver-groups",
        side_effect=_live(consumer_groups),
    )
    aioclient_mock.get(
        f"{BASE}/api/kostal-energyflow/configuration",
        json=load_json_object_fixture("energyflow.json"),
    )
    aioclient_mock.get(f"{BASE}/api/e-mobility/state", side_effect=_live(evse_state))
    aioclient_mock.put(f"{BASE}/api/e-mobility/config/chargemode", status=204)
    aioclient_mock.put(f"{BASE}/api/e-mobility/config/phaseswitching", text="")
    aioclient_mock.put(f"{BASE}/api/e-mobility/phaseusage", status=204)
    aioclient_mock.put(f"{BASE}/api/e-mobility/timebasedCharge", text="")
    aioclient_mock.put(f"{BASE}/api/flow-control/config/battery-usage", text="")
    aioclient_mock.put(
        f"{BASE}/api/kostal-energyflow/configuration/batteryusage", text=""
    )
    aioclient_mock.put(f"{BASE}/api/e-mobility/evse/{UUID}/setcharging", text="")
    return aioclient_mock


def mock_response(
    method: str, path: str, status: int = 200, **kwargs: Any
) -> AiohttpClientMockResponse:
    """A single answer, for side effects that change over time."""
    return AiohttpClientMockResponse(
        method, URL(f"{BASE}{path}"), status=status, **kwargs
    )


@pytest.fixture
def phase_switching() -> dict[str, Any]:
    return load_json_object_fixture("phaseswitching.json")


@pytest.fixture
def mock_ksem(
    aioclient_mock: AiohttpClientMocker,
    device_settings: dict[str, Any],
    evse_list: list[dict[str, Any]],
    evse_state: dict[str, Any],
    phase_switching: dict[str, Any],
    consumer_groups: dict[str, Any],
) -> AiohttpClientMocker:
    """The mocked KSEM; parametrize the data fixtures to change its answers."""
    return register_ksem(
        aioclient_mock,
        device_settings,
        evse_list,
        evse_state,
        phase_switching,
        consumer_groups,
    )


@pytest.fixture
def modbus_data() -> dict[int, Any]:
    """Scaled Modbus values by register address, as read_all() returns them."""
    return {int(k): v for k, v in load_json_object_fixture("modbus.json").items()}


@pytest.fixture
def mock_modbus(modbus_data: dict[int, Any]) -> Generator[AsyncMock]:
    """Replace the Modbus client where the integration uses it."""
    with patch("custom_components.ksem.KsemModbusClient", autospec=True) as client_cls:
        client = client_cls.return_value
        client.read_all.return_value = modbus_data
        client.is_unsupported.return_value = False
        yield client


class FakeWebSocket:
    """Charge mode WebSocket: tests push messages, ``None`` closes it."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.sent: list[str] = []

    async def send_str(self, data: str) -> None:
        self.sent.append(data)

    def push_json(self, payload: Any) -> None:
        self.push(SimpleNamespace(type=WSMsgType.TEXT, data=json.dumps(payload)))

    def push(self, msg: Any) -> None:
        self.queue.put_nowait(msg)

    def __aiter__(self):
        return self

    async def __anext__(self):
        msg = await self.queue.get()
        if msg is None:
            raise StopAsyncIteration
        return msg

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc) -> None:
        return None


class FakeSession:
    """Stands in for the aiohttp session of the charge mode select.

    ``connect_results`` lists what the next ``ws_connect`` calls do: an
    exception is raised, anything else hands out a fresh FakeWebSocket.
    """

    def __init__(self) -> None:
        self.connect_results: list[Any] = []
        self.calls: list[tuple[str, dict]] = []
        self.sockets: list[FakeWebSocket] = []
        self.connected = asyncio.Event()

    @property
    def ws(self) -> FakeWebSocket:
        return self.sockets[-1]

    def ws_connect(self, url: str, **kwargs: Any) -> FakeWebSocket:
        self.calls.append((url, kwargs))
        if self.connect_results:
            result = self.connect_results.pop(0)
            if isinstance(result, BaseException):
                raise result
        ws = FakeWebSocket()
        self.sockets.append(ws)
        self.connected.set()
        return ws


@pytest.fixture
def mock_websocket() -> Generator[FakeSession]:
    session = FakeSession()
    with (
        patch(
            "custom_components.ksem.select.async_get_clientsession",
            return_value=session,
        ),
        patch("custom_components.ksem.select.WS_RECONNECT_DELAY", 0),
    ):
        yield session


async def ws_settle(hass: HomeAssistant) -> None:
    """Let the WebSocket task process what was pushed."""
    for _ in range(5):
        await asyncio.sleep(0)
    await hass.async_block_till_done()


@pytest.fixture
def platforms() -> list[Platform]:
    """Platforms to load; test modules narrow this for snapshot tests."""
    return ALL_PLATFORMS


@pytest.fixture
async def init_integration(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    mock_modbus: AsyncMock,
    mock_websocket: FakeSession,
    platforms: list[Platform],
) -> AsyncGenerator[MockConfigEntry]:
    """Set up the integration with the mocked KSEM."""
    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.ksem.PLATFORMS", platforms):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        yield mock_config_entry

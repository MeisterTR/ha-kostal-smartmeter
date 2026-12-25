"""Number platform: PV power quota of the Solar Plus mode."""

from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.number import (
    ATTR_VALUE,
    SERVICE_SET_VALUE,
)
from homeassistant.components.number import (
    DOMAIN as NUMBER_DOMAIN,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    snapshot_platform,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)
from syrupy.assertion import SnapshotAssertion

from custom_components.ksem import number as number_platform
from custom_components.ksem.number import KsemQuotaNumber

from .conftest import DOMAIN, FakeSession, ws_settle

MIN_PV = "number.wallbox_min_pv_power"
MIN_CHARGE = "select.wallbox_min_charging_power"
TOPIC = "config/e-mobility/chargemode"


@pytest.fixture
def platforms() -> list[Platform]:
    # select brings the WebSocket that feeds the quotas
    return [Platform.NUMBER, Platform.SELECT]


def _puts(aioclient_mock: AiohttpClientMocker) -> list:
    return [c for c in aioclient_mock.mock_calls if c[0] == "PUT"]


async def _set(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: entity_id, ATTR_VALUE: value},
        blocking=True,
    )


@pytest.mark.parametrize("platforms", [[Platform.NUMBER]])
async def test_all_numbers(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


async def test_quotas_from_websocket(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_websocket: FakeSession
) -> None:
    await ws_settle(hass)
    assert hass.states.get(MIN_PV).state == STATE_UNKNOWN
    assert hass.states.get(MIN_CHARGE).state == STATE_UNKNOWN

    mock_websocket.ws.push_json(
        {
            "topic": TOPIC,
            "msg": {
                "mode": "hybrid",
                "mincharginpowerquota": 75,
                "minpvpowerquota": 40,
            },
        }
    )
    await ws_settle(hass)
    assert hass.states.get(MIN_PV).state == "40"
    assert hass.states.get(MIN_CHARGE).state == "percent_75"

    # A message with only one quota leaves the other alone
    mock_websocket.ws.push_json(
        {"topic": TOPIC, "msg": {"mode": "hybrid", "minpvpowerquota": 60}}
    )
    await ws_settle(hass)
    assert hass.states.get(MIN_PV).state == "60"
    assert hass.states.get(MIN_CHARGE).state == "percent_75"


async def test_quota_refused_while_mode_unknown(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
) -> None:
    """Sending a quota without the mode would switch the wallbox to lock."""
    with pytest.raises(HomeAssistantError) as err:
        await _set(hass, MIN_PV, 50)
    assert err.value.translation_key == "charge_mode_unknown"
    assert err.value.translation_domain == DOMAIN
    assert _puts(mock_ksem) == []
    assert hass.states.get(MIN_PV).state == STATE_UNKNOWN


async def test_quota_keeps_mode(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    mock_websocket: FakeSession,
) -> None:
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

    await _set(hass, MIN_PV, 50)
    payload = _puts(mock_ksem)[-1][2]
    assert payload["mode"] == "hybrid"
    assert payload["minpvpowerquota"] == 50
    assert payload["mincharginpowerquota"] == 25
    assert hass.states.get(MIN_PV).state == "50"
    # The cache follows, so a second change keeps the first one
    cache = init_integration.runtime_data.client.last_chargemode
    assert cache["minpvpowerquota"] == 50
    assert cache["mode"] == "hybrid"


async def test_quota_in_other_modes(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    mock_websocket: FakeSession,
) -> None:
    """Lock Mode: the Solar Plus value is shown, but can't be changed."""
    await ws_settle(hass)
    mock_websocket.ws.push_json(
        {
            "topic": TOPIC,
            "msg": {
                "mode": "lock",
                "mincharginpowerquota": 0,
                "minpvpowerquota": 0,
                "lastminchargingpowerquota": 75,
                "lastminpvpowerquota": 60,
            },
        }
    )
    await ws_settle(hass)
    assert hass.states.get(MIN_PV).state == "60"

    with pytest.raises(HomeAssistantError) as err:
        await _set(hass, MIN_PV, 50)
    assert err.value.translation_key == "solar_plus_not_active"
    assert err.value.translation_domain == DOMAIN
    assert _puts(mock_ksem) == []
    assert hass.states.get(MIN_PV).state == "60"


async def test_quota_initial_from_cache(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
    mock_modbus,
    mock_websocket,
) -> None:
    """Entities created after a WebSocket message start with its values."""
    real_setup = number_platform.async_setup_entry

    async def _setup(hass, entry, add):
        entry.runtime_data.client.last_chargemode = {
            "mode": "pv",
            "minpvpowerquota": 70,
            "mincharginpowerquota": 75,
        }
        await real_setup(hass, entry, add)

    mock_config_entry.add_to_hass(hass)
    with (
        patch("custom_components.ksem.PLATFORMS", [Platform.NUMBER]),
        patch("custom_components.ksem.number.async_setup_entry", _setup),
    ):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(MIN_PV).state == "70"


def test_update_before_added() -> None:
    """The WebSocket may deliver before the entity is in HA."""
    number = KsemQuotaNumber(
        MagicMock(),
        MagicMock(),
        DeviceInfo(identifiers={(DOMAIN, "x")}),
        "x",
        key="minpvpowerquota",
        translation_key="min_pv_power",
        step=10,
        initial=None,
    )
    number.update_value("30")
    assert number.native_value == 30

"""Binary sensors: vehicle connected and charging (EVSE status 49200)."""

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import (
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    snapshot_platform,
)
from syrupy.assertion import SnapshotAssertion

from .conftest import UUID

CONNECTED = "binary_sensor.wallbox_vehicle_connected"
CHARGING = "binary_sensor.wallbox_charging"


@pytest.fixture
def platforms() -> list[Platform]:
    return [Platform.BINARY_SENSOR]


async def _refresh(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_all_binary_sensors(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    snapshot: SnapshotAssertion,
) -> None:
    await snapshot_platform(hass, entity_registry, snapshot, init_integration.entry_id)


@pytest.mark.parametrize(
    ("code", "connected", "charging"),
    [
        (None, STATE_UNKNOWN, STATE_UNKNOWN),
        (0, STATE_UNKNOWN, STATE_UNKNOWN),  # initial state of the KSEM
        (1, STATE_OFF, STATE_OFF),  # "Offline" = no vehicle
        (2, STATE_ON, STATE_OFF),
        (3, STATE_ON, STATE_OFF),
        (10, STATE_ON, STATE_ON),
        (11, STATE_ON, STATE_OFF),
        (14, STATE_ON, STATE_OFF),
        (17, STATE_ON, STATE_OFF),
        (21, STATE_UNKNOWN, STATE_UNKNOWN),  # KSEM does not reach the wallbox
        (23, STATE_ON, STATE_OFF),
    ],
)
async def test_states_from_evse_status(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    modbus_data: dict,
    freezer: FrozenDateTimeFactory,
    code: int | None,
    connected: str,
    charging: str,
) -> None:
    modbus_data[49200] = code
    await _refresh(hass, freezer)
    assert hass.states.get(CONNECTED).state == connected
    assert hass.states.get(CHARGING).state == charging


async def test_unavailable_without_modbus(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_modbus: AsyncMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    mock_modbus.read_all.side_effect = ConnectionError("down")
    await _refresh(hass, freezer)
    assert hass.states.get(CONNECTED).state == STATE_UNAVAILABLE


async def test_on_wallbox_device(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    entry = entity_registry.async_get(CONNECTED)
    assert entry.unique_id == f"wallbox-{UUID}_obis_49200_vehicle_connected"

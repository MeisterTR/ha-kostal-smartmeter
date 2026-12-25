"""Diagnostics."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator
from syrupy.assertion import SnapshotAssertion

from .conftest import ws_settle

TOPIC = "config/e-mobility/chargemode"


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    mock_websocket,
    snapshot: SnapshotAssertion,
) -> None:
    """Everything the KSEM delivered, without password, host and serials."""
    await ws_settle(hass)
    mock_websocket.ws.push_json(
        {"topic": TOPIC, "msg": {"mode": "pv", "minpvpowerquota": 30}}
    )
    await ws_settle(hass)
    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    assert result == snapshot
    text = str(result)
    for secret in ("pw", "10.0.0.60", "71234567", "aa:bb:cc:dd:ee:ff", "WB123"):
        assert f"'{secret}'" not in text, secret

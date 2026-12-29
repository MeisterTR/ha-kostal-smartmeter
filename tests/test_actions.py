"""Errors of writes to the KSEM reach the UI as translated messages."""

from typing import Any

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from .conftest import BASE, DOMAIN, UUID, register_ksem

CHARGEMODE = {"mode": "hybrid", "mincharginpowerquota": 50, "minpvpowerquota": 30}

ACTIONS = [
    pytest.param(
        "switch",
        "turn_on",
        {ATTR_ENTITY_ID: "switch.wallbox_pause_charging"},
        f"/api/e-mobility/evse/{UUID}/setcharging",
        id="pause",
    ),
    pytest.param(
        "switch",
        "turn_off",
        {ATTR_ENTITY_ID: "switch.wallbox_battery_usage_during_pv"},
        "/api/flow-control/config/battery-usage",
        id="battery-usage",
    ),
    pytest.param(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: "select.wallbox_phase_switching", "option": "one_phase"},
        "/api/e-mobility/config/phaseswitching",
        id="phases",
    ),
    pytest.param(
        "select",
        "select_option",
        {ATTR_ENTITY_ID: "select.wallbox_charge_mode", "option": "lock"},
        "/api/e-mobility/config/chargemode",
        id="charge-mode",
    ),
    pytest.param(
        "select",
        "select_option",
        {
            ATTR_ENTITY_ID: "select.wallbox_min_charging_power",
            "option": "percent_50",
        },
        "/api/e-mobility/config/chargemode",
        id="min-charging-power",
    ),
    pytest.param(
        "number",
        "set_value",
        {ATTR_ENTITY_ID: "number.wallbox_min_pv_power", "value": 40},
        "/api/e-mobility/config/chargemode",
        id="quota",
    ),
]


def _fail(aioclient_mock: AiohttpClientMocker, path: str, **answer: Any) -> None:
    """Let one write fail; every other request is answered as usual."""
    aioclient_mock.clear_requests()
    aioclient_mock.put(f"{BASE}{path}", **answer)
    register_ksem(aioclient_mock)


@pytest.mark.parametrize(("domain", "service", "data", "path"), ACTIONS)
@pytest.mark.parametrize(
    "answer",
    [{"exc": aiohttp.ClientError("refused")}, {"exc": TimeoutError()}, {"status": 503}],
    ids=["refused", "timeout", "http-503"],
)
async def test_write_error(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    domain: str,
    service: str,
    data: dict[str, Any],
    path: str,
    answer: dict[str, Any],
) -> None:
    init_integration.runtime_data.client.last_chargemode = dict(CHARGEMODE)
    _fail(mock_ksem, path, **answer)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(domain, service, data, blocking=True)
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "command_failed"
    assert err.value.translation_placeholders["error"]


@pytest.mark.parametrize(("domain", "service", "data", "path"), ACTIONS)
async def test_write_rejected_login_starts_reauth(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
    domain: str,
    service: str,
    data: dict[str, Any],
    path: str,
) -> None:
    """Token refused and the stored password too: ask for the new one."""
    init_integration.runtime_data.client.last_chargemode = dict(CHARGEMODE)
    mock_ksem.clear_requests()
    mock_ksem.put(f"{BASE}{path}", status=401)
    mock_ksem.post(f"{BASE}/api/web-login/token", status=401)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(domain, service, data, blocking=True)
    assert err.value.translation_key == "invalid_auth"
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]

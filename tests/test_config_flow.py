"""Config flow: user, zeroconf, reauth and reconfigure; errors recover."""

from ipaddress import ip_address
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.ksem.config_flow import PASSWORD_SCHEMA, USER_SCHEMA

from .conftest import BASE, DOMAIN, HOST, SERIAL, register_ksem

pytestmark = pytest.mark.usefixtures("mock_setup_entry")


async def test_user_flow(
    hass: HomeAssistant, mock_ksem: AiohttpClientMocker, mock_setup_entry: AsyncMock
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: f" {HOST}/ ", CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "KSEM"
    assert result["data"] == {CONF_HOST: HOST, CONF_PASSWORD: "pw"}
    assert result["result"].unique_id == SERIAL
    assert len(mock_setup_entry.mock_calls) == 1

    # Login form data as the KSEM web UI sends it
    login = mock_ksem.mock_calls[0]
    assert login[0] == "POST"
    assert login[2]["username"] == "admin"
    assert login[2]["password"] == "pw"
    assert login[2]["grant_type"] == "password"


@pytest.mark.parametrize(
    ("login", "error"),
    [
        ({"status": 401}, "invalid_auth"),
        ({"status": 400}, "invalid_auth"),
        ({"json": {"error": "invalid_grant"}}, "invalid_auth"),
        ({"exc": aiohttp.ClientError()}, "cannot_connect"),
        ({"exc": TimeoutError()}, "cannot_connect"),
        ({"status": 503}, "cannot_connect"),
    ],
)
async def test_errors_recover(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    login: dict,
    error: str,
) -> None:
    aioclient_mock.post(f"{BASE}/api/web-login/token", **login)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    # The host the user typed stays in the form
    schema_host = next(k for k in result["data_schema"].schema if k == CONF_HOST)
    assert schema_host.description == {"suggested_value": HOST}

    aioclient_mock.clear_requests()
    register_ksem(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_unexpected_error_recovers(
    hass: HomeAssistant, mock_ksem: AiohttpClientMocker
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with patch(
        "custom_components.ksem.config_flow.KsemClient.get_device_info",
        side_effect=RuntimeError("boom"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "pw"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "unknown"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured_updates_host(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Same serial at a new address: no second entry, the host is updated."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, data={**mock_config_entry.data, CONF_HOST: "10.0.0.99"}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_config_entry.data[CONF_HOST] == HOST
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


@pytest.mark.parametrize("device_settings", [{}])
async def test_without_serial_or_name(
    hass: HomeAssistant, mock_ksem: AiohttpClientMocker
) -> None:
    """A KSEM without serial still gets an entry, titled with its host."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == HOST
    assert result["result"].unique_id is None


def _zeroconf(
    host: str = HOST,
    properties: dict[str, str] | None = None,
    hostname: str = f"KSEM-G2-{SERIAL}.local.",
) -> ZeroconfServiceInfo:
    """The SHIP announcement of a KSEM G2."""
    return ZeroconfServiceInfo(
        ip_address=ip_address(host),
        ip_addresses=[ip_address(host)],
        port=16369,
        hostname=hostname,
        type="_ship._tcp.local.",
        name="KOSTAL Smart Energy Meter G2._ship._tcp.local.",
        properties={
            "model": "KSEM-G2",
            "brand": "KOSTAL Solar Electric GmbH",
            "type": "EMS",
            "id": f"i:61908_u:{SERIAL}",
            **(properties or {}),
        },
    )


async def test_zeroconf_flow(
    hass: HomeAssistant, mock_ksem: AiohttpClientMocker, mock_setup_entry: AsyncMock
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"] == {"name": "KSEM-G2", "host": HOST}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: HOST, CONF_PASSWORD: "pw"}
    assert result["result"].unique_id == SERIAL
    assert len(mock_setup_entry.mock_calls) == 1


async def test_zeroconf_confirm_error_recovers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(f"{BASE}/api/web-login/token", status=401)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_zeroconf(properties={"id": "", "model": ""}, hostname="ksem.local."),
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert result["description_placeholders"] == {"name": "KSEM", "host": HOST}

    aioclient_mock.clear_requests()
    register_ksem(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == SERIAL


@pytest.mark.parametrize(
    "discovery",
    [
        _zeroconf(host="10.0.0.99"),
        # No SHIP id: the serial comes from the host name
        _zeroconf(host="10.0.0.99", properties={"id": ""}),
    ],
    ids=["ship-id", "hostname"],
)
async def test_zeroconf_updates_host(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    discovery: ZeroconfServiceInfo,
) -> None:
    """A known KSEM at a new address: the entry follows, nothing to confirm."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=discovery
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_config_entry.data[CONF_HOST] == "10.0.0.99"


async def test_zeroconf_known_host(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Configured by address but with another serial: not offered again."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_zeroconf(properties={"id": "i:61908_u:99999999"}),
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_zeroconf_candidate_not_the_serial(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """If the announced number is not the serial, confirming still finds the
    configured KSEM by its real serial and updates its address."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, data={**mock_config_entry.data, CONF_HOST: "10.0.0.99"}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=_zeroconf(properties={"id": "i:61908_u:99999999"}),
    )
    assert result["step_id"] == "zeroconf_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert mock_config_entry.data[CONF_HOST] == HOST
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_zeroconf_ipv6_ignored(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=_zeroconf(host="fe80::1")
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_ipv4_address"


async def test_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["host"] == HOST

    aioclient_mock.post(f"{BASE}/api/web-login/token", status=401)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "still-wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    register_ksem(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data == {CONF_HOST: HOST, CONF_PASSWORD: "new"}


@pytest.mark.parametrize("device_settings", [{"Serial": "99999999"}])
async def test_reauth_wrong_device(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert mock_config_entry.data[CONF_PASSWORD] == "pw"


async def test_reconfigure(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, data={**mock_config_entry.data, CONF_HOST: "10.0.0.99"}
    )
    result = await mock_config_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    schema_host = next(k for k in result["data_schema"].schema if k == CONF_HOST)
    assert schema_host.description == {"suggested_value": "10.0.0.99"}

    aioclient_mock.post(
        "http://10.0.0.98/api/web-login/token", exc=aiohttp.ClientError()
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "10.0.0.98", CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    schema_host = next(k for k in result["data_schema"].schema if k == CONF_HOST)
    assert schema_host.description == {"suggested_value": "10.0.0.98"}

    aioclient_mock.clear_requests()
    register_ksem(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: f" {HOST}/", CONF_PASSWORD: "new"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.data == {CONF_HOST: HOST, CONF_PASSWORD: "new"}


@pytest.mark.parametrize("device_settings", [{"Serial": "99999999"}])
async def test_reconfigure_wrong_device(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"


@pytest.mark.parametrize("device_settings", [{}])
async def test_reauth_and_reconfigure_without_serial(
    hass: HomeAssistant,
    mock_ksem: AiohttpClientMocker,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A KSEM without serial can't be checked; the change is taken."""
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new"}
    )
    assert result["reason"] == "reauth_successful"
    result = await mock_config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_PASSWORD: "newer"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.data[CONF_PASSWORD] == "newer"


@pytest.mark.parametrize("schema", [USER_SCHEMA, PASSWORD_SCHEMA])
def test_password_is_masked(schema: vol.Schema) -> None:
    assert schema.schema[CONF_PASSWORD].config["type"] == "password"

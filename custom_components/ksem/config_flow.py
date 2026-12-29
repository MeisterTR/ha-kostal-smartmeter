"""Config flow: set up, reauthenticate, reconfigure and discover a KSEM."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import InvalidAuth, KsemClient
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
    }
)
PASSWORD_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR})

# SHIP announcement of the KSEM: "id=i:61908_u:<number>", host name
# "KSEM-G2-<number>.local.". The number is taken as the serial; if it is not,
# the confirm step still finds the device by its real serial.
_SHIP_ID = re.compile(r"_u:(\w+)$")
_HOSTNAME = re.compile(r"^ksem-[^-.]+-(\w+)\.", re.IGNORECASE)


def _clean_host(host: str) -> str:
    return host.strip().rstrip("/")


class KsemConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for the KSEM."""

    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._name: str | None = None

    async def _async_validate(
        self, host: str, password: str
    ) -> tuple[dict[str, Any] | None, dict[str, str]]:
        """Log in and read the device settings: (info, errors)."""
        client = KsemClient(self.hass, host, password)
        try:
            info = await client.get_device_info() or {}
        except InvalidAuth:
            return None, {"base": "invalid_auth"}
        except (aiohttp.ClientError, TimeoutError):
            return None, {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error connecting to %s", host)
            return None, {"base": "unknown"}
        return info, {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up a KSEM by host and password."""
        errors: dict[str, str] = {}
        if user_input:
            host = _clean_host(user_input[CONF_HOST])
            info, errors = await self._async_validate(host, user_input[CONF_PASSWORD])
            if info is not None:
                return await self._async_create_or_update(
                    info, host, user_input[CONF_PASSWORD]
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_HOST: (user_input or {}).get(CONF_HOST, "")}
            ),
            errors=errors,
        )

    async def _async_create_or_update(
        self, info: dict[str, Any], host: str, password: str
    ) -> ConfigFlowResult:
        """Create the entry, or update the host of the known KSEM."""
        if serial := info.get("Serial"):
            await self.async_set_unique_id(str(serial), raise_on_progress=False)
            self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        return self.async_create_entry(
            title=info.get("ProductName") or host,
            data={CONF_HOST: host, CONF_PASSWORD: password},
        )

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """A KSEM announced itself (SHIP service)."""
        if discovery_info.ip_address.version != 4:
            return self.async_abort(reason="not_ipv4_address")
        host = discovery_info.host
        if match := _SHIP_ID.search(
            discovery_info.properties.get("id") or ""
        ) or _HOSTNAME.match(discovery_info.hostname):
            await self.async_set_unique_id(match[1])
            # Known KSEM with a new address: follow it, no questions asked
            self._abort_if_unique_id_configured(updates={CONF_HOST: host})
        self._async_abort_entries_match({CONF_HOST: host})

        self._host = host
        self._name = discovery_info.properties.get("model") or "KSEM"
        self.context["title_placeholders"] = {"name": self._name, "host": host}
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password of the discovered KSEM."""
        assert self._host is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            info, errors = await self._async_validate(
                self._host, user_input[CONF_PASSWORD]
            )
            if info is not None:
                return await self._async_create_or_update(
                    info, self._host, user_input[CONF_PASSWORD]
                )
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=PASSWORD_SCHEMA,
            description_placeholders={"name": self._name or "KSEM", "host": self._host},
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The KSEM rejected the stored password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            info, errors = await self._async_validate(
                entry.data[CONF_HOST], user_input[CONF_PASSWORD]
            )
            if info is not None:
                if serial := info.get("Serial"):
                    await self.async_set_unique_id(str(serial))
                    self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=PASSWORD_SCHEMA,
            description_placeholders={"host": entry.data[CONF_HOST]},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change host and password of the configured KSEM."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = _clean_host(user_input[CONF_HOST])
            info, errors = await self._async_validate(host, user_input[CONF_PASSWORD])
            if info is not None:
                if serial := info.get("Serial"):
                    await self.async_set_unique_id(str(serial))
                    self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_HOST: host,
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                    },
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA,
                {CONF_HOST: (user_input or entry.data)[CONF_HOST]},
            ),
            errors=errors,
        )

"""Actions: weekly charging schedule (Time Mode of the KSEM)."""

from __future__ import annotations

from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.const import WEEKDAYS
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .api import InvalidAuth, KsemClient, solar_plus_quotas
from .const import DOMAIN

# Charge mode (as in the charge mode select) -> code of the schedule, 0 = off
SCHEDULE_MODES = {"power": 1, "solar_pure": 2, "solar_plus": 3}


def _full_hour(value: Any) -> int:
    """Hour of a time; the KSEM ignores minutes, so they are refused."""
    time = cv.time(value)
    if time.minute or time.second:
        raise vol.Invalid("The KSEM only supports full hours, e.g. 22:00")
    return time.hour


SET_SCHEMA = vol.Schema(
    {
        vol.Required("windows"): vol.All(
            cv.ensure_list,
            vol.Length(min=1),
            [
                vol.Schema(
                    {
                        vol.Optional("weekday", default=list(WEEKDAYS)): cv.weekdays,
                        vol.Required("start"): _full_hour,
                        vol.Required("end"): _full_hour,
                        vol.Optional("mode", default="power"): vol.In(SCHEDULE_MODES),
                    }
                )
            ],
        )
    }
)


def build_schedule(windows: list[dict[str, Any]]) -> list[dict[str, int]]:
    """Convert charging windows to the format of the KSEM.

    The KSEM wants the changes of a week that starts on Sunday, with one entry
    at 0:00 of every day. A window may cross midnight; start = end means 24
    hours. Where windows overlap, the later one in the list wins.
    """
    week = [0] * (7 * 24)
    for window in windows:
        code = SCHEDULE_MODES[window["mode"]]
        hours = (window["end"] - window["start"]) % 24 or 24
        for day in window["weekday"]:
            first = (WEEKDAYS.index(day) + 1) % 7 * 24 + window["start"]
            for hour in range(first, first + hours):
                week[hour % len(week)] = code
    return [
        {
            "weekday": hour // 24,
            "start_hour": hour % 24,
            "start_minute": 0,
            "charge_mode": code,
        }
        for hour, code in enumerate(week)
        if hour % 24 == 0 or code != week[hour - 1]
    ]


def _client(hass: HomeAssistant) -> KsemClient:
    """Return the client of the one KSEM that is set up."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if len(entries) != 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="not_one_ksem"
        )
    return entries[0].runtime_data.client


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions."""

    async def _write(windows: list[dict[str, Any]]) -> None:
        client = _client(hass)
        # Clearing also sets the charge mode, which is refused while the quotas
        # are not known: check first, so the schedule is not cleared alone
        if not windows and None in solar_plus_quotas(client.last_chargemode):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="charge_mode_unknown"
            )
        try:
            await client.set_timebased_charge(build_schedule(windows))
            if not windows:
                # An empty schedule alone leaves the KSEM in Time Mode
                await client.set_charge_mode(mode="lock")
        except (aiohttp.ClientError, TimeoutError, InvalidAuth) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err

    async def _set(call: ServiceCall) -> None:
        await _write(call.data["windows"])

    async def _clear(call: ServiceCall) -> None:
        await _write([])

    hass.services.async_register(DOMAIN, "set_timebased_charge", _set, SET_SCHEMA)
    hass.services.async_register(
        DOMAIN, "clear_timebased_charge", _clear, vol.Schema({})
    )

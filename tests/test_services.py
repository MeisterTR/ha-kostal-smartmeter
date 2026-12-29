"""Charging schedule: format of the KSEM and the actions."""

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.ksem.services import SET_SCHEMA, build_schedule

from .conftest import BASE, DOMAIN

PATH = "/api/e-mobility/timebasedCharge"


def _changes(*windows: dict) -> set[tuple[int, int, int]]:
    """(weekday, hour, mode) of the schedule without the empty days."""
    data = SET_SCHEMA({"windows": list(windows)})
    schedule = build_schedule(data["windows"])
    assert [e["weekday"] for e in schedule if e["start_hour"] == 0] == list(range(7))
    return {
        (e["weekday"], e["start_hour"], e["charge_mode"])
        for e in schedule
        if e["start_hour"] or e["charge_mode"]
    }


def test_window() -> None:
    assert _changes({"weekday": "mon", "start": "04:00", "end": "07:00"}) == {
        (1, 4, 1),
        (1, 7, 0),
    }


def test_window_across_midnight_and_week() -> None:
    """The week of the KSEM starts on Sunday."""
    assert _changes(
        {"weekday": ["sat"], "start": "22:00", "end": "05:00", "mode": "solar_plus"}
    ) == {(6, 22, 3), (0, 0, 3), (0, 5, 0)}


def test_adjacent_windows_in_any_order() -> None:
    early = {"weekday": "tue", "start": "01:00", "end": "03:00"}
    late = {"weekday": "tue", "start": "03:00", "end": "05:00", "mode": "solar_pure"}
    expected = {(2, 1, 1), (2, 3, 2), (2, 5, 0)}
    assert _changes(early, late) == _changes(late, early) == expected


def test_until_midnight_and_whole_day() -> None:
    assert _changes({"weekday": "wed", "start": "23:00", "end": "00:00"}) == {
        (3, 23, 1)
    }
    assert _changes({"weekday": "wed", "start": "00:00", "end": "00:00"}) == {(3, 0, 1)}


@pytest.mark.parametrize(
    "windows",
    [
        [],
        [{"start": "04:30", "end": "07:00"}],
        [{"start": "04:00", "end": "07:00", "mode": "lock"}],
        [{"weekday": "someday", "start": "04:00", "end": "07:00"}],
    ],
)
def test_invalid(windows: list) -> None:
    with pytest.raises(vol.Invalid):
        SET_SCHEMA({"windows": windows})


CHARGEMODE = {
    "mode": "time",
    "lastminchargingpowerquota": 50,
    "lastminpvpowerquota": 30,
}


async def test_set_and_clear(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
) -> None:
    await hass.services.async_call(
        DOMAIN,
        "set_timebased_charge",
        {"windows": [{"start": "02:00", "end": "05:00"}]},
        blocking=True,
    )
    method, url, data, _ = mock_ksem.mock_calls[-1]
    assert (method.lower(), url.path) == ("put", PATH)
    assert len(data) == 21  # three changes on each day

    # Quotas not known yet: nothing is written, the schedule stays
    calls = mock_ksem.call_count
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "clear_timebased_charge", blocking=True)
    assert err.value.translation_key == "charge_mode_unknown"
    assert mock_ksem.call_count == calls

    init_integration.runtime_data.client.last_chargemode = dict(CHARGEMODE)
    await hass.services.async_call(DOMAIN, "clear_timebased_charge", blocking=True)
    schedule, mode = mock_ksem.mock_calls[-2:]
    assert schedule[1].path == PATH
    assert [e["charge_mode"] for e in schedule[2]] == [0] * 7
    assert mode[1].path == "/api/e-mobility/config/chargemode"
    assert mode[2]["mode"] == "lock"


async def test_errors(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    mock_ksem: AiohttpClientMocker,
) -> None:
    init_integration.runtime_data.client.last_chargemode = dict(CHARGEMODE)
    mock_ksem.clear_requests()
    mock_ksem.put(f"{BASE}{PATH}", status=400)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "clear_timebased_charge", blocking=True)
    assert err.value.translation_key == "command_failed"

    await hass.config_entries.async_unload(init_integration.entry_id)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "clear_timebased_charge", blocking=True)

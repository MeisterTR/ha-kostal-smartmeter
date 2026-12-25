"""Pure helpers."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.ksem import helper
from custom_components.ksem.helper import (
    bearer_header,
    build_wallbox_device_info,
    first_evse_from_coordinator,
    parse_wallbox_state,
)

from .conftest import DOMAIN


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("stateChargingSubStateChargingNormal", ("Charging", "Charging Normal")),
        ("stateFinishedSubStateChargingEnabled", ("Finished", "Charging Enabled")),
        ("stateOffline", ("Offline", None)),
        ("stateCommunicationError", ("Communication Error", None)),
        ("Connected", ("Connected", None)),
        ("stateSubStateX", (None, "X")),
        ("state", (None, None)),
        ("", (None, None)),
        (None, (None, None)),
        ("statePaused2SubStateWaitingForEV", ("Paused2", "Waiting For EV")),
    ],
)
def test_parse_wallbox_state(raw, expected) -> None:
    assert parse_wallbox_state(raw) == expected


def _coord(data):
    return SimpleNamespace(data=data)


def test_first_evse() -> None:
    a = {"uuid": "a", "available": False}
    b = {"uuid": "b", "available": True}
    assert first_evse_from_coordinator(None) is None
    assert first_evse_from_coordinator(_coord(None)) is None
    assert first_evse_from_coordinator(_coord({})) is None
    assert first_evse_from_coordinator(_coord({"evse": []})) is None
    assert first_evse_from_coordinator(_coord({"evse": None})) is None
    # prefers an available one, else the first
    assert first_evse_from_coordinator(_coord({"evse": [a, b]})) is b
    assert first_evse_from_coordinator(_coord({"evse": [a]})) is a
    assert (
        first_evse_from_coordinator(_coord({"evse": [{"uuid": "c"}, a]}))["uuid"] == "c"
    )


def test_bearer_header() -> None:
    assert bearer_header("t") == {"Authorization": "Bearer t"}


def _wallbox_info(*args) -> dict:
    """The device info as a dict (a dataclass since HA 2026.12)."""
    info = build_wallbox_device_info(*args)
    return info.as_dict() if hasattr(info, "as_dict") else info


def test_wallbox_device_info_full() -> None:
    info = _wallbox_info(
        {
            "uuid": "u",
            "label": "Garage",
            "model": "ac-3_7_11",
            "details": {"serial": "WB1", "version": "FW 1"},
        },
        "S1",
    )
    assert info == {
        "identifiers": {(DOMAIN, "wallbox-u")},
        "name": "Garage",
        "manufacturer": "Kostal",
        "model": "ac-3_7_11",
        "serial_number": "WB1",
        "sw_version": "FW 1",
        "via_device": (DOMAIN, "S1"),
    }


def test_wallbox_device_info_fallbacks() -> None:
    info = _wallbox_info({"uuid": "u", "details": None}, None)
    assert info["name"] == "Wallbox"
    assert info["model"] == "Enector"
    assert info["serial_number"] == "u"
    assert info["sw_version"] is None
    assert "via_device" not in info
    assert "via_device_id" not in info


def test_wallbox_device_info_parent_by_device_id() -> None:
    """Current HA: parent by device ID (via_device ends with HA 2027.8)."""
    info = _wallbox_info({"uuid": "u"}, "S1", "meter-device-id")
    assert info["via_device_id"] == "meter-device-id"
    assert "via_device" not in info


def test_wallbox_device_info_parent_old_ha() -> None:
    """HA releases without via_device_id in DeviceInfo get the identifier."""
    with patch.object(helper, "_VIA_DEVICE_ID", False):
        info = _wallbox_info({"uuid": "u"}, "S1", "meter-device-id")
    assert info["via_device"] == (DOMAIN, "S1")
    assert "via_device_id" not in info

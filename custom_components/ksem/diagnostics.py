"""Diagnostics: what the KSEM delivered, without credentials and identifiers."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .coordinator import KsemConfigEntry

TO_REDACT = {
    CONF_HOST,
    CONF_PASSWORD,
    "unique_id",
    "serial",
    "serial_number",
    "Serial",
    "Mac",
    "uuid",
    "parent_uuid",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: KsemConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    data = entry.runtime_data
    return async_redact_data(
        {
            "entry": {
                "data": dict(entry.data),
                "unique_id": entry.unique_id,
            },
            "smartmeter": {
                "last_update_success": data.smartmeter.last_update_success,
                "data": data.smartmeter.data,
            },
            "wallbox": {
                "last_update_success": data.wallbox.last_update_success,
                "data": data.wallbox.data,
            },
            "modbus": {
                "last_update_success": data.modbus.last_update_success,
                # JSON keys must be strings
                "data": {str(k): v for k, v in (data.modbus.data or {}).items()},
            },
            "charge_mode": data.client.last_chargemode,
        },
        TO_REDACT,
    )

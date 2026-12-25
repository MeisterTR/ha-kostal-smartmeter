"""Kostal Smart Energy Meter (KSEM) and ENECTOR wallbox."""

from __future__ import annotations

import logging

from homeassistant.const import CONF_HOST, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.typing import ConfigType

from .api import InvalidAuth, KsemClient
from .const import DOMAIN
from .coordinator import (
    REST_ERRORS,
    KsemConfigEntry,
    KsemData,
    KsemModbusCoordinator,
    KsemSmartmeterCoordinator,
    KsemWallboxCoordinator,
)
from .helper import build_wallbox_device_info, first_evse_from_coordinator
from .modbus_helper import KsemModbusClient
from .modbus_map import SENSOR_DEFINITIONS
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: KsemConfigEntry) -> bool:
    """Set up the KSEM from a config entry."""
    host = entry.data[CONF_HOST]
    client = KsemClient(hass, host, entry.data[CONF_PASSWORD])
    modbus_client = KsemModbusClient(host)

    # Device info first: without it there is no serial for the unique IDs
    try:
        info = await client.get_device_info() or {}
    except InvalidAuth as err:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from err
    except REST_ERRORS as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_connect",
            translation_placeholders={"host": host},
        ) from err

    # Fallback keeps identifiers valid; (DOMAIN, None) would break the registry
    serial = info.get("Serial") or entry.entry_id

    # Entries of version 0.4.0 and older have no unique ID. Without it a changed
    # password or address would be refused as "different KSEM".
    if entry.unique_id is None and info.get("Serial"):
        hass.config_entries.async_update_entry(entry, unique_id=str(serial))

    smartmeter = KsemSmartmeterCoordinator(hass, entry, client)
    wallbox = KsemWallboxCoordinator(hass, entry, client)
    modbus = KsemModbusCoordinator(hass, entry, modbus_client)

    await smartmeter.async_config_entry_first_refresh()
    # Best effort: these recover on their own, entities stay unavailable meanwhile
    await wallbox.async_refresh()
    await modbus.async_refresh()

    # Plain dict: reading a DeviceInfo like one is deprecated since HA 2026.12
    meter_info = {
        "identifiers": {(DOMAIN, serial)},
        "name": "Smartmeter",
        "manufacturer": "Kostal",
        "model": info.get("ProductName"),
        "hw_version": info.get("DeviceType"),
        "sw_version": info.get("FirmwareVersion"),
        "serial_number": serial,
        "configuration_url": f"http://{host}",
    }
    if mac := info.get("Mac"):
        meter_info["connections"] = {(CONNECTION_NETWORK_MAC, mac)}

    # Registered now, so the wallbox can name it as its parent by device ID
    meter = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, **meter_info
    )

    wb = first_evse_from_coordinator(wallbox)
    entry.runtime_data = KsemData(
        client=client,
        modbus_client=modbus_client,
        smartmeter=smartmeter,
        wallbox=wallbox,
        modbus=modbus,
        serial=serial,
        device_info=DeviceInfo(**meter_info),
        meter_device_id=meter.id,
        wallbox_device_info=(
            build_wallbox_device_info(wb, serial, meter.id) if wb else None
        ),
    )

    _remove_old_entities(hass, entry, serial)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


def _remove_old_entities(
    hass: HomeAssistant, entry: KsemConfigEntry, serial: str
) -> None:
    """Remove entities of version 0.4.0 and older that were replaced.

    - "Min Charging Power" number: now a select, since the KSEM only knows
      four steps.
    - Wallbox values on the meter device: created when no wallbox was known at
      startup, and never had a value. They belong to the wallbox device.
    """
    registry = er.async_get(hass)
    old = [(Platform.NUMBER, f"{entry.entry_id}_ksem_mincharginpowerquota")]
    old += [
        (Platform.SENSOR, f"{serial}_obis_{addr}")
        for addr, spec in SENSOR_DEFINITIONS.items()
        if spec["device"] == "wallbox"
    ]
    for platform, unique_id in old:
        if entity_id := registry.async_get_entity_id(platform, DOMAIN, unique_id):
            registry.async_remove(entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: KsemConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        await entry.runtime_data.modbus_client.disconnect()
    return unload_ok


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: KsemConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow removing a wallbox device the KSEM no longer lists.

    The meter itself and a listed wallbox can't be removed; they would come
    back with the next update.
    """
    listed = {
        (DOMAIN, f"wallbox-{wb.get('uuid')}")
        for wb in (entry.runtime_data.wallbox.data or {}).get("evse") or []
    }
    return not any(
        ident in listed or ident == (DOMAIN, entry.runtime_data.serial)
        for ident in device.identifiers
    )

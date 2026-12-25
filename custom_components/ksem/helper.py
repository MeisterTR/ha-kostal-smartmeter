from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import KsemConfigEntry


def bearer_header(access_token: str) -> dict:
    """Authorization header for a bearer token."""
    return {"Authorization": f"Bearer {access_token}"}


def first_evse_from_coordinator(coord) -> dict | None:
    """The first wallbox of the coordinator data, preferring an available one."""
    if not coord or not getattr(coord, "data", None):
        return None
    evses = coord.data.get("evse") or []
    if not evses:
        return None
    for wb in evses:
        if wb.get("available"):
            return wb
    return evses[0]  # fallback: the first one, even if offline


# DeviceInfo links the parent by its device ID since HA 2026; the identifier
# tuple (via_device) stops working in HA 2027.8. Older releases only know that.
_VIA_DEVICE_ID = "via_device_id" in DeviceInfo.__annotations__


def wallbox_identifier(wb: dict) -> str:
    """Identifier of the wallbox device, also the start of its unique IDs."""
    return f"wallbox-{wb.get('uuid')}"


def build_wallbox_device_info(
    wb: dict, smartmeter_serial: str | None, meter_device_id: str | None = None
) -> DeviceInfo:
    """Single source of truth for the wallbox device.

    All platforms must attach their wallbox entities to this device; building
    it in several places led to two different wallbox devices in the registry.
    ``meter_device_id`` is the device registry ID of the meter, the parent.
    """
    details = wb.get("details") or {}
    parent: dict[str, Any] = {}
    if _VIA_DEVICE_ID and meter_device_id:
        parent["via_device_id"] = meter_device_id
    elif smartmeter_serial:
        parent["via_device"] = (DOMAIN, smartmeter_serial)
    return DeviceInfo(
        identifiers={(DOMAIN, wallbox_identifier(wb))},
        name=wb.get("label") or "Wallbox",
        manufacturer="Kostal",
        model=wb.get("model") or "Enector",
        serial_number=details.get("serial") or wb.get("uuid"),
        sw_version=details.get("version") or None,
        **parent,
    )


def wallbox_device_info(entry: KsemConfigEntry) -> DeviceInfo | None:
    """Return the wallbox device info, creating it once a wallbox is known."""
    data = entry.runtime_data
    if data.wallbox_device_info is None:
        wb = first_evse_from_coordinator(data.wallbox)
        if wb:
            data.wallbox_device_info = build_wallbox_device_info(
                wb, data.serial, data.meter_device_id
            )
    return data.wallbox_device_info


def setup_wallbox_entities(
    entry: KsemConfigEntry,
    factory: Callable[[dict, DeviceInfo], list[Entity]],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add wallbox entities now, or once as soon as the wallbox shows up.

    ``factory(wb, device_info)`` returns the entities. Before, every platform
    had its own copy of this: the select platform added its entities again on
    every coordinator update, and no platform removed its listener on unload,
    so the old coordinator kept polling after a reload.
    """
    coordinator = entry.runtime_data.wallbox
    added = False

    @callback
    def _try_add() -> None:
        nonlocal added
        if added:
            return
        device_info = wallbox_device_info(entry)
        wb = first_evse_from_coordinator(coordinator)
        if device_info is None or wb is None:
            return
        added = True
        async_add_entities(factory(wb, device_info))

    _try_add()
    if not added:
        entry.async_on_unload(coordinator.async_add_listener(_try_add))


def _split_camel(text: str) -> str:
    """'ChargingNormal' -> 'Charging Normal'."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text or "").strip()


def parse_wallbox_state(raw: str) -> tuple[str | None, str | None]:
    """Parse the KSEM REST ``state`` string into (main, sub) display strings.

    The KSEM e-mobility API returns a compound camelCase value of the form
    ``state<Main>SubState<Sub>`` (the ``SubState<Sub>`` part is optional).

    Examples:
        ``stateChargingSubStateChargingNormal`` -> ("Charging", "Charging Normal")
        ``stateFinishedSubStateChargingEnabled`` -> ("Finished", "Charging Enabled")
        ``stateOffline`` -> ("Offline", None)
        ``""`` -> (None, None)
    """
    if not raw:
        return (None, None)
    body = raw.removeprefix("state")
    if "SubState" in body:
        main, _, sub = body.partition("SubState")
    else:
        main, sub = body, ""
    return (_split_camel(main) or None, _split_camel(sub) or None)

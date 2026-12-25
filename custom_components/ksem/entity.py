"""Base entities of the Kostal Smartmeter integration."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine
from functools import wraps
from typing import Any, Concatenate

import aiohttp
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from .api import ChargeModeUnknown, InvalidAuth, SolarPlusNotActive
from .const import DOMAIN
from .coordinator import KsemWallboxCoordinator
from .helper import first_evse_from_coordinator


class KsemEntity[CoordinatorT: DataUpdateCoordinator[Any]](
    CoordinatorEntity[CoordinatorT]
):
    """An entity of the meter or the wallbox, named via translation keys."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: CoordinatorT, device_info: DeviceInfo, unique_id: str
    ) -> None:
        super().__init__(coordinator)
        self._attr_device_info = device_info
        self._attr_unique_id = unique_id


class KsemWallboxEntity(KsemEntity[KsemWallboxCoordinator]):
    """An entity of the wallbox: unavailable while no wallbox is listed."""

    @property
    def available(self) -> bool:
        return (
            super().available
            and first_evse_from_coordinator(self.coordinator) is not None
        )


def ksem_command[EntityT: KsemEntity[Any], **P, R](
    func: Callable[Concatenate[EntityT, P], Awaitable[R]],
) -> Callable[Concatenate[EntityT, P], Coroutine[Any, Any, R]]:
    """Turn errors of a write to the KSEM into translated HomeAssistantErrors.

    Without this, a failing action showed a raw aiohttp error in the UI.
    """

    @wraps(func)
    async def wrapper(self: EntityT, *args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await func(self, *args, **kwargs)
        except ChargeModeUnknown as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="charge_mode_unknown"
            ) from err
        except SolarPlusNotActive as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="solar_plus_not_active"
            ) from err
        except InvalidAuth as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err

    return wrapper

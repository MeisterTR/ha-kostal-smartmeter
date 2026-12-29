import datetime
import logging
from typing import Any

import aiohttp
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .helper import bearer_header

_LOGGER = logging.getLogger(__name__)

# The KSEM answers within a second when it is healthy. Without an explicit
# timeout a hanging request would block a coordinator update for minutes.
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=15)

# Renew the token a little before the KSEM considers it expired.
TOKEN_MARGIN = datetime.timedelta(seconds=30)

# Consumer groups of the KSEM: wallboxes, home battery
DEVICE_TYPE_EV = "DEVICE_TYPE_ELECTRIC_VEHICLE"
DEVICE_TYPE_BATTERY = "DEVICE_TYPE_BATTERY"

# (mincharginpowerquota, minpvpowerquota) the KSEM web interface sends with
# the modes that have no adjustable quotas
FIXED_QUOTAS = {"lock": (0, 0), "grid": (0, 0), "pv": (0, 100)}


def solar_plus_quotas(chargemode: dict[str, Any]) -> tuple[Any, Any]:
    """Quotas of the Solar Plus mode: (min charging power, min PV power).

    ``chargemode`` is a charge mode message of the KSEM. In the other modes
    its current quotas are fixed ones, the "last..." fields hold those of
    Solar Plus. None = not in the message.
    """
    charge = chargemode.get("mincharginpowerquota")
    pv = chargemode.get("minpvpowerquota")
    if chargemode.get("mode") != "hybrid":
        charge = chargemode.get("lastminchargingpowerquota", charge)
        pv = chargemode.get("lastminpvpowerquota", pv)
    return charge, pv


class Tokens:
    """Hält Access-Token und Ablaufdatum"""

    def __init__(self, access_token: str, token_type: str, expires_in: int):
        self.access_token = access_token
        self.expire_date = (
            datetime.datetime.now()
            + datetime.timedelta(seconds=expires_in or 0)
            - TOKEN_MARGIN
        )
        _LOGGER.debug("Token erstellt, gültig bis %s", self.expire_date)

    @property
    def expired(self) -> bool:
        return datetime.datetime.now() >= self.expire_date


class InvalidAuth(Exception):
    """Fehlerhafte Authentifizierung"""


class ChargeModeUnknown(Exception):
    """Charge mode or Solar Plus quotas not known yet, so they can't be kept."""


class SolarPlusNotActive(Exception):
    """The quotas can only be changed while the Solar Plus mode is active."""


class KsemClient:
    """Client für REST-Aufrufe an die KSEM API mit Token-Refresh"""

    def __init__(self, hass, host: str, password: str) -> None:
        self.hass = hass
        self.host = host.strip().rstrip("/")
        self.password = password
        self.token: Tokens | None = None
        # Last charge mode message of the WebSocket (select.py); the KSEM only
        # accepts the complete charge mode payload, so unchanged values come
        # from here.
        self.last_chargemode: dict[str, Any] = {}
        _LOGGER.debug("KsemClient initialisiert für Host %s", self.host)

    async def _auth(self, session) -> None:
        url = f"http://{self.host}/api/web-login/token"
        data = {
            "grant_type": "password",
            "client_id": "emos",
            "client_secret": "56951025",
            "username": "admin",
            "password": self.password,
        }
        _LOGGER.debug("Auth POST %s", url)
        async with session.post(url, data=data, timeout=REQUEST_TIMEOUT) as resp:
            # A wrong password is answered with 400/401, not with a JSON error
            if resp.status in (400, 401, 403):
                raise InvalidAuth(f"Login abgelehnt (HTTP {resp.status})")
            resp.raise_for_status()
            token_data = await resp.json(content_type=None)
        if not isinstance(token_data, dict) or "error" in token_data:
            raise InvalidAuth("Unauthorized")
        self.token = Tokens(
            token_data["access_token"],
            token_data.get("token_type", ""),
            token_data.get("expires_in", 0),
        )

    async def _ensure_token(self, session) -> None:
        if not self.token or self.token.expired:
            await self._auth(session)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        data=None,
        json=None,
        headers: dict | None = None,
        text_mode: bool = False,
    ) -> Any:
        session = async_get_clientsession(self.hass)
        await self._ensure_token(session)
        url = f"http://{self.host}{path}"

        for attempt in (1, 2):
            req_headers = bearer_header(self.token.access_token)
            if headers:
                req_headers.update(headers)
            _LOGGER.debug("%s %s - Data: %s", method, url, json or data)
            async with session.request(
                method,
                url,
                headers=req_headers,
                data=data,
                json=json,
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                # The KSEM answers an expired token with 401 or sometimes 500
                if resp.status in (401, 500) and attempt == 1:
                    _LOGGER.debug("Status %s, re-authenticating", resp.status)
                    await self._auth(session)
                    continue
                if resp.status == 204:
                    return None
                resp.raise_for_status()
                if text_mode:
                    return await resp.text()
                result = await resp.json(content_type=None)
                _LOGGER.debug("Daten erhalten: %s", result)
                return result
        return None

    async def _get(self, path: str) -> Any:
        return await self._request("GET", path)

    async def _put(self, path: str, **kwargs) -> Any:
        return await self._request("PUT", path, **kwargs)

    async def get_device_status(self) -> dict:
        return await self._get("/api/device-settings/deviceusage")

    async def get_device_info(self) -> dict:
        return await self._get("/api/device-settings")

    async def get_evse_list(self):
        """Liefert die Liste aller Wallboxen (EVSE) mit UUID etc."""
        return await self._get("/api/e-mobility/evselist")

    async def get_evse_details(self, evse_id):
        """Liefert Geräte-Details einer Wallbox."""
        return await self._get(f"/api/evse-kostal/evse/{evse_id}/details")

    async def get_evse_state(self):
        """Liefert den aktuellen Status (z. B. charging) einer Wallbox."""
        return await self._get("/api/e-mobility/state")

    async def set_charge_mode(
        self,
        mode: str | None = None,
        mincharginpowerquota: int | None = None,
        minpvpowerquota: int | None = None,
    ) -> None:
        """Write the charge mode; values not given are kept from the last state.

        The last state comes from the charge mode WebSocket (select.py). The
        KSEM only accepts the complete payload, so a missing mode must not be
        replaced by a default: the old default "lock" stopped charging when
        only a quota was changed.

        The quotas belong to the Solar Plus mode ("hybrid") and can only be
        changed while it is active. The KSEM (firmware 2.8.1) keeps them in
        its "last..." fields when the mode is left and restores them when it
        is selected again. They are only written as read from the KSEM: while
        they are not known, every mode is refused with ChargeModeUnknown.
        Whatever a request contains for them in another
        mode is dropped. The payload is the one of the KSEM web interface,
        with the fixed quotas of the other modes (FIXED_QUOTAS).
        """
        cache = self.last_chargemode

        mode = mode or cache.get("mode")
        if not mode:
            raise ChargeModeUnknown(
                "Current charge mode not received from the KSEM yet"
            )

        if mode != "hybrid" and (
            mincharginpowerquota is not None or minpvpowerquota is not None
        ):
            raise SolarPlusNotActive("The Solar Plus mode is not active")

        min_charge, min_pv = solar_plus_quotas(cache)
        if mincharginpowerquota is not None:
            min_charge = mincharginpowerquota
        if minpvpowerquota is not None:
            min_pv = minpvpowerquota
        if min_charge is None or min_pv is None:
            raise ChargeModeUnknown("Solar Plus quotas not received from the KSEM yet")

        active_charge, active_pv = FIXED_QUOTAS.get(mode, (min_charge, min_pv))
        payload = {
            "mode": mode,
            "mincharginpowerquota": active_charge,
            "minpvpowerquota": active_pv,
            "lastminchargingpowerquota": min_charge,
            "lastminpvpowerquota": min_pv,
            "controlledby": 0,
        }

        await self._put("/api/e-mobility/config/chargemode", json=payload)

        # Keep the cache in step until the WebSocket echoes the change
        self.last_chargemode = {**cache, **payload}

    async def get_phase_switching(self):
        return await self._get("/api/e-mobility/config/phaseswitching")

    async def set_phase_switching(self, phase_usage: int):
        """Switch the phases with the two calls of the KSEM web interface.

        "config/phaseswitching" only stores the setting, "phaseusage" applies
        it to the wallbox (issue #35, confirmed on an ENECTOR AC 3.7/11).
        """
        for path in (
            "/api/e-mobility/config/phaseswitching",
            "/api/e-mobility/phaseusage",
        ):
            # The KSEM often answers without JSON or a content type
            await self._put(path, json={"phase_usage": phase_usage}, text_mode=True)

    async def set_timebased_charge(self, schedule: list[dict[str, int]]) -> None:
        """Write the weekly charging schedule (always all seven days).

        Every entry holds from its start until the next one. The KSEM starts
        Time Mode by itself and has no endpoint to read the schedule back.
        """
        await self._put(
            "/api/e-mobility/timebasedCharge", json=schedule, text_mode=True
        )

    async def get_consumer_groups(self) -> Any:
        """Priority and battery usage of the wallbox and the home battery."""
        return await self._get("/api/flow-control/limit-receiver-groups")

    async def set_battery_usage(self, enabled: bool) -> None:
        """Allow or forbid the wallbox to use the home battery."""
        await self._put(
            "/api/flow-control/config/battery-usage",
            json={"type": DEVICE_TYPE_EV, "use_battery": enabled},
            text_mode=True,
        )

    async def get_energyflow_config(self) -> Any:
        """Battery usage on firmware without get_consumer_groups()."""
        return await self._get("/api/kostal-energyflow/configuration")

    async def set_battery_usage_legacy(self, enabled: bool) -> None:
        """As set_battery_usage(), for firmware without it.

        Firmware 2.8.1 still accepts and stores this value, but ignores it.
        """
        await self._put(
            "/api/kostal-energyflow/configuration/batteryusage",
            data="true" if enabled else "false",
            headers={"Content-Type": "text/plain"},
            text_mode=True,
        )

    async def set_pause_charging(self, uuid: str, pause_active: bool):
        await self._put(
            f"/api/e-mobility/evse/{uuid}/setcharging",
            json={"pause": pause_active},
            text_mode=True,
        )

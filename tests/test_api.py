"""REST client (logic that would live in a library in HA core)."""

import datetime
from http import HTTPStatus
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.ksem.api import (
    REQUEST_TIMEOUT,
    ChargeModeUnknown,
    InvalidAuth,
    KsemClient,
    SolarPlusNotActive,
    Tokens,
)

from .conftest import BASE, HOST, UUID, mock_response

TOKEN = f"{BASE}/api/web-login/token"
INFO = f"{BASE}/api/device-settings"


def _token(aioclient_mock: AiohttpClientMocker, **kwargs) -> None:
    aioclient_mock.post(
        TOKEN,
        **(kwargs or {"json": {"access_token": "tok", "expires_in": 3600}}),
    )


def _logins(aioclient_mock: AiohttpClientMocker) -> int:
    return sum(1 for c in aioclient_mock.mock_calls if c[1].path.endswith("/token"))


@pytest.fixture
def client(hass: HomeAssistant) -> KsemClient:
    return KsemClient(hass, f" {HOST}/ ", "pw")


def test_host_cleaned(client: KsemClient) -> None:
    assert client.host == HOST


def test_token_expiry(freezer: FrozenDateTimeFactory) -> None:
    token = Tokens("tok", "bearer", 3600)
    freezer.tick(datetime.timedelta(seconds=3569))
    assert not token.expired
    freezer.tick(datetime.timedelta(seconds=1))  # 30 s margin
    assert token.expired
    assert Tokens("tok", "bearer", None).expired


async def test_token_reused(
    client: KsemClient, aioclient_mock: AiohttpClientMocker
) -> None:
    _token(aioclient_mock)
    aioclient_mock.get(INFO, json={"Serial": "1"})
    assert await client.get_device_info() == {"Serial": "1"}
    assert await client.get_device_info() == {"Serial": "1"}
    assert _logins(aioclient_mock) == 1
    get = aioclient_mock.mock_calls[-1]
    assert get[3]["Authorization"] == "Bearer tok"


async def test_token_renewed_when_expired(
    client: KsemClient,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    _token(aioclient_mock)
    aioclient_mock.get(INFO, json={})
    await client.get_device_info()
    freezer.tick(datetime.timedelta(seconds=3571))
    await client.get_device_info()
    assert _logins(aioclient_mock) == 2


@pytest.mark.parametrize("status", [401, 500])
async def test_reauth_once_on_expired_token(
    client: KsemClient, aioclient_mock: AiohttpClientMocker, status: int
) -> None:
    """The KSEM answers an expired token with 401 or 500: log in again once."""
    answers = [status, 200]

    async def _info(method, url, data):
        return mock_response(method, url.path, status=answers.pop(0), json={"ok": 1})

    _token(aioclient_mock)
    aioclient_mock.get(INFO, side_effect=_info)
    assert await client.get_device_info() == {"ok": 1}
    assert _logins(aioclient_mock) == 2


async def test_reauth_does_not_loop(
    client: KsemClient, aioclient_mock: AiohttpClientMocker
) -> None:
    _token(aioclient_mock)
    aioclient_mock.get(INFO, status=401)
    with pytest.raises(aiohttp.ClientResponseError):
        await client.get_device_info()
    assert _logins(aioclient_mock) == 2
    assert (
        sum(1 for c in aioclient_mock.mock_calls if c[1].path == INFO[len(BASE) :]) == 2
    )


async def test_other_http_error_raises(
    client: KsemClient, aioclient_mock: AiohttpClientMocker
) -> None:
    _token(aioclient_mock)
    aioclient_mock.get(INFO, status=404)
    with pytest.raises(aiohttp.ClientResponseError):
        await client.get_device_info()
    assert _logins(aioclient_mock) == 1


async def test_no_content_and_text(
    client: KsemClient, aioclient_mock: AiohttpClientMocker
) -> None:
    _token(aioclient_mock)
    aioclient_mock.put(f"{BASE}/api/e-mobility/config/phaseswitching", text="accepted")
    aioclient_mock.put(f"{BASE}/api/e-mobility/phaseusage", status=204)
    aioclient_mock.put(f"{BASE}/api/e-mobility/evse/{UUID}/setcharging", status=204)
    assert await client.set_phase_switching(1) is None
    assert await client.set_pause_charging(UUID, True) is None


async def test_json_without_content_type(
    client: KsemClient, aioclient_mock: AiohttpClientMocker
) -> None:
    """The KSEM often omits the JSON content type."""
    _token(aioclient_mock)
    aioclient_mock.get(
        INFO, text='{"Serial": "9"}', headers={"Content-Type": "text/plain"}
    )
    assert await client.get_device_info() == {"Serial": "9"}


@pytest.mark.parametrize(
    "login",
    [
        {"status": HTTPStatus.BAD_REQUEST},
        {"status": HTTPStatus.UNAUTHORIZED},
        {"status": HTTPStatus.FORBIDDEN},
        {"json": {"error": "invalid_grant"}},
        {"json": ["not", "a", "dict"]},
    ],
)
async def test_invalid_auth(
    client: KsemClient, aioclient_mock: AiohttpClientMocker, login: dict
) -> None:
    _token(aioclient_mock, **login)
    with pytest.raises(InvalidAuth):
        await client.get_device_info()


async def test_login_server_error(
    client: KsemClient, aioclient_mock: AiohttpClientMocker
) -> None:
    _token(aioclient_mock, status=HTTPStatus.SERVICE_UNAVAILABLE)
    with pytest.raises(aiohttp.ClientResponseError):
        await client.get_device_info()


async def test_login_payload(
    client: KsemClient, aioclient_mock: AiohttpClientMocker
) -> None:
    _token(aioclient_mock)
    aioclient_mock.get(INFO, json={})
    await client.get_device_info()
    assert aioclient_mock.mock_calls[0][2] == {
        "grant_type": "password",
        "client_id": "emos",
        "client_secret": "56951025",
        "username": "admin",
        "password": "pw",
    }


@pytest.mark.parametrize(
    ("method", "args", "path"),
    [
        ("get_device_status", (), "/api/device-settings/deviceusage"),
        ("get_device_info", (), "/api/device-settings"),
        ("get_evse_list", (), "/api/e-mobility/evselist"),
        ("get_evse_details", (UUID,), f"/api/evse-kostal/evse/{UUID}/details"),
        ("get_evse_state", (), "/api/e-mobility/state"),
        ("get_phase_switching", (), "/api/e-mobility/config/phaseswitching"),
        ("get_consumer_groups", (), "/api/flow-control/limit-receiver-groups"),
        ("get_energyflow_config", (), "/api/kostal-energyflow/configuration"),
    ],
)
async def test_getters(
    client: KsemClient,
    aioclient_mock: AiohttpClientMocker,
    method: str,
    args: tuple,
    path: str,
) -> None:
    _token(aioclient_mock)
    aioclient_mock.get(f"{BASE}{path}", json={"path": path})
    assert await getattr(client, method)(*args) == {"path": path}
    assert aioclient_mock.mock_calls[-1][0] == "GET"


async def test_setters(client: KsemClient, aioclient_mock: AiohttpClientMocker) -> None:
    _token(aioclient_mock)
    aioclient_mock.put(f"{BASE}/api/e-mobility/config/phaseswitching", text="")
    aioclient_mock.put(f"{BASE}/api/e-mobility/phaseusage", text="")
    aioclient_mock.put(f"{BASE}/api/flow-control/config/battery-usage", text="")
    aioclient_mock.put(
        f"{BASE}/api/kostal-energyflow/configuration/batteryusage", text=""
    )
    aioclient_mock.put(f"{BASE}/api/e-mobility/evse/{UUID}/setcharging", text="")

    await client.set_phase_switching(2)
    assert aioclient_mock.mock_calls[-1][2] == {"phase_usage": 2}
    for enabled in (True, False):
        await client.set_battery_usage(enabled)
        assert aioclient_mock.mock_calls[-1][1].path == (
            "/api/flow-control/config/battery-usage"
        )
        assert aioclient_mock.mock_calls[-1][2] == {
            "type": "DEVICE_TYPE_ELECTRIC_VEHICLE",
            "use_battery": enabled,
        }
    await client.set_battery_usage_legacy(True)
    assert aioclient_mock.mock_calls[-1][2] == "true"
    assert aioclient_mock.mock_calls[-1][3]["Content-Type"] == "text/plain"
    assert aioclient_mock.mock_calls[-1][3]["Authorization"] == "Bearer tok"
    await client.set_battery_usage_legacy(False)
    assert aioclient_mock.mock_calls[-1][2] == "false"
    await client.set_pause_charging(UUID, False)
    assert aioclient_mock.mock_calls[-1][2] == {"pause": False}


class TestSetChargeMode:
    """The KSEM wants the full payload; missing values come from the cache."""

    @pytest.fixture(autouse=True)
    def _mock(self, aioclient_mock: AiohttpClientMocker) -> None:
        _token(aioclient_mock)
        aioclient_mock.put(f"{BASE}/api/e-mobility/config/chargemode", status=204)

    @staticmethod
    def _payload(aioclient_mock: AiohttpClientMocker) -> dict:
        puts = [c for c in aioclient_mock.mock_calls if c[0] == "PUT"]
        return puts[-1][2]

    async def test_unknown_mode_refused(
        self, client: KsemClient, aioclient_mock: AiohttpClientMocker
    ) -> None:
        with pytest.raises(ChargeModeUnknown):
            await client.set_charge_mode(minpvpowerquota=50)
        assert aioclient_mock.call_count == 0

    @pytest.mark.parametrize("mode", ["lock", "grid", "pv", "hybrid"])
    @pytest.mark.parametrize(
        "cache", [{}, {"mode": "hybrid", "mincharginpowerquota": 50}]
    )
    async def test_mode_refused_without_quotas(
        self,
        client: KsemClient,
        aioclient_mock: AiohttpClientMocker,
        mode: str,
        cache: dict[str, Any],
    ) -> None:
        """No made-up quotas: they would replace those stored in the KSEM."""
        client.last_chargemode = cache
        with pytest.raises(ChargeModeUnknown):
            await client.set_charge_mode(mode=mode)
        assert aioclient_mock.call_count == 0
        assert client.last_chargemode == cache

    async def test_cache_fills_and_follows(
        self, client: KsemClient, aioclient_mock: AiohttpClientMocker
    ) -> None:
        client.last_chargemode = {
            "mode": "hybrid",
            "mincharginpowerquota": 25,
            "minpvpowerquota": 40,
            "other": "kept",
        }
        await client.set_charge_mode(mincharginpowerquota=0)
        payload = self._payload(aioclient_mock)
        assert payload["mode"] == "hybrid"
        assert payload["mincharginpowerquota"] == 0  # 0 is a value, not "missing"
        assert payload["minpvpowerquota"] == 40
        assert payload["lastminchargingpowerquota"] == 0

        assert client.last_chargemode["mincharginpowerquota"] == 0
        assert client.last_chargemode["other"] == "kept"

        await client.set_charge_mode(minpvpowerquota=0)
        payload = self._payload(aioclient_mock)
        assert payload["mincharginpowerquota"] == 0
        assert payload["minpvpowerquota"] == 0

    @pytest.mark.parametrize(
        ("mode", "charge", "pv"),
        [("lock", 0, 0), ("grid", 0, 0), ("pv", 0, 100)],
    )
    async def test_solar_plus_quotas_survive_other_modes(
        self,
        client: KsemClient,
        aioclient_mock: AiohttpClientMocker,
        mode: str,
        charge: int,
        pv: int,
    ) -> None:
        """Other modes send fixed quotas and keep those of Solar Plus."""
        client.last_chargemode = {
            "mode": "hybrid",
            "mincharginpowerquota": 50,
            "minpvpowerquota": 40,
            # older than the current ones: must not win
            "lastminchargingpowerquota": 100,
            "lastminpvpowerquota": 30,
        }
        last = {"lastminchargingpowerquota": 50, "lastminpvpowerquota": 40}
        await client.set_charge_mode(mode=mode)
        assert self._payload(aioclient_mock) == {
            "mode": mode,
            "mincharginpowerquota": charge,
            "minpvpowerquota": pv,
            **last,
            "controlledby": 0,
        }
        await client.set_charge_mode(mode="hybrid")
        assert self._payload(aioclient_mock) == {
            "mode": "hybrid",
            "mincharginpowerquota": 50,
            "minpvpowerquota": 40,
            **last,
            "controlledby": 0,
        }

    async def test_solar_plus_after_lock_in_the_web_interface(
        self, client: KsemClient, aioclient_mock: AiohttpClientMocker
    ) -> None:
        """Before 0.7.1 this sent 0 % for both."""
        client.last_chargemode = {
            "mode": "lock",
            "mincharginpowerquota": 0,
            "minpvpowerquota": 0,
            "lastminchargingpowerquota": 75,
            "lastminpvpowerquota": 60,
            "controlledby": 0,
        }
        await client.set_charge_mode(mode="hybrid")
        payload = self._payload(aioclient_mock)
        assert payload["mincharginpowerquota"] == 75
        assert payload["minpvpowerquota"] == 60

    @pytest.mark.parametrize("mode", ["lock", "grid", "pv"])
    @pytest.mark.parametrize("quota", ["mincharginpowerquota", "minpvpowerquota"])
    async def test_quota_refused_in_another_mode(
        self,
        client: KsemClient,
        aioclient_mock: AiohttpClientMocker,
        mode: str,
        quota: str,
    ) -> None:
        """The KSEM would drop the value (seen on firmware 2.8.1)."""
        client.last_chargemode = last = {
            "mode": mode,
            "lastminchargingpowerquota": 75,
            "lastminpvpowerquota": 60,
        }
        with pytest.raises(SolarPlusNotActive):
            await client.set_charge_mode(**{quota: 0})
        assert aioclient_mock.call_count == 0
        assert client.last_chargemode == last

    async def test_cache_untouched_when_refused(
        self, client: KsemClient, aioclient_mock: AiohttpClientMocker
    ) -> None:
        aioclient_mock.clear_requests()
        _token(aioclient_mock)
        aioclient_mock.put(f"{BASE}/api/e-mobility/config/chargemode", status=400)
        client.last_chargemode = last = {
            "mode": "pv",
            "lastminchargingpowerquota": 75,
            "lastminpvpowerquota": 60,
        }
        with pytest.raises(aiohttp.ClientResponseError):
            await client.set_charge_mode(mode="grid")
        assert client.last_chargemode == last


async def test_every_request_has_a_timeout(hass: HomeAssistant) -> None:
    """A hanging KSEM must not block an update for minutes."""
    seen: list[tuple[str, object]] = []

    class _Resp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        def raise_for_status(self):
            return None

        async def json(self, content_type=None):
            return {"access_token": "tok", "expires_in": 3600}

    class _Session:
        def post(self, url, **kwargs):
            seen.append(("post", kwargs.get("timeout")))
            return _Resp()

        def request(self, method, url, **kwargs):
            seen.append((method, kwargs.get("timeout")))
            return _Resp()

    with patch(
        "custom_components.ksem.api.async_get_clientsession",
        return_value=_Session(),
    ):
        await KsemClient(hass, HOST, "pw").get_device_info()
    assert seen == [("post", REQUEST_TIMEOUT), ("GET", REQUEST_TIMEOUT)]
    assert REQUEST_TIMEOUT.total == 15

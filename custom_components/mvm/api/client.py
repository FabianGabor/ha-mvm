"""Requests of the MVM API."""

import json
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import aiohttp

from .auth import MvmAuth, check_status
from .const import (
    API_URL,
    APPLICATION_PLATFORM,
    APPLICATION_VERSION,
    TIMEOUT_SECONDS,
)
from .errors import (
    MvmAuthError,
    MvmConnectionError,
    MvmParseError,
    MvmRateLimitError,
    MvmRejectedError,
    MvmUnknownOutcomeError,
)
from .models import (
    DictationResult,
    DictationStatus,
    Invoices,
    Meter,
    Place,
    ReadingInput,
)
from .parsers import (
    parse_active_profile,
    parse_dictation,
    parse_invoices,
    parse_meters,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

_TIMEOUT = aiohttp.ClientTimeout(total=TIMEOUT_SECONDS)
_METERS = "meroora/v3/meroorak"
_PROFILES = "api/v1/felhasznaloi-profil/list"
_INVOICES = "api/v1/szamla/list"
_DICTATION = "meroora/v3/diktalas"


class MvmClient:
    """Data of one MVM account."""

    def __init__(self, session: aiohttp.ClientSession, auth: MvmAuth) -> None:
        """Use the caller's session."""
        self._session = session
        self._auth = auth
        self._profile: str | None = None

    async def async_load_profile(self) -> None:
        """Select the profile that is active in the account."""
        # The old selection stays while loading, for the requests running meanwhile,
        # and after a connection error, which says nothing about the profile.
        try:
            data = await self._async_request(
                "POST", _PROFILES, {"szegmens": "LAKOSSAGI"}, with_profile=False
            )
            self._profile = parse_active_profile(data)
        except MvmRejectedError, MvmParseError:
            self._profile = None
            raise

    async def async_get_meters(self) -> tuple[Meter, ...]:
        """Return the meters with their last readings and dictation periods."""
        return parse_meters(await self._async_request("POST", _METERS))

    async def async_get_invoices(self) -> Invoices:
        """Return the open and the latest invoices."""
        return parse_invoices(await self._async_request("GET", _INVOICES))

    async def async_validate_readings(
        self, place: Place, readings: Sequence[ReadingInput]
    ) -> DictationResult:
        """Let MVM judge the values without recording anything."""
        data = await self._async_request(
            "POST",
            f"{_DICTATION}/meroallas-validacio",
            _dictation_body(place, readings),
        )
        return parse_dictation(data, DictationStatus.PREPARED)

    async def async_start_dictation(
        self, place: Place, readings: Sequence[ReadingInput]
    ) -> DictationResult:
        """Open a dictation process; nothing is recorded until it is finished."""
        data = await self._async_request(
            "POST", f"{_DICTATION}/inditas", _dictation_body(place, readings)
        )
        return parse_dictation(data)

    async def async_finish_dictation(
        self,
        place: Place,
        readings: Sequence[ReadingInput],
        session_id: str,
    ) -> None:
        """
        Record the readings of a started dictation.

        The request is sent once: it is not repeated when the token is refused or
        the connection breaks. Without a readable answer the outcome is unknown.
        """
        body = {
            **_dictation_body(place, readings),
            "diktalasTipus": "HAGYOMANYOS",
            "diktalasSessionId": session_id,
            "jovahagyas": True,
        }
        # Before the boundary of the unknown outcome: if this fails, nothing was sent.
        token = await self._auth.async_access_token()
        try:
            data = await self._async_request(
                "PUT", f"{_DICTATION}/befejezes", body, token=token
            )
        except MvmRateLimitError:
            # MVM refused the request, so nothing was recorded.
            raise
        except (MvmConnectionError, MvmParseError) as err:
            msg = "It is unknown whether MVM recorded the reading"
            raise MvmUnknownOutcomeError(msg) from err
        if isinstance(data, dict) and data.get("meroallasSztornozva") is True:
            msg = "MVM cancelled the reading"
            raise MvmRejectedError(msg)

    async def _async_request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = None,
        with_profile: bool = True,
    ) -> Any:
        profile = self._profile if with_profile else None
        # A request that brings its own token is sent exactly once.
        once = token is not None
        token = token or await self._auth.async_access_token()
        status, data = await self._async_send(method, path, body, token, profile)
        if status == HTTPStatus.UNAUTHORIZED and not once:
            # The server may have ended the session before the token expired.
            token = await self._auth.async_access_token(rejected=token)
            status, data = await self._async_send(method, path, body, token, profile)
        if status in (401, 403):
            msg = "MVM refused the token"
            raise MvmAuthError(msg)
        if status in (400, 404, 409, 422):
            msg = f"MVM refused the request (HTTP {status})"
            raise MvmRejectedError(msg)
        if status not in (200, 201, 204):
            msg = f"MVM answered HTTP {status}"
            raise MvmConnectionError(msg)
        return data

    async def _async_send(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        token: str,
        profile: str | None,
    ) -> tuple[int, Any]:
        headers = {
            "Accept": "application/json, application/problem+json",
            "Authorization": f"Bearer {token}",
            "Application-Platform": APPLICATION_PLATFORM,
            "Application-Version": APPLICATION_VERSION,
            "Language-Code": "hu",
        }
        if profile is not None:
            headers["Application-User-Profile"] = profile
        payload: dict[str, Any] = {"json": body}
        if method == "PUT" and body is not None:
            # The only PUT records a reading. aiohttp resends a PUT when a
            # kept-alive connection breaks, unless its body was a used-up stream.
            raw = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(raw))
            payload = {"data": _single_use(raw)}
        try:
            async with self._session.request(
                method,
                f"{API_URL}{path}",
                headers=headers,
                **payload,
                # A redirect would carry the token elsewhere.
                allow_redirects=False,
                # The status is checked here, whatever the session does.
                raise_for_status=False,
                timeout=_TIMEOUT,
            ) as response:
                check_status(response)
                if response.status not in (200, 201):
                    return response.status, None
                return response.status, await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            msg = "MVM cannot be reached"
            raise MvmConnectionError(msg) from err
        except ValueError:
            pass
        # Raised outside the handler: the JSON error would stay attached as the
        # context, with the response and its personal data.
        msg = "MVM's response is not JSON"
        raise MvmParseError(msg)


async def _single_use(data: bytes) -> AsyncIterator[bytes]:
    yield data


def _dictation_body(place: Place, readings: Sequence[ReadingInput]) -> dict[str, Any]:
    if place.partner_id is None:
        msg = "The partner ID of the place is unknown"
        raise MvmRejectedError(msg)
    return {
        "uzletiPartnerAzonosito": {"id": place.partner_id},
        "felhasznalasiHelyAzonosito": {"id": place.id},
        "meroallasok": [
            {
                "gyariSzam": reading.register.meter_serial,
                "meroallas": reading.value,
                "szamlaloAzonosito": reading.register.register_id,
                "szamlaloTipus": reading.register.register_type,
            }
            for reading in readings
        ],
    }

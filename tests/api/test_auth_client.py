"""Login, token refresh and requests, against a fake session."""

import asyncio
import base64
import json
from dataclasses import replace
from urllib.parse import parse_qs, urlencode, urlsplit

import aiohttp
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.mvm.api import (
    AuthorizationRequest,
    MvmAuth,
    MvmAuthError,
    MvmClient,
    MvmConnectionError,
    MvmParseError,
    MvmRateLimitError,
    MvmRedirectError,
    MvmRejectedError,
    ReadingInput,
)
from custom_components.mvm.api import auth as auth_module
from custom_components.mvm.api.auth import _token_claims
from custom_components.mvm.api.const import AUTHORIZATION_URL, TOKEN_URL
from custom_components.mvm.api.parsers import parse_meters
from tests.conftest import (
    DICTATION_URL,
    INVOICES_URL,
    METERS_URL,
    SUBJECT,
    meters_payload,
    token_response,
)

FINISH_URL = f"{DICTATION_URL}/befejezes"


@pytest.fixture
async def session(aioclient_mock: AiohttpClientMocker) -> aiohttp.ClientSession:
    return aioclient_mock.create_session(asyncio.get_running_loop())


def redirect(request: AuthorizationRequest, **query: str) -> str:
    query = {"state": request.state, "code": "c1", **query}
    return f"omniapp://login?{urlencode(query)}"


def test_authorization_request() -> None:
    request = AuthorizationRequest.create()
    query = parse_qs(urlsplit(request.url).query)
    assert request.url.startswith(AUTHORIZATION_URL)
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] == [request.state]
    assert request.verifier not in request.url
    assert request.verifier not in repr(request)
    assert AuthorizationRequest.create().state != request.state


@pytest.mark.parametrize(
    "line",
    [
        "{url}",
        "  {url}\n",
        "Failed to launch '{url}' because the scheme does not have a handler.",
    ],
)
def test_code_from_pasted_text(line: str) -> None:
    request = AuthorizationRequest.create()
    assert request.code_from(line.format(url=redirect(request))) == "c1"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "https://belepes.mvmnext.hu/?code=c1",
        "omniapp://login?code=c1&state=other",
        "omniapp://login?error=access_denied",
    ],
)
def test_foreign_text_is_refused(text: str) -> None:
    with pytest.raises(MvmRedirectError):
        AuthorizationRequest.create().code_from(text)


async def test_exchange(session, aioclient_mock) -> None:
    aioclient_mock.post(TOKEN_URL, json=token_response())
    stored: list[str] = []
    auth = MvmAuth(session, on_refresh_token=stored.append)
    request = AuthorizationRequest.create()
    tokens = await auth.async_exchange(request, redirect(request))
    assert tokens.subject == SUBJECT
    assert tokens.username is None
    assert stored == ["refresh-1"]
    assert "refresh-1" not in repr(tokens)
    assert await auth.async_access_token() == tokens.access_token
    sent = aioclient_mock.mock_calls[0][2]
    assert sent["code"] == "c1"
    assert sent["code_verifier"] == request.verifier
    assert len(aioclient_mock.mock_calls) == 1


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"status": 400}, MvmAuthError),
        ({"status": 302}, MvmConnectionError),
        ({"status": 500}, MvmConnectionError),
        ({"status": 429, "headers": {"Retry-After": "60"}}, MvmRateLimitError),
        ({"json": {"access_token": "a"}}, MvmParseError),
        ({"json": {**token_response(), "access_token": "bad"}}, MvmParseError),
        ({"text": "<html>"}, MvmParseError),
        ({"exc": aiohttp.ClientError()}, MvmConnectionError),
    ],
)
async def test_refresh_failures(session, aioclient_mock, answer, error) -> None:
    aioclient_mock.post(TOKEN_URL, **answer)
    with pytest.raises(error):
        await MvmAuth(session, "refresh-0").async_access_token()


async def test_not_logged_in(session) -> None:
    with pytest.raises(MvmAuthError):
        await MvmAuth(session).async_access_token()


async def test_expired_access_token_is_refreshed(
    session, aioclient_mock, monkeypatch
) -> None:
    aioclient_mock.post(TOKEN_URL, json=token_response())
    clock = [1000.0]
    monkeypatch.setattr(auth_module.time, "monotonic", lambda: clock[0])
    auth = MvmAuth(session, "refresh-0")
    await auth.async_access_token()
    await auth.async_access_token()
    assert len(aioclient_mock.mock_calls) == 1
    clock[0] += 300
    await auth.async_access_token()
    assert len(aioclient_mock.mock_calls) == 2


def client(session) -> MvmClient:
    return MvmClient(session, MvmAuth(session, "refresh-0"))


async def test_headers(session, aioclient_mock) -> None:
    aioclient_mock.post(TOKEN_URL, json=token_response())
    aioclient_mock.post(METERS_URL, json=meters_payload())
    assert len(await client(session).async_get_meters()) == 2
    headers = aioclient_mock.mock_calls[-1][3]
    assert headers["Authorization"].startswith("Bearer ")
    assert "Application-User-Profile" not in headers


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"status": 401}, MvmAuthError),
        ({"status": 403}, MvmAuthError),
        ({"status": 400}, MvmRejectedError),
        ({"status": 302}, MvmConnectionError),
        ({"status": 502}, MvmConnectionError),
        ({"status": 429}, MvmRateLimitError),
        ({"text": "<html>"}, MvmParseError),
        ({"exc": TimeoutError()}, MvmConnectionError),
    ],
)
async def test_request_failures(session, aioclient_mock, answer, error) -> None:
    aioclient_mock.post(TOKEN_URL, json=token_response())
    aioclient_mock.post(METERS_URL, **answer)
    with pytest.raises(error):
        await client(session).async_get_meters()


async def test_unauthorized_is_retried_once(session, aioclient_mock) -> None:
    aioclient_mock.post(TOKEN_URL, json=token_response())
    aioclient_mock.post(METERS_URL, status=401)
    with pytest.raises(MvmAuthError):
        await client(session).async_get_meters()
    # token, request, new token, request
    assert len(aioclient_mock.mock_calls) == 4


@pytest.mark.parametrize("token", [None, 5, ""])
async def test_invalid_refresh_token_is_not_stored(
    session, aioclient_mock, token
) -> None:
    aioclient_mock.post(TOKEN_URL, json={**token_response(), "refresh_token": token})
    stored: list[str] = []
    with pytest.raises(MvmParseError):
        await MvmAuth(session, "refresh-0", stored.append).async_access_token()
    assert stored == []


async def test_failed_save_is_repeated(session, aioclient_mock) -> None:
    aioclient_mock.post(TOKEN_URL, json=token_response())
    stored: list[str] = []
    failures = [OSError("disk full")]

    def store(token: str) -> None:
        if failures:
            raise failures.pop()
        stored.append(token)

    auth = MvmAuth(session, "refresh-0", store)
    with pytest.raises(OSError, match="disk full"):
        await auth.async_access_token()
    await auth.async_access_token()
    assert stored == ["refresh-1"]
    assert len(aioclient_mock.mock_calls) == 1


async def test_refused_token_is_refreshed_once(session, aioclient_mock) -> None:
    aioclient_mock.post(TOKEN_URL, json=token_response())
    auth = MvmAuth(session, "refresh-0")
    await auth.async_access_token()
    await auth.async_access_token(rejected="an-older-token")
    assert len(aioclient_mock.mock_calls) == 1


@pytest.mark.parametrize("subject", [None, 5, "", "  "])
def test_token_without_subject(subject: object) -> None:
    payload = base64.urlsafe_b64encode(json.dumps({"sub": subject}).encode())
    with pytest.raises(MvmParseError):
        _token_claims(f"x.{payload.decode().rstrip('=')}.y")


async def test_new_refresh_token_survives_a_bad_access_token(
    session, aioclient_mock
) -> None:
    aioclient_mock.post(
        TOKEN_URL, json={**token_response(), "access_token": "not-a-jwt"}
    )
    stored: list[str] = []
    with pytest.raises(MvmParseError):
        await MvmAuth(session, "refresh-0", stored.append).async_access_token()
    assert stored == ["refresh-1"]


@pytest.mark.parametrize("broken", [{"access_token": None}, {"expires_in": "soon"}])
async def test_new_refresh_token_survives_a_bad_answer(
    session, aioclient_mock, broken
) -> None:
    aioclient_mock.post(TOKEN_URL, json={**token_response(), **broken})
    stored: list[str] = []
    auth = MvmAuth(session, "refresh-0", stored.append)
    with pytest.raises(MvmParseError):
        await auth.async_access_token()
    assert stored == ["refresh-1"]
    # The next refresh uses the replacement, not the invalidated token.
    with pytest.raises(MvmParseError):
        await auth.async_access_token()
    assert aioclient_mock.mock_calls[-1][2]["refresh_token"] == "refresh-1"  # noqa: S105 - test value


@pytest.mark.parametrize("body", [[], None, "token"])
async def test_token_answer_that_is_not_an_object(
    session, aioclient_mock, body
) -> None:
    aioclient_mock.post(TOKEN_URL, json=body)
    stored: list[str] = []
    with pytest.raises(MvmParseError):
        await MvmAuth(session, "refresh-0", stored.append).async_access_token()
    assert stored == []


async def test_rate_limited_finish_is_not_an_unknown_outcome(
    session, aioclient_mock
) -> None:
    mvm = client(session)
    aioclient_mock.post(TOKEN_URL, json=token_response())
    aioclient_mock.put(FINISH_URL, status=429)
    meter = parse_meters(meters_payload())[0]
    with pytest.raises(MvmRateLimitError):
        await mvm.async_finish_dictation(
            meter.place, [ReadingInput(meter.registers[0], 1)], "S1"
        )


async def test_failed_refresh_before_finishing_sends_nothing(
    session, aioclient_mock
) -> None:
    mvm = client(session)
    aioclient_mock.post(TOKEN_URL, status=500)
    meter = parse_meters(meters_payload())[0]
    with pytest.raises(MvmConnectionError):
        await mvm.async_finish_dictation(
            meter.place, [ReadingInput(meter.registers[0], 1)], "S1"
        )
    assert [call[0] for call in aioclient_mock.mock_calls] == ["POST"]


@pytest.mark.parametrize("url", [TOKEN_URL, INVOICES_URL])
async def test_unreadable_answers_are_not_kept_in_the_error(
    session, aioclient_mock, url
) -> None:
    mvm = client(session)
    if url == TOKEN_URL:
        aioclient_mock.post(TOKEN_URL, text="<secret>")
    else:
        aioclient_mock.post(TOKEN_URL, json=token_response())
        aioclient_mock.get(INVOICES_URL, text="<secret>")
    with pytest.raises(MvmParseError) as error:
        await mvm.async_get_invoices()
    assert error.value.__cause__ is None
    assert error.value.__context__ is None


async def test_finishing_asks_for_the_token_once(
    session, aioclient_mock, monkeypatch
) -> None:
    mvm = client(session)
    meter = parse_meters(meters_payload())[0]
    aioclient_mock.put(FINISH_URL, json={})
    asked: list[str] = []

    async def token(*, rejected: str | None = None) -> str:
        if asked:
            raise MvmConnectionError
        asked.append("token")
        return "token"

    monkeypatch.setattr(mvm._auth, "async_access_token", token)
    await mvm.async_finish_dictation(
        meter.place, [ReadingInput(meter.registers[0], 1)], "S1"
    )
    assert aioclient_mock.mock_calls[-1][0] == "PUT"


@pytest.mark.parametrize("lifetime", ["<secret>", None])
async def test_bad_token_field_is_not_kept_in_the_error(
    session, aioclient_mock, lifetime
) -> None:
    aioclient_mock.post(TOKEN_URL, json={**token_response(), "expires_in": lifetime})
    with pytest.raises(MvmParseError) as error:
        await MvmAuth(session, "refresh-0").async_access_token()
    assert error.value.__cause__ is None
    assert error.value.__context__ is None


async def test_cancelled_reading_is_an_error(session, aioclient_mock) -> None:
    aioclient_mock.post(TOKEN_URL, json=token_response())
    aioclient_mock.put(FINISH_URL, json={"meroallasSztornozva": True})
    meter = parse_meters(meters_payload())[0]
    with pytest.raises(MvmRejectedError):
        await client(session).async_finish_dictation(
            meter.place, [ReadingInput(meter.registers[0], 1)], "S1"
        )


async def test_unknown_partner_is_refused(session, aioclient_mock) -> None:
    meter = parse_meters(meters_payload())[0]
    place = replace(meter.place, partner_id=None)
    with pytest.raises(MvmRejectedError):
        await client(session).async_start_dictation(place, [])
    assert aioclient_mock.mock_calls == []

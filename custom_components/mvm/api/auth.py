"""
Login to MVM's Keycloak realm, with the authorization code flow and PKCE.

MVM protects the login form with reCAPTCHA, so the user logs in with their own
browser. The browser cannot open the app's address that Keycloak redirects to;
the user hands that address over, and the code in it is exchanged for tokens.
The password never reaches this client.
"""

import asyncio
import base64
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlencode, urlsplit

import aiohttp

from .const import (
    AUTHORIZATION_URL,
    CLIENT_ID,
    REDIRECT_URI,
    SCOPE,
    TIMEOUT_SECONDS,
    TOKEN_URL,
)
from .errors import (
    MvmAuthError,
    MvmConnectionError,
    MvmParseError,
    MvmRateLimitError,
    MvmRedirectError,
)

if TYPE_CHECKING:
    from collections.abc import Callable

# Refresh this many seconds before the access token expires.
_EXPIRY_MARGIN = 30
_TIMEOUT = aiohttp.ClientTimeout(total=TIMEOUT_SECONDS)
# Also finds the address inside a line copied from the browser's console.
_REDIRECT_RE = re.compile(re.escape(REDIRECT_URI) + r"""\?[^\s'"<>]+""")


@dataclass(frozen=True, slots=True)
class Tokens:
    """Tokens of a session; their values never appear in ``repr``."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    subject: str = field(repr=False)
    username: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class AuthorizationRequest:
    """One login attempt: the page to open and what proves it is ours."""

    url: str
    state: str = field(repr=False)
    verifier: str = field(repr=False)

    @classmethod
    def create(cls) -> AuthorizationRequest:
        """Start a login with fresh secrets."""
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode()).digest()
        ).rstrip(b"=")
        state = secrets.token_urlsafe(16)
        query = urlencode(
            {
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
                "response_type": "code",
                "scope": SCOPE,
                "state": state,
                "code_challenge": challenge.decode(),
                "code_challenge_method": "S256",
            }
        )
        return cls(f"{AUTHORIZATION_URL}?{query}", state, verifier)

    def code_from(self, pasted: str) -> str:
        """Return the code of the address that the login redirected to."""
        if (match := _REDIRECT_RE.search(pasted)) is None:
            msg = "The text holds no address of the app"
            raise MvmRedirectError(msg)
        query = parse_qs(urlsplit(match.group()).query)
        if query.get("state") != [self.state] or not query.get("code"):
            msg = "The address belongs to another login"
            raise MvmRedirectError(msg)
        return query["code"][0]


def _token_claims(token: str) -> tuple[str, str | None]:
    """
    Return the account's ID and e-mail address from an access token.

    The token is not verified, as it comes straight from Keycloak over TLS.
    """
    try:
        payload = token.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
        subject = claims["sub"]
        username = claims.get("email") or claims.get("preferred_username")
    except AttributeError, IndexError, KeyError, TypeError, ValueError:
        subject = username = None
        unreadable = True
    else:
        unreadable = False
    # Outside the handler, so that no error carries the claims.
    if unreadable:
        msg = "The access token cannot be read"
        raise MvmParseError(msg)
    if not isinstance(subject, str) or not subject.strip():
        msg = "The access token has no subject"
        raise MvmParseError(msg)
    return subject, str(username) if username else None


def _retry_after(response: aiohttp.ClientResponse) -> int | None:
    value = response.headers.get("Retry-After", "")
    return int(value) if value.isdecimal() else None


def check_status(response: aiohttp.ClientResponse) -> None:
    """Raise the errors that every endpoint can answer with."""
    if response.status == HTTPStatus.TOO_MANY_REQUESTS:
        raise MvmRateLimitError(_retry_after(response))
    if response.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        msg = f"MVM answered HTTP {response.status}"
        raise MvmConnectionError(msg)


def _parse_tokens(body: Any) -> Tokens:
    try:
        access_token = body["access_token"]
        refresh_token = body["refresh_token"]
        lifetime = int(body["expires_in"])
    except KeyError, TypeError, ValueError, OverflowError:
        access_token = refresh_token = lifetime = None
    # Outside the handler: the error would quote what MVM sent.
    if lifetime is None:
        msg = "MVM's token response lacks a token"
        raise MvmParseError(msg)
    if not all(
        isinstance(token, str) and token for token in (access_token, refresh_token)
    ):
        msg = "MVM's token response holds an invalid token"
        raise MvmParseError(msg)
    subject, username = _token_claims(access_token)
    return Tokens(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=time.monotonic() + lifetime - _EXPIRY_MARGIN,
        subject=subject,
        username=username,
    )


class MvmAuth:
    """Keep a session of one account alive."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        refresh_token: str | None = None,
        on_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        """
        Use the caller's session.

        ``on_refresh_token`` is called when MVM replaces the refresh token, so
        that the caller can store the new one.
        """
        self._session = session
        self._refresh_token = refresh_token
        self._on_refresh_token = on_refresh_token
        self._tokens: Tokens | None = None
        self._unsaved = False
        self._lock = asyncio.Lock()

    async def async_exchange(
        self, request: AuthorizationRequest, pasted: str
    ) -> Tokens:
        """Finish a login with the address that the browser was sent to."""
        code = request.code_from(pasted)
        async with self._lock:
            return await self._async_request_tokens(
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": REDIRECT_URI,
                    "code_verifier": request.verifier,
                }
            )

    async def async_access_token(self, *, rejected: str | None = None) -> str:
        """
        Return a valid access token, refreshing it if needed.

        ``rejected`` is a token that the API refused; it is replaced unless
        another request has done that already.
        """
        async with self._lock:
            # Saving a replaced refresh token may have failed earlier.
            self._save()
            tokens = self._tokens
            if (
                tokens is not None
                and tokens.access_token != rejected
                and time.monotonic() < tokens.expires_at
            ):
                return tokens.access_token
            if self._refresh_token is None:
                msg = "Not logged in"
                raise MvmAuthError(msg)
            tokens = await self._async_request_tokens(
                {"grant_type": "refresh_token", "refresh_token": self._refresh_token}
            )
            return tokens.access_token

    async def _async_request_tokens(self, data: dict[str, str]) -> Tokens:
        try:
            async with self._session.post(
                TOKEN_URL,
                data={"client_id": CLIENT_ID, **data},
                allow_redirects=False,
                raise_for_status=False,
                timeout=_TIMEOUT,
            ) as response:
                check_status(response)
                if response.status in (HTTPStatus.BAD_REQUEST, HTTPStatus.UNAUTHORIZED):
                    msg = "The session has expired"
                    raise MvmAuthError(msg)
                if response.status != HTTPStatus.OK:
                    msg = f"MVM answered HTTP {response.status}"
                    raise MvmConnectionError(msg)
                body: Any = await response.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            msg = "MVM cannot be reached"
            raise MvmConnectionError(msg) from err
        except ValueError:
            pass
        else:
            return self._store(body)
        # Raised outside the handler: the JSON error would stay attached as the
        # context, with the response and its tokens.
        msg = "MVM's token response is not JSON"
        raise MvmParseError(msg)

    def _store(self, body: Any) -> Tokens:
        # MVM may have invalidated the old refresh token: keep the new one even if
        # the rest of the answer turns out to be unusable.
        replacement = body.get("refresh_token") if isinstance(body, dict) else None
        if (
            isinstance(replacement, str)
            and replacement
            and replacement != self._refresh_token
        ):
            self._refresh_token = replacement
            self._unsaved = True
        # An unusable answer must not leave an older access token in use.
        self._tokens = None
        try:
            self._tokens = _parse_tokens(body)
        finally:
            # After the tokens are kept, so that a failed save costs no refresh.
            self._save()
        return self._tokens

    def _save(self) -> None:
        """Hand a new refresh token to the caller, until that succeeds."""
        if not self._unsaved:
            return
        if self._on_refresh_token is not None and self._refresh_token is not None:
            self._on_refresh_token(self._refresh_token)
        self._unsaved = False

"""The transport of the billing request, against a local server."""

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.mvm.api import (
    MvmAuth,
    MvmClient,
    MvmUnknownOutcomeError,
    ReadingInput,
)
from custom_components.mvm.api import client as client_module
from custom_components.mvm.api.parsers import parse_meters
from tests.conftest import meters_payload


async def test_finishing_is_not_resent_on_a_broken_connection(
    monkeypatch, socket_enabled
) -> None:
    """Aiohttp would resend a PUT on a kept-alive connection that the server drops."""
    received: list[str] = []

    async def handle(request: web.Request) -> web.Response:
        # Before reading: an empty resend would hang while the body is awaited.
        received.append(request.method)
        await request.read()
        if request.method == "PUT":
            request.transport.close()
        return web.json_response({"meroorak": []})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", handle)
    async with TestServer(app) as server, aiohttp.ClientSession() as http:
        monkeypatch.setattr(client_module, "API_URL", str(server.make_url("/")))
        auth = MvmAuth(http, "refresh-0")

        async def token(*, rejected: str | None = None) -> str:
            return "token"

        monkeypatch.setattr(auth, "async_access_token", token)
        mvm = MvmClient(http, auth)
        meter = parse_meters(meters_payload())[0]
        await mvm.async_get_meters()  # leaves a connection to be reused
        with pytest.raises(MvmUnknownOutcomeError):
            await mvm.async_finish_dictation(
                meter.place, [ReadingInput(meter.registers[0], 1)], "S1"
            )
    assert received == ["POST", "PUT"]

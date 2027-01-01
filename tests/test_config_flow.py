"""Logging in and logging in again."""

from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest
from aiomvm import (
    MvmAuthError,
    MvmConnectionError,
    MvmParseError,
    MvmRedirectError,
    Tokens,
)
from aiomvm.const import TOKEN_URL
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.mvm.const import CONF_REFRESH_TOKEN, DOMAIN

from .conftest import SUBJECT, token_response

INPUT = {"redirect_url": "omniapp://login?code=c&state=s"}
LOGIN = "custom_components.mvm.config_flow.MvmAuth.async_exchange"
SETUP = "custom_components.mvm.async_setup_entry"


def tokens(subject: str = SUBJECT) -> Tokens:
    return Tokens("access", "refresh-new", 0, subject, "user@example.com")


async def start(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def submit(hass: HomeAssistant, flow_id: str):
    return await hass.config_entries.flow.async_configure(flow_id, INPUT)


async def test_user(hass) -> None:
    form = await start(hass)
    assert form["type"] is FlowResultType.FORM
    assert "code_challenge" in form["description_placeholders"]["url"]
    with patch(LOGIN, return_value=tokens()), patch(SETUP, return_value=True):
        result = await submit(hass, form["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "user@example.com"
    assert result["data"] == {CONF_REFRESH_TOKEN: "refresh-new"}
    assert result["result"].unique_id == SUBJECT


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (MvmRedirectError, "invalid_url"),
        (MvmAuthError, "code_expired"),
        (MvmConnectionError, "cannot_connect"),
        (MvmParseError, "unknown"),
    ],
)
async def test_errors_can_be_retried(hass, error, key) -> None:
    form = await start(hass)
    with patch(LOGIN, side_effect=error("x")):
        result = await submit(hass, form["flow_id"])
    assert result["errors"] == {"base": key}
    with patch(LOGIN, return_value=tokens()), patch(SETUP, return_value=True):
        result = await submit(hass, form["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_already_configured(hass, config_entry) -> None:
    form = await start(hass)
    with patch(LOGIN, return_value=tokens()):
        result = await submit(hass, form["flow_id"])
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("subject", "reason", "stored"),
    [
        (SUBJECT, "reauth_successful", "refresh-new"),
        ("other", "wrong_account", "refresh-0"),
    ],
)
async def test_reauth(hass, config_entry, subject, reason, stored) -> None:
    form = await config_entry.start_reauth_flow(hass)
    with patch(LOGIN, return_value=tokens(subject)), patch(SETUP, return_value=True):
        result = await submit(hass, form["flow_id"])
    assert result["reason"] == reason
    assert config_entry.data[CONF_REFRESH_TOKEN] == stored


@pytest.mark.parametrize(
    ("subject", "reason", "stored"),
    [
        (SUBJECT, "reconfigure_successful", "refresh-new"),
        ("someone-else", "wrong_account", "refresh-0"),
    ],
)
async def test_reconfigure(hass, config_entry, subject, reason, stored) -> None:
    form = await config_entry.start_reconfigure_flow(hass)
    assert form["step_id"] == "reconfigure"
    with patch(LOGIN, return_value=tokens(subject)), patch(SETUP, return_value=True):
        result = await submit(hass, form["flow_id"])
    assert result["reason"] == reason
    assert config_entry.data[CONF_REFRESH_TOKEN] == stored


@pytest.mark.parametrize(
    "pasted",
    [
        # The value, or the whole line, of the Location header on the Network tab.
        "omniapp://login?state={state}&session_state=x&code=c",
        "Location: omniapp://login?state={state}&code=c",
        "location:\n\tomniapp://login?code=c&state={state}\n",
    ],
)
async def test_the_location_header_is_accepted(hass, aioclient_mock, pasted) -> None:
    form = await start(hass)
    url = form["description_placeholders"]["url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    aioclient_mock.post(TOKEN_URL, json=token_response())
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"redirect_url": pasted.format(state=state)}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_the_console_error_without_an_address_is_refused(hass) -> None:
    form = await start(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"],
        {
            "redirect_url": "Failed to launch 'omniapp:' because the scheme "
            "does not have a registered handler."
        },
    )
    assert result["errors"] == {"base": "invalid_url"}

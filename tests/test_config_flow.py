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
from homeassistant.helpers import entity_registry as er

from custom_components.mvm.const import CONF_REFRESH_TOKEN, DOMAIN
from custom_components.mvm.diagnostics import async_get_config_entry_diagnostics

from .conftest import (
    BILLING_URL,
    INVOICES_URL,
    METERS_URL,
    PDF_URL,
    PROFILES_URL,
    SUBJECT,
    invoices_payload,
    meters_payload,
    token_response,
)
from .test_init import setup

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


def two_tariffs(mock) -> None:
    mock.clear_requests()
    mock.post(TOKEN_URL, json=token_response())
    mock.post(PROFILES_URL, json={"aktivProfil": 7})
    mock.post(METERS_URL, json=meters_payload())
    mock.get(INVOICES_URL, json=invoices_payload())
    mock.get(BILLING_URL, json={"partnerAdatok": {"tarifaList": ['ESZ "A1"']}})
    mock.post(PDF_URL, status=404)


def friendly_name(hass) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{SUBJECT}_FH1_E100-1_reading"
    )
    return hass.states.get(entity_id).attributes["friendly_name"]


async def choose(hass, entry, tariff: str) -> None:
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["step_id"] == "init"
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"meter": "E100"}
    )
    assert flow["step_id"] == "tariff"
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"tariff": tariff}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_tariff_chosen_by_hand(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    two_tariffs(aioclient_mock)
    await setup(hass, config_entry)
    assert friendly_name(hass) == "Otthon Consumption"

    await choose(hass, config_entry, 'ESZ "A1"')
    assert config_entry.options == {"tariffs": {"E100": 'ESZ "A1"'}}
    assert friendly_name(hass) == "Otthon A1 consumption"
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert "E100" not in str(diagnostics)

    await choose(hass, config_entry, "none")
    assert config_entry.options == {"tariffs": {"E100": ""}}
    assert friendly_name(hass) == "Otthon Consumption"

    await choose(hass, config_entry, "automatic")
    assert config_entry.options == {"tariffs": {}}


async def test_earlier_choice_stays_offered(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    two_tariffs(aioclient_mock)
    hass.config_entries.async_update_entry(
        config_entry, options={"tariffs": {"E100": "Old"}}
    )
    await setup(hass, config_entry)
    await choose(hass, config_entry, "Old")
    assert config_entry.options == {"tariffs": {"E100": "Old"}}


async def test_options_need_tariffs_and_a_loaded_entry(
    hass, mvm, config_entry, frozen
) -> None:
    flow = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert (flow["type"], flow["reason"]) == (FlowResultType.ABORT, "not_loaded")
    await setup(hass, config_entry)
    flow = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert (flow["type"], flow["reason"]) == (FlowResultType.ABORT, "no_tariffs")


async def test_no_saving_while_a_dictation_may_be_in_doubt(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    two_tariffs(aioclient_mock)
    await setup(hass, config_entry)
    flow = await hass.config_entries.options.async_init(config_entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"meter": "E100"}
    )
    config_entry.runtime_data.remember_sent(("FH1", [("E100-1", 1)]))
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"tariff": "none"}
    )
    assert (flow["type"], flow["reason"]) == (FlowResultType.ABORT, "busy")
    assert config_entry.options == {}


async def test_earlier_choice_can_be_cleared_without_invoices(
    hass, mvm, config_entry, frozen
) -> None:
    hass.config_entries.async_update_entry(
        config_entry, options={"tariffs": {"E100": "Old"}}
    )
    await setup(hass, config_entry)
    await choose(hass, config_entry, "automatic")
    assert config_entry.options == {"tariffs": {}}


async def test_tariff_step_needs_a_loaded_entry(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    two_tariffs(aioclient_mock)
    await setup(hass, config_entry)
    flow = await hass.config_entries.options.async_init(config_entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"meter": "E100"}
    )
    await hass.config_entries.async_unload(config_entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"tariff": "none"}
    )
    assert (flow["type"], flow["reason"]) == (FlowResultType.ABORT, "not_loaded")

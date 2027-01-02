"""Setup, entities, diagnostics and the calendar."""

import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
from aiomvm import BillingData
from aiomvm.const import TOKEN_URL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.mvm.const import (
    CONF_REFRESH_TOKEN,
    DOMAIN,
    UPDATE_INTERVAL,
    dictation_offered,
)
from custom_components.mvm.diagnostics import async_get_config_entry_diagnostics

from .conftest import (
    BILLING_URL,
    INVOICES_URL,
    METERS_URL,
    PDF_URL,
    PROFILES_URL,
    SUBJECT,
    install_version,
    invoices_payload,
    meters_payload,
    token_response,
)


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config.async_set_time_zone("Europe/Budapest")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def state(hass: HomeAssistant, platform: str, unique: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{SUBJECT}_{unique}"
    )
    assert entity_id, unique
    return hass.states.get(entity_id).state


async def tick(hass: HomeAssistant, freezer, delta: timedelta) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_entities(hass, mvm, config_entry, frozen) -> None:
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.data[CONF_REFRESH_TOKEN] == "refresh-1"
    expected = {
        ("sensor", "amount_due"): "12345",
        ("sensor", "next_due_date"): "2027-01-20",
        ("sensor", "open_invoices"): "1",
        ("sensor", "FH1_amount_due"): "12345",
        ("sensor", "FH1_account_balance"): "-1200",
        ("sensor", "FH1_latest_invoice"): "12345",
        ("sensor", "FH1_dictation_start"): "2027-01-08",
        ("sensor", "FH1_dictation_end"): "2027-01-15",
        ("sensor", "FH1_E100-1_reading"): "12000",
        ("sensor", "FH1_E100-2_reading"): "3000",
        ("sensor", "FH2_G200-1_reading"): "4500",
        ("sensor", "FH2_dictation_start"): "unknown",
        ("binary_sensor", "overdue"): "off",
        ("binary_sensor", "FH1_dictation_open"): "on",
        ("binary_sensor", "FH2_dictation_open"): "off",
        ("calendar", "calendar"): "on",
    }
    for (platform, unique), value in expected.items():
        assert state(hass, platform, unique) == value, unique
    devices = dr.async_entries_for_config_entry(
        dr.async_get(hass), config_entry.entry_id
    )
    assert {d.name for d in devices} >= {"Otthon", "Gáz"}
    # Rarely needed: there, but not enabled.
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{SUBJECT}_FH1_annual_reading_end"
    )
    assert registry.async_get(entity_id).disabled


async def test_dates_change_at_midnight(hass, mvm, config_entry, frozen) -> None:
    await setup(hass, config_entry)
    frozen.move_to("2027-01-21T00:00:02+01:00")
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert state(hass, "binary_sensor", "overdue") == "on"
    assert state(hass, "binary_sensor", "FH1_dictation_open") == "off"


async def test_calendar_events(hass, mvm, config_entry, frozen) -> None:
    await setup(hass, config_entry)
    entity_id = er.async_get(hass).async_get_entity_id(
        "calendar", DOMAIN, f"{SUBJECT}_calendar"
    )
    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": entity_id,
            "start_date_time": "2027-01-01 00:00:00",
            "end_date_time": "2027-02-01 00:00:00",
        },
        blocking=True,
        return_response=True,
    )
    assert [e["summary"] for e in result[entity_id]["events"]] == [
        "Mérőállás diktálása: Otthon",
        "Számla fizetési határideje: Otthon",
    ]


def answers(
    mock: AiohttpClientMocker,
    *,
    meters: dict,
    invoices: dict,
    token: dict | None = None,
    billing: dict | None = None,
    pdf: dict | None = None,
) -> None:
    mock.clear_requests()
    mock.post(TOKEN_URL, **(token or {"json": token_response()}))
    mock.post(PROFILES_URL, json={"aktivProfil": 7})
    mock.post(METERS_URL, **meters)
    mock.get(INVOICES_URL, **invoices)
    mock.get(BILLING_URL, **(billing or {"json": {}}))
    mock.post(PDF_URL, **(pdf or {"status": 404}))


async def test_one_part_fails(
    hass, aioclient_mock, config_entry, frozen, caplog
) -> None:
    answers(aioclient_mock, meters={"json": meters_payload()}, invoices={"json": {}})
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert state(hass, "sensor", "FH1_E100-1_reading") == "12000"
    assert "invoices of MVM cannot be read" in caplog.text
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diagnostics["invoices"] is None
    assert "invoices" in diagnostics["errors"]

    # The invoices come back: their entities appear.
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices_payload()},
    )
    await tick(hass, frozen, UPDATE_INTERVAL + timedelta(minutes=1))
    assert state(hass, "sensor", "amount_due") == "12345"
    assert "can be read again" in caplog.text


async def test_diagnostics_are_anonymous(hass, mvm, config_entry, frozen) -> None:
    await setup(hass, config_entry)
    text = str(await async_get_config_entry_diagnostics(hass, config_entry))
    for secret in ("FH1", "E100", "12345", "Otthon", "Példa", "SZ2", "refresh"):
        assert secret not in text


@pytest.mark.parametrize(
    ("meters", "invoices", "token", "expected"),
    [
        ({"json": {}}, {"json": {}}, None, ConfigEntryState.SETUP_RETRY),
        ({"status": 500}, {"json": {}}, None, ConfigEntryState.SETUP_RETRY),
        ({"status": 429}, {"json": {}}, None, ConfigEntryState.SETUP_RETRY),
        ({"status": 400}, {"status": 400}, None, ConfigEntryState.SETUP_RETRY),
        ({"json": {}}, {"json": {}}, {"status": 400}, ConfigEntryState.SETUP_ERROR),
    ],
)
async def test_setup_failures(
    hass, aioclient_mock, config_entry, meters, invoices, token, expected
) -> None:
    answers(aioclient_mock, meters=meters, invoices=invoices, token=token)
    await setup(hass, config_entry)
    assert config_entry.state is expected
    reauth = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert bool(reauth) is (expected is ConfigEntryState.SETUP_ERROR)


async def test_unload(hass, mvm, config_entry) -> None:
    await setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_profile_is_optional(hass, mvm, config_entry, frozen) -> None:
    mvm.clear_requests()
    answers(
        mvm,
        meters={"json": meters_payload()},
        invoices={"json": invoices_payload()},
    )
    mvm.mock_calls.clear()
    mvm._mocks.pop(1)
    mvm.post(PROFILES_URL, status=400)
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert state(hass, "sensor", "amount_due") == "12345"


async def test_unknown_payment_state(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    invoices = invoices_payload()
    del invoices["aktualisOsszegOsszesen"]
    info = invoices["aktualisSzamlaList"][0]["szamlaInfo"]
    info["status"], info["kiegyenlitett"], info["hatarido"] = None, None, "2027.01.02."
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices},
    )
    await setup(hass, config_entry)
    assert state(hass, "sensor", "amount_due") == "unknown"
    assert state(hass, "binary_sensor", "overdue") == "unknown"
    assert state(hass, "sensor", "open_invoices") == "unknown"
    assert state(hass, "sensor", "next_due_date") == "unknown"


async def test_unknown_due_date(hass, aioclient_mock, config_entry, frozen) -> None:
    invoices = invoices_payload()
    invoices["aktualisSzamlaList"][0]["szamlaInfo"]["hatarido"] = None
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices},
    )
    await setup(hass, config_entry)
    assert state(hass, "sensor", "next_due_date") == "unknown"
    assert state(hass, "binary_sensor", "overdue") == "unknown"


async def test_meters_survive_a_failing_invoice_endpoint(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    answers(aioclient_mock, meters={"json": meters_payload()}, invoices={"status": 500})
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert state(hass, "sensor", "FH1_E100-1_reading") == "12000"


async def test_vanished_place_is_unavailable(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices_payload()},
    )
    await setup(hass, config_entry)
    place_id = next(iter(config_entry.runtime_data.data.places))
    assert state(hass, "sensor", f"{place_id}_amount_due") != "unavailable"
    empty = invoices_payload()
    empty["aktualisSzamlaList"] = []
    empty["legutobbiSzamlaList"] = []
    answers(aioclient_mock, meters={"json": {"meroorak": []}}, invoices={"json": empty})
    await tick(hass, frozen, UPDATE_INTERVAL + timedelta(minutes=1))
    assert state(hass, "sensor", f"{place_id}_amount_due") == "unavailable"


@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        ((None,), "111"),
        ((None, "2026.01.20."), "unknown"),
        # Different amounts due on one day: neither is the latest for sure.
        (("2026.01.20.", "2026.01.20."), "unknown"),
        (("2026.01.20.", "2026.02.20."), "222"),
    ],
)
async def test_latest_invoice_needs_the_due_dates(
    hass, aioclient_mock, config_entry, frozen, dates, expected
) -> None:
    payload = invoices_payload()
    invoice = payload["aktualisSzamlaList"][0]
    payload["aktualisSzamlaList"] = [
        {
            **invoice,
            "szamlaInfo": {
                **invoice["szamlaInfo"],
                "szamlaSorszam": f"SZ{number}",
                "szamlaOsszeg": f"{111 * number} Ft",
                "hatarido": due,
            },
        }
        for number, due in enumerate(dates, 1)
    ]
    payload["legutobbiSzamlaList"] = []
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": payload},
    )
    await setup(hass, config_entry)
    assert state(hass, "sensor", "FH1_latest_invoice") == expected


async def test_tariff_from_the_invoice_pdf(
    hass, aioclient_mock, config_entry, frozen, monkeypatch
) -> None:
    monkeypatch.setattr(
        "custom_components.mvm.tariffs.parse_invoice_pdf",
        lambda *_: BillingData(("E100",), ()),
    )
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices_payload()},
        billing={"json": {"partnerAdatok": {"tarifaList": ['ESZ "A1"']}}},
        pdf={"content": b"%PDF-1.4"},
    )
    await setup(hass, config_entry)
    assert config_entry.runtime_data.data.tariffs == {"E100": 'ESZ "A1"'}
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diagnostics["tariffs"]["pdfs"] == [{"matching_meters": 1, "tariffs": []}]


async def test_guesses_of_beta_8_are_deleted(
    hass, mvm, config_entry, frozen, hass_storage
) -> None:
    old = f"{DOMAIN}.{config_entry.entry_id}.tariffs"
    hass_storage[old] = {"version": 1, "key": old, "data": {"E100": "A1"}}
    await setup(hass, config_entry)
    assert old not in hass_storage


@pytest.mark.parametrize(
    ("version", "offered"),
    [
        ("2027.1.1-beta.1", True),
        ("2027.12.0-beta.12", True),
        ("2027.1.1", False),
        ("2027.10.0", False),
        (None, False),
    ],
)
async def test_only_betas_offer_dictation(
    hass, mvm, config_entry, frozen, monkeypatch, version, offered
) -> None:
    await install_version(hass, monkeypatch, version)

    await setup(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert hass.services.has_service(DOMAIN, "report_reading") is offered


@pytest.mark.parametrize(
    "version",
    ["", "beta", "2027.1.1-beta", "2027.1.1-beta.", "2027.1.1-beta.1.2", "2027.1.1b1"],
)
def test_other_versions_are_not_betas(version: str) -> None:
    assert not dictation_offered(version)


def test_the_release_workflow_names_betas_so_that_they_offer_dictation() -> None:
    path = Path(__file__).resolve().parents[1] / "scripts" / "next_version.py"
    spec = importlib.util.spec_from_file_location("next_version", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    tags = ["2027.1.0"]

    assert dictation_offered(module.next_version(tags, 2027, 1, "beta"))
    assert not dictation_offered(module.next_version(tags, 2027, 1, "stable"))

"""Fixtures: a fake MVM that answers in the form of the app's API."""

import base64
import json
import re
from typing import Any

import pytest
from aiomvm.const import API_URL, TOKEN_URL
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.mvm.const import CONF_REFRESH_TOKEN, DOMAIN

FROZEN_TIME = "2027-01-10T12:00:00+01:00"
SUBJECT = "11111111-2222-3333-4444-555555555555"
METERS_URL = f"{API_URL}meroora/v3/meroorak"
PROFILES_URL = f"{API_URL}api/v1/felhasznaloi-profil/list"
INVOICES_URL = f"{API_URL}api/v1/szamla/list"
DICTATION_URL = f"{API_URL}meroora/v3/diktalas"
BILLING_URL = re.compile(f"{API_URL}api/v1/aram-szamlamagyarazo/.*")
PDF_URL = f"{API_URL}api/v1/szamla/pdf-export"


def jwt(subject: str = SUBJECT) -> str:
    """Return an unsigned token with the account's ID."""
    payload = base64.urlsafe_b64encode(json.dumps({"sub": subject}).encode())
    return f"e30.{payload.decode().rstrip('=')}.sig"


def token_response(
    refresh: str = "refresh-1", subject: str = SUBJECT
) -> dict[str, Any]:
    """Return an answer of the token endpoint."""
    return {"access_token": jwt(subject), "refresh_token": refresh, "expires_in": 300}


def meters_payload() -> dict[str, Any]:
    """Return one electricity place with two registers and one gas place."""

    def register(serial: str, ident: str, kind: str, name: str, value: int) -> dict:
        return {
            "meroora": {
                "gyariSzam": serial,
                "diktalhato": True,
                "allapot": "AKTIV",
                "szamlaloTipusMegnevezes": name,
                "szamlaloTipus": kind,
                "szamlaloAzonosito": ident,
            },
            "utolsoMeroallas": {
                "meroallasErtek": value,
                "leolvasasDatum": "2026-12-05",
                "leolvasasOka": "Diktálás",
            },
        }

    def place(ident: str, name: str, utility: str) -> dict:
        return {
            "uzletiPartnerAzonosito": {"id": "UP1"},
            "felhasznalasiHelyAzonosito": {"id": ident},
            "nev": name,
            "cim": "4400 Példa utca 1.",
            "kozmuSzolgaltatas": utility,
        }

    return {
        "meroorak": [
            {
                "felhasznalasiHely": place("FH1", "Otthon", "ARAM"),
                "funkciok": {
                    "diktalasButtonConfig": {"visible": True, "enabled": True}
                },
                "diktalasiIdoszak": {
                    "formazott": "jan. 8-15.",
                    "kezdet": "2027-01-08",
                    "vege": "2027-01-15",
                },
                "evesLeolvasasiIdoszak": {
                    "kezdet": "2027-03-01",
                    "vege": "2027-03-31",
                },
                "meroorak": [
                    register("E100", "1", "MINDENNAPSZAKI", "Nappali", 12000),
                    register("E100", "2", "VEZERELT", "Vezérelt", 3000),
                ],
            },
            {
                "felhasznalasiHely": place("FH2", "Gáz", "GAZ"),
                "funkciok": {
                    "diktalasButtonConfig": {"visible": True, "enabled": False}
                },
                "meroorak": [register("G200", "1", "FOGYASZTOTT", "Gáz", 4500)],
            },
        ]
    }


def invoices_payload() -> dict[str, Any]:
    """Return one open and one settled invoice."""
    place = {
        "felhasznalasiHelyId": "FH1",
        "upId": "UP1",
        "nev": "Otthon",
        "teljesCim": "4400 Példa utca 1.",
        "szolgaltatasTipus": "ARAM",
    }

    def invoice(number: str, due: str, status: str, remaining: str) -> dict:
        return {
            "szamlaSorszam": number,
            "szamlaOsszeg": "12 345 Ft",
            "fizetendoOsszeg": remaining,
            "hatarido": due,
            "status": status,
            "kiegyenlitett": status == "KIEGYENLITETT",
            "elszamolasiIdoszak": "2026.12.",
        }

    return {
        "aktualisOsszegOsszesen": "12 345 Ft",
        "aktualisSzamlaList": [
            {
                "felhasznalasiHely": place,
                "szamlaInfo": invoice("SZ2", "2027.01.20.", "NYITOTT", "12 345 Ft"),
            }
        ],
        "legutobbiSzamlaList": [
            {
                "felhasznalasiHely": place,
                "folyoszamlaEgyenleg": "-1 200 Ft",
                "szamlaList": [
                    {
                        "szamlaInfo": invoice(
                            "SZ1", "2026.12.20.", "KIEGYENLITETT", "0 Ft"
                        )
                    }
                ],
            }
        ],
    }


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration."""


@pytest.fixture
def mvm(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """Answer like MVM for a logged in account."""
    aioclient_mock.post(TOKEN_URL, json=token_response())
    aioclient_mock.post(PROFILES_URL, json={"aktivProfil": 7, "profilok": []})
    aioclient_mock.post(METERS_URL, json=meters_payload())
    aioclient_mock.get(INVOICES_URL, json=invoices_payload())
    aioclient_mock.get(BILLING_URL, json={})
    aioclient_mock.post(PDF_URL, status=404)
    return aioclient_mock


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return a configured account."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SUBJECT,
        title="user@example.com",
        data={CONF_REFRESH_TOKEN: "refresh-0"},
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def frozen(freezer: Any) -> Any:
    """Freeze the time of the payloads."""
    freezer.move_to(FROZEN_TIME)
    return freezer


async def install_version(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, version: str | None
) -> None:
    """
    Pretend that this version is installed.

    The release workflow runs the tests with the version to be released, so a
    test must not depend on the one in the manifest file.
    """
    integration = await async_get_integration(hass, DOMAIN)
    if version is None:
        monkeypatch.delitem(integration.manifest, "version")
    else:
        monkeypatch.setitem(integration.manifest, "version", version)
    integration.__dict__.pop("version", None)


@pytest.fixture
async def dictation_enabled(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    enable_custom_integrations: None,
) -> None:
    """Install a beta, which is what offers the dictation action."""
    await install_version(hass, monkeypatch, "2027.1.1-beta.1")

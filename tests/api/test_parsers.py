"""Parsers of the API responses."""

from datetime import date

import pytest

from custom_components.mvm.api import (
    DictationStatus,
    MvmParseError,
    ReadingQuality,
    Utility,
)
from custom_components.mvm.api.parsers import (
    parse_active_profile,
    parse_dictation,
    parse_invoices,
    parse_meters,
)
from tests.conftest import invoices_payload, meters_payload


def test_meters() -> None:
    electricity, gas = parse_meters(meters_payload())
    assert electricity.place.id == "FH1"
    assert electricity.place.partner_id == "UP1"
    assert electricity.place.utility is Utility.ELECTRICITY
    assert electricity.dictation_enabled
    assert electricity.dictation_period.end == date(2027, 1, 15)
    assert [r.key for r in electricity.registers] == ["E100-1", "E100-2"]
    assert electricity.registers[0].last_reading.value == 12000
    assert gas.place.utility is Utility.GAS
    assert not gas.dictation_enabled
    assert gas.dictation_period is None


def test_meter_with_missing_optional_values() -> None:
    payload = meters_payload()
    item = payload["meroorak"][0]
    item["funkciok"] = None
    item["diktalasiIdoszak"] = {"formazott": "?"}
    item["meroorak"][0]["utolsoMeroallas"] = None
    item["meroorak"][1]["utolsoMeroallas"] = {"meroallasErtek": None}
    meter = parse_meters(payload)[0]
    assert not meter.dictation_enabled
    assert meter.dictation_period is None
    assert all(r.last_reading is None for r in meter.registers)


@pytest.mark.parametrize("payload", [None, [], {}, {"meroorak": [{}]}])
def test_meters_of_wrong_shape(payload: object) -> None:
    with pytest.raises(MvmParseError):
        parse_meters(payload)


def test_invoices() -> None:
    result = parse_invoices(invoices_payload())
    assert result.total_due == 12345
    assert [i.number for i in result.invoices] == ["SZ2", "SZ1"]
    assert result.invoices[0].due_date == date(2027, 1, 20)
    assert not result.invoices[0].settled
    assert result.invoices[1].settled
    assert result.balances == {"FH1": -1200}
    assert [p.id for p in result.places] == ["FH1"]


def test_empty_invoices() -> None:
    result = parse_invoices({"aktualisSzamlaList": []})
    assert result.invoices == ()
    assert result.total_due is None


@pytest.mark.parametrize(
    "payload",
    [{}, {"aktualisSzamlaList": [{}]}, {"aktualisSzamlaList": "none"}],
)
def test_invoices_of_wrong_shape(payload: object) -> None:
    with pytest.raises(MvmParseError):
        parse_invoices(payload)


def test_active_profile() -> None:
    assert parse_active_profile({"aktivProfil": 7}) == "7"
    assert parse_active_profile({"aktivProfil": 0}) is None
    assert parse_active_profile({}) is None


def test_dictation() -> None:
    result = parse_dictation(
        {
            "diktalasAllapot": "ELOKESZITETT",
            "elokeszitettAdatok": {
                "diktalasSessionId": "S1",
                "varhatoSzamlaertek": "5 000 Ft",
                "elokeszitettErtekek": [
                    {
                        "gyariSzam": "E100",
                        "rogzitettErtek": "12100",
                        "rogzitettErtekMinosites": "HATARERTEK_FELETTI",
                        "szamlaloTipus": "VEZERELT",
                    }
                ],
            },
        }
    )
    assert result.status is DictationStatus.PREPARED
    assert result.session_id == "S1"
    assert result.values[0].quality is ReadingQuality.ABOVE_LIMIT


def test_dictation_without_prepared_data() -> None:
    result = parse_dictation(
        {"diktalasAllapot": "BEFEJEZETT", "elokeszitettAdatok": None}
    )
    assert result.status is DictationStatus.FINISHED
    assert result.values == ()


def test_dictation_with_unknown_state() -> None:
    with pytest.raises(MvmParseError):
        parse_dictation({"diktalasAllapot": "?"})


@pytest.mark.parametrize(
    ("flag", "status", "settled"),
    [
        (None, None, None),
        (None, "?", None),
        (None, "NYITOTT", False),
        (None, "KIEGYENLITETT", True),
        (True, None, True),
        (False, None, False),
    ],
)
def test_settlement_may_be_unknown(
    flag: bool | None, status: str | None, settled: bool | None
) -> None:
    payload = invoices_payload()
    info = payload["aktualisSzamlaList"][0]["szamlaInfo"]
    info["kiegyenlitett"], info["status"] = flag, status
    assert parse_invoices(payload).invoices[0].settled is settled


def test_current_place_wins_and_partner_may_be_unknown() -> None:
    payload = invoices_payload()
    group = payload["legutobbiSzamlaList"][0]
    group["felhasznalasiHely"] = {**group["felhasznalasiHely"], "upId": None}
    assert parse_invoices(payload).places[0].partner_id == "UP1"
    payload["aktualisSzamlaList"] = []
    assert parse_invoices(payload).places[0].partner_id is None


def test_missing_current_list_is_an_error() -> None:
    payload = invoices_payload()
    del payload["aktualisSzamlaList"]
    with pytest.raises(MvmParseError):
        parse_invoices(payload)


@pytest.mark.parametrize(
    ("flag", "status", "settled"),
    [
        (True, "NYITOTT", None),
        (False, "KIEGYENLITETT", None),
        (True, "?", True),
        (None, "NYITOTT", False),
    ],
)
def test_disagreeing_settlement_is_unknown(flag, status, settled) -> None:
    payload = invoices_payload()
    info = payload["aktualisSzamlaList"][0]["szamlaInfo"]
    info["kiegyenlitett"], info["status"] = flag, status
    assert parse_invoices(payload).invoices[0].settled is settled


def test_unknown_dictation_button_is_not_disabled() -> None:
    payload = meters_payload()
    payload["meroorak"][0]["funkciok"] = {}
    assert parse_meters(payload)[0].dictation_enabled is None


def test_invoice_with_an_empty_place_uses_the_one_of_its_group() -> None:
    payload = invoices_payload()
    entry = payload["legutobbiSzamlaList"][0]["szamlaList"][0]
    entry["felhasznalasiHely"] = None
    assert {i.place_id for i in parse_invoices(payload).invoices} == {"FH1"}

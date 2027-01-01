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

"""Readers of single values."""

from datetime import date

import pytest

from custom_components.mvm.api import MvmParseError
from custom_components.mvm.api.values import (
    read_amount,
    read_bool,
    read_date,
    read_id,
    read_int,
    read_list,
    read_object,
    read_text,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12 345 Ft", 12345),
        ("12\xa0345\u202fFt", 12345),
        ("12.345 Ft", 12345),
        ("-1 200 Ft", -1200),
        ("\u22121 200 Ft", -1200),
        ("0 Ft", 0),
        ("99,50 Ft", 100),
        (1500, 1500),
        ("", None),
        ("nincs", None),
        ("1 Ft, 2 Ft és 3 Ft", None),
        (True, None),
        (None, None),
    ],
)
def test_read_amount(value: object, expected: int | None) -> None:
    assert read_amount(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2027-01-15", date(2027, 1, 15)),
        ("2027.01.15.", date(2027, 1, 15)),
        ("2027. 1. 5.", date(2027, 1, 5)),
        ("2027-02-30", None),
        ("holnap", None),
        (None, None),
    ],
)
def test_read_date(value: object, expected: date | None) -> None:
    assert read_date(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(5, 5), (5.0, 5), ("5", 5), (-1, None), (5.5, None), (True, None), ("x", None)],
)
def test_read_int(value: object, expected: int | None) -> None:
    assert read_int(value) == expected


def test_other_readers() -> None:
    assert read_text("  a ") == "a"
    assert read_text("  ") is None
    assert read_text(1) is None
    assert read_bool(False) is False
    assert read_bool("true") is None
    assert read_id({"id": "x"}, "id") == "x"
    assert read_id("y", "id") == "y"
    assert read_list(None, "list") == []


@pytest.mark.parametrize(
    "call",
    [
        lambda: read_object([], "object"),
        lambda: read_list({}, "list"),
        lambda: read_list([1], "list"),
        lambda: read_id({}, "id"),
    ],
)
def test_wrong_shapes(call) -> None:
    with pytest.raises(MvmParseError):
        call()


@pytest.mark.parametrize(
    "value",
    ["1.2.3 Ft", "1 2 Ft", "12 34", "Ft", "1" * 400, float("inf"), float("nan")],
)
def test_malformed_amounts(value: object) -> None:
    assert read_amount(value) is None


@pytest.mark.parametrize("value", ["2027-01-150", "x 2027-01-15", "2027-01-15T10:00"])
def test_malformed_dates(value: str) -> None:
    assert read_date(value) is None

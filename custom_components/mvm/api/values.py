"""
Readers of single values of the API responses.

A missing or implausible value is ``None``; nothing is guessed.
"""

import re
from datetime import date
from typing import Any

from .errors import MvmParseError

_DATE_RE = re.compile(r"\s*(\d{4})\s*[-.]\s*(\d{1,2})\s*[-.]\s*(\d{1,2})\.?\s*")
# Thousands are grouped by spaces (also no-break ones) or dots, in threes.
_AMOUNT_RE = re.compile(
    r"\s*(-)?\s*(\d{1,3}(?:[\s.]\d{3})+|\d+)(?:,(\d+))?\s*(?:Ft|HUF)?\s*"
)


def read_object(value: object, what: str) -> dict[str, Any]:
    """Return a required JSON object."""
    if not isinstance(value, dict):
        msg = f"{what} is not an object"
        raise MvmParseError(msg)
    return value


def read_list(value: object, what: str) -> list[dict[str, Any]]:
    """Return a list of JSON objects; a missing list is empty."""
    if value is None:
        return []
    if not isinstance(value, list):
        msg = f"{what} is not a list"
        raise MvmParseError(msg)
    return [read_object(item, what) for item in value]


def read_text(value: object) -> str | None:
    """Return a non-empty, stripped text."""
    if not isinstance(value, str):
        return None
    return value.strip() or None


def require_text(value: object, what: str) -> str:
    """Return a text that the response must have."""
    text = read_text(value)
    if text is None:
        msg = f"{what} is missing"
        raise MvmParseError(msg)
    return text


def read_id(value: object, what: str) -> str:
    """Return an identifier, which the API wraps as ``{"id": ...}``."""
    return require_text(value.get("id") if isinstance(value, dict) else value, what)


def read_bool(value: object) -> bool | None:
    """Return a boolean, never derived from other types."""
    return value if isinstance(value, bool) else None


def read_int(value: object) -> int | None:
    """Return a non-negative whole number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    return value if isinstance(value, int) and value >= 0 else None


def read_date(value: object) -> date | None:
    """Return a date written as ``2027-01-15`` or ``2027.01.15.``."""
    if not isinstance(value, str) or (match := _DATE_RE.fullmatch(value)) is None:
        return None
    year, month, day = (int(group) for group in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def read_amount(value: object) -> int | None:
    """
    Return an amount of money in forints from a text like ``12 345 Ft``.

    Fillérs are rounded; anything else than one well formed amount is ``None``.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        match = _AMOUNT_RE.fullmatch(value.replace("\N{MINUS SIGN}", "-"))
        if match is None:
            return None
        sign, whole, fraction = match.groups()
        digits = re.sub(r"\D", "", whole)
        value = float(f"{sign or ''}{digits}.{fraction or 0}")
    if not isinstance(value, int | float):
        return None
    try:
        return round(value)
    except ValueError, OverflowError:
        return None

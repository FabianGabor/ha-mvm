"""The tariffs from the explanations of the invoices."""

from datetime import date
from typing import Any

import pytest
from aiomvm import (
    BillingData,
    Invoice,
    Invoices,
    Meter,
    MvmAuthError,
    MvmConnectionError,
    MvmParseError,
    MvmRateLimitError,
    MvmRejectedError,
    Place,
    Utility,
)
from homeassistant.helpers import entity_registry as er

from custom_components.mvm.const import DOMAIN
from custom_components.mvm.tariffs import Tariffs

from .conftest import BILLING_URL, SUBJECT, invoices_payload, meters_payload
from .test_init import answers, setup
from .test_names import register


def meter(place: str, utility: Utility, *serials: str) -> Meter:
    return Meter(
        place=Place(
            id=place, partner_id=None, name=None, address=None, utility=utility
        ),
        registers=tuple(register(serial) for serial in serials),
        dictation_period=None,
        annual_reading_period=None,
        dictation_enabled=None,
    )


METERS = (
    meter("FH1", Utility.ELECTRICITY, "E1", "E2"),
    meter("FH2", Utility.GAS, "G1"),
)


def invoices(*items: tuple[str, int | None, str], available=None) -> Invoices:
    return Invoices(
        total_due=None,
        invoices=tuple(
            Invoice(
                number=number,
                place_id=place,
                amount=None,
                amount_due=None,
                due_date=None if day is None else date(2027, 1, day),
                settled=None,
                status=None,
                billing_period=None,
                explanation_available=available,
            )
            for number, day, place in items
        ),
        places=(),
        balances={},
    )


class Client:
    """Answer the billing data of the invoices."""

    def __init__(self, answers: dict[str, Any]) -> None:
        """Answer with the given values."""
        self.answers = answers
        self.asked: list[str] = []

    async def async_get_billing_data(self, number: str) -> BillingData:
        """Remember the question."""
        self.asked.append(number)
        answer = self.answers[number]
        if isinstance(answer, Exception):
            raise answer
        return answer


def billing(serials: str, *tariffs: str) -> BillingData:
    return BillingData(tuple(serials.split()), tariffs)


async def test_newest_invoice_of_each_meter_once() -> None:
    client = Client(
        {
            "new": billing("E1", "A1"),
            "mid": billing("E1", "OLD"),
            "old": billing("E2", "H"),
            "older": billing("E2", "X"),
        }
    )
    bills = invoices(
        ("older", 1, "FH1"),
        ("old", 2, "FH1"),
        ("new", 9, "FH1"),
        ("gas", 30, "FH2"),
        ("mid", 5, "FH1"),
    )
    tariffs = Tariffs(client)
    expected = ({"E1": "A1", "E2": "H"}, None)
    assert await tariffs.async_find(METERS, bills) == expected
    assert await tariffs.async_find(METERS, bills) == expected
    assert client.asked == ["new", "mid", "old"]


@pytest.mark.parametrize(
    "newest",
    [billing("E1 E2", "A1", "B"), billing("E1 E2", "x" * 41)],
)
async def test_unclear_tariff_is_not_taken_from_an_older_invoice(newest) -> None:
    client = Client({"new": newest, "old": billing("E1 E2", "OLD")})
    bills = invoices(("new", 9, "FH1"), ("old", 1, "FH1"))
    assert await Tariffs(client).async_find(METERS, bills) == ({}, None)
    assert client.asked == ["new"]


async def test_invoice_without_tariffs_says_nothing() -> None:
    client = Client({"new": billing("E1 E2"), "old": billing("E1 E2", "A1")})
    bills = invoices(("new", 9, "FH1"), ("old", None, "FH1"))
    found, _ = await Tariffs(client).async_find(METERS, bills)
    assert found == {"E1": "A1", "E2": "A1"}


@pytest.mark.parametrize("error", [MvmRejectedError("x"), MvmParseError("x")])
async def test_unreadable_invoice_is_not_asked_again(error) -> None:
    client = Client({"bad": error, "good": billing("E1", "A1")})
    bills = invoices(("bad", 9, "FH1"), ("good", 1, "FH1"))
    tariffs = Tariffs(client)
    await tariffs.async_find(METERS, bills)
    assert await tariffs.async_find(METERS, bills) == ({"E1": "A1"}, None)
    assert client.asked == ["bad", "good"]


@pytest.mark.parametrize(
    ("error", "retry_after"),
    [
        (MvmConnectionError("x"), None),
        (MvmAuthError("x"), None),
        (MvmRateLimitError(90), 90),
    ],
)
async def test_passing_failure_is_asked_again(error, retry_after) -> None:
    client = Client({"new": error, "old": billing("E1", "A1")})
    bills = invoices(("new", 9, "FH1"), ("old", 1, "FH1"))
    tariffs = Tariffs(client)
    assert await tariffs.async_find(METERS, bills) == ({}, retry_after)
    assert client.asked == ["new"]
    client.answers["new"] = billing("E2", "H")
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1", "E2": "H"}


async def test_requests_per_update_are_limited() -> None:
    items = [(str(day), day, "FH1") for day in range(1, 11)]
    client = Client({number: billing("other", "A1") for number, _, _ in items})
    tariffs = Tariffs(client)
    await tariffs.async_find(METERS, invoices(*items))
    assert len(client.asked) == 6
    await tariffs.async_find(METERS, invoices(*items))
    assert len(client.asked) == 10


async def test_invoices_without_explanation_are_left_alone() -> None:
    client = Client({})
    bills = invoices(("1", 1, "FH1"), available=False)
    assert await Tariffs(client).async_find(METERS, bills) == ({}, None)
    assert client.asked == []


@pytest.mark.parametrize(
    ("meters", "bills"),
    [(None, invoices()), (METERS, None), ((METERS[1],), invoices(("1", 1, "FH2")))],
)
async def test_nothing_to_ask(meters, bills) -> None:
    client = Client({})
    assert await Tariffs(client).async_find(meters, bills) == ({}, None)
    assert client.asked == []


async def test_entity_is_named_after_the_tariff(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices_payload()},
        billing={
            "json": {
                "diktalasAdatok": {"meroGyariszamList": ["E100"]},
                "partnerAdatok": {"tarifaList": ["A1"]},
            }
        },
    )
    await setup(hass, config_entry)
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{SUBJECT}_FH1_E100-1_reading"
    )
    state = hass.states.get(entity_id)
    assert state.attributes["friendly_name"] == "Otthon A1 consumption"
    assert state.attributes["tariff"] == "A1"


async def test_rate_limit_of_tariffs_holds_for_updates(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices_payload()},
        billing={"status": 429, "headers": {"Retry-After": "120"}},
    )
    await setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    assert coordinator.last_update_success
    assert coordinator.retry_wait() > 60
    assert BILLING_URL.match(str(aioclient_mock.mock_calls[-1][1]))

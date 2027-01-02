"""Which invoices are still to be paid, and which of those are overdue."""

from typing import Any

import pytest

from custom_components.mvm.diagnostics import async_get_config_entry_diagnostics

from .conftest import invoices_payload, meters_payload
from .test_init import answers, setup, state

# The frozen today is later than this.
PAST = "2026.12.29."


def unpaid(
    number: str,
    *,
    status: str | None = "NYITOTT",
    remaining: str | None = "1 000 Ft",
    due: str | None = PAST,
    settled: bool | None = False,
) -> dict[str, Any]:
    entry = invoices_payload()["aktualisSzamlaList"][0]
    entry["szamlaInfo"] |= {
        "szamlaSorszam": number,
        "status": status,
        "kiegyenlitett": settled,
        "fizetendoOsszeg": remaining,
        "hatarido": due,
    }
    return entry


async def download(
    hass, aioclient_mock, config_entry, *entries: dict[str, Any], total: str | None
) -> None:
    invoices = invoices_payload()
    invoices["aktualisOsszegOsszesen"] = total
    invoices["aktualisSzamlaList"] = list(entries)
    answers(
        aioclient_mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices},
    )
    await setup(hass, config_entry)


def states(hass) -> tuple[str, str, str, str]:
    return (
        state(hass, "sensor", "amount_due"),
        state(hass, "sensor", "open_invoices"),
        state(hass, "sensor", "next_due_date"),
        state(hass, "binary_sensor", "overdue"),
    )


@pytest.mark.parametrize("total", ["0 Ft", "-500 Ft"])
async def test_nothing_is_open_while_mvm_says_nothing_is_owed(
    hass, aioclient_mock, config_entry, frozen, total
) -> None:
    await download(
        hass,
        aioclient_mock,
        config_entry,
        unpaid("A"),
        unpaid("B", status=None, settled=None, due=None, remaining=None),
        total=total,
    )
    assert states(hass) == (total.removesuffix(" Ft"), "0", "unknown", "off")
    assert state(hass, "sensor", "FH1_amount_due") == "0"
    assert state(hass, "sensor", "FH1_next_due_date") == "unknown"


@pytest.mark.parametrize("remaining", ["0 Ft", "-2 000 Ft"])
@pytest.mark.parametrize(("status", "settled"), [("NYITOTT", False), (None, None)])
async def test_an_invoice_with_nothing_to_pay_is_not_open(
    hass, aioclient_mock, config_entry, frozen, remaining, status, settled
) -> None:
    await download(
        hass,
        aioclient_mock,
        config_entry,
        unpaid("A", remaining=remaining, status=status, settled=settled),
        unpaid("B", due="2027.01.20."),
        total=None,
    )
    assert states(hass) == ("1000", "1", "2027-01-20", "off")


@pytest.mark.parametrize("total", [None, "sok"])
async def test_an_unreadable_total_or_amount_hides_no_debt(
    hass, aioclient_mock, config_entry, frozen, total
) -> None:
    await download(
        hass, aioclient_mock, config_entry, unpaid("A", remaining=None), total=total
    )
    assert states(hass) == ("unknown", "1", "2026-12-29", "on")


@pytest.mark.parametrize("settled", [False, None])
async def test_a_payment_under_way_is_not_overdue(
    hass, aioclient_mock, config_entry, frozen, settled
) -> None:
    await download(
        hass,
        aioclient_mock,
        config_entry,
        unpaid("A", status="FOLYAMATBAN", settled=settled),
        total="1 000 Ft",
    )
    assert states(hass) == ("1000", "0", "unknown", "off")
    assert state(hass, "sensor", "FH1_next_due_date") == "unknown"


async def test_another_overdue_invoice_still_counts_beside_a_payment(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    await download(
        hass,
        aioclient_mock,
        config_entry,
        unpaid("A", status="FOLYAMATBAN"),
        unpaid("B", status="RESZBEN_KIEGYENLITETT"),
        total="2 000 Ft",
    )
    assert states(hass) == ("2000", "1", "2026-12-29", "on")


async def test_the_next_due_date_passes_over_a_payment_under_way(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    await download(
        hass,
        aioclient_mock,
        config_entry,
        unpaid("A", status="FOLYAMATBAN"),
        unpaid("B", due="2027.01.20."),
        total="2 000 Ft",
    )
    assert states(hass) == ("2000", "1", "2027-01-20", "off")


async def test_processed_invoices_of_a_sale_leave_nothing_open(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    await download(
        hass,
        aioclient_mock,
        config_entry,
        unpaid("A", status="FOLYAMATBAN", remaining="5 000 Ft"),
        unpaid("B", status="FOLYAMATBAN", remaining="-6 000 Ft"),
        total="0 Ft",
    )
    assert states(hass) == ("0", "0", "unknown", "off")
    assert state(hass, "sensor", "FH1_amount_due") == "0"


@pytest.mark.parametrize("total", ["0 Ft", "-1 000 Ft"])
async def test_a_credit_does_not_hide_a_debt(
    hass, aioclient_mock, config_entry, frozen, total
) -> None:
    await download(
        hass,
        aioclient_mock,
        config_entry,
        unpaid("A", remaining="5 000 Ft"),
        unpaid("B", remaining="-6 000 Ft"),
        total=total,
    )
    assert states(hass) == (
        total.removesuffix(" Ft").replace(" ", ""),
        "1",
        "2026-12-29",
        "on",
    )
    assert state(hass, "sensor", "FH1_amount_due") == "5000"


async def test_diagnostics_tell_why_invoices_count(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    await download(
        hass,
        aioclient_mock,
        config_entry,
        unpaid("A", remaining="0 Ft"),
        unpaid("B", status=None, settled=None, remaining=None, due=None),
        total="0 Ft",
    )
    report = (await async_get_config_entry_diagnostics(hass, config_entry))["invoices"]
    assert report["total_is_positive"] is False
    assert report["unsettled"] == [
        {
            "status": "NYITOTT",
            "settled": False,
            "something_to_pay": False,
            "credit": False,
            "past_due": True,
        },
        {
            "status": None,
            "settled": None,
            "something_to_pay": None,
            "credit": None,
            "past_due": None,
        },
    ]

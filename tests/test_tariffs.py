"""The tariffs from the explanations of the invoices."""

import asyncio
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

from custom_components.mvm import tariffs as tariffs_module
from custom_components.mvm.const import DOMAIN
from custom_components.mvm.tariffs import Tariffs, shareable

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


def invoices(
    *items: tuple[str, int | None, str],
    available=None,
    meters=None,
    fields=(),
    periods=None,
) -> Invoices:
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
                billing_period=(periods or {}).get(number),
                explanation_available=available,
                meter_serial=(meters or {}).get(number),
            )
            for number, day, place in items
        ),
        places=(),
        balances={},
        invoice_fields=fields,
    )


class Client:
    """Answer the billing data and the PDF of the invoices."""

    def __init__(
        self, answers: dict[str, Any], pdfs: dict[str, Any] | None = None
    ) -> None:
        """Answer with the given values."""
        self.answers = answers
        self.asked: list[str] = []
        # The meters that each PDF names, or the error of the download.
        self.pdfs = pdfs or {}
        self.downloaded: list[str] = []

    async def async_get_invoice_pdf(self, number: str) -> bytes:
        """Remember the question; the bytes only name the invoice."""
        self.downloaded.append(number)
        if isinstance(error := self.pdfs.get(number), Exception):
            raise error
        return number.encode()

    async def async_get_billing_data(self, number: str) -> BillingData:
        """Remember the question."""
        self.asked.append(number)
        answer = self.answers[number]
        if isinstance(answer, Exception):
            raise answer
        return answer


class Store:
    """A store in memory."""

    def __init__(self, data: dict[str, str] | None = None) -> None:
        """Start with the given content."""
        self.data = data
        self.saved = 0

    async def async_load(self) -> dict[str, str] | None:
        """Return the content."""
        return self.data

    async def async_save(self, data: dict[str, str]) -> None:
        """Keep a copy."""
        self.data = dict(data)
        self.saved += 1


def finder(client: Client, store: Store | None = None) -> Tariffs:
    return Tariffs(client, store or Store())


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
    tariffs = finder(client)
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
    assert await finder(client).async_find(METERS, bills) == ({}, None)
    assert client.asked == ["new"]


async def test_invoice_without_tariffs_says_nothing() -> None:
    client = Client({"new": billing("E1 E2"), "old": billing("E1 E2", "A1")})
    bills = invoices(("new", 9, "FH1"), ("old", None, "FH1"))
    found, _ = await finder(client).async_find(METERS, bills)
    assert found == {"E1": "A1", "E2": "A1"}


@pytest.mark.parametrize("error", [MvmRejectedError("x"), MvmParseError("x")])
async def test_unreadable_invoice_is_not_asked_again(error) -> None:
    client = Client({"bad": error, "good": billing("E1", "A1")})
    bills = invoices(("bad", 9, "FH1"), ("good", 1, "FH1"))
    tariffs = finder(client)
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
    tariffs = finder(client)
    assert await tariffs.async_find(METERS, bills) == ({}, retry_after)
    assert client.asked == ["new"]
    client.answers["new"] = billing("E2", "H")
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1", "E2": "H"}


async def test_requests_per_update_are_limited() -> None:
    items = [(str(day), day, "FH1") for day in range(1, 11)]
    client = Client({number: billing("E1", "") for number, _, _ in items})
    tariffs = finder(client)
    await tariffs.async_find(METERS, invoices(*items))
    assert len(client.asked) == 6
    await tariffs.async_find(METERS, invoices(*items))
    assert len(client.asked) == 10


async def test_invoices_without_explanation_are_tried_last() -> None:
    client = Client({"flagged": billing("E1", "A1"), "unflagged": billing("E2", "H")})
    bills = Invoices(
        total_due=None,
        invoices=(
            *invoices(("unflagged", 9, "FH1"), available=False).invoices,
            *invoices(("flagged", 1, "FH1"), available=True).invoices,
        ),
        places=(),
        balances={},
    )
    tariffs = finder(client)
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1", "E2": "H"}
    assert client.asked == ["flagged", "unflagged"]
    assert tariffs.report()["invoices_by_explanation_flag"] == {"true": 1, "false": 1}


async def test_report_holds_no_serials_or_numbers() -> None:
    answer = BillingData(
        ("E1", "SECRET-SERIAL"), ("A1",), ("partnerAdatok.tarifaList",)
    )
    client = Client({"SECRET-INVOICE": MvmRejectedError("refused"), "2": answer})
    bills = invoices(("SECRET-INVOICE", 9, "FH1"), ("2", 1, "FH1"))
    tariffs = finder(client)
    await tariffs.async_find(METERS, bills)
    report = tariffs.report()
    assert report == {
        "invoices_by_explanation_flag": {"none": 2},
        "electricity_meters": 2,
        "invoice_meter_numbers": {"named": 0, "matching": 0},
        "invoice_fields": [],
        "pdfs": [None],
        "asked": 2,
        "unreadable": 1,
        "errors": ["The invoice PDF cannot be read", "refused"],
        "answers": [
            {
                "meters": 2,
                "matching_meters": 1,
                "tariffs": ["A1"],
                "fields": ["partnerAdatok.tarifaList"],
            }
        ],
    }
    assert "SECRET" not in str(report)


async def test_report_tells_why_nothing_could_be_read() -> None:
    tariffs = finder(Client({"1": MvmConnectionError("unreachable")}))
    await tariffs.async_find(METERS, invoices(("1", 1, "FH1")))
    assert tariffs.report()["errors"] == ["unreachable"]


@pytest.mark.parametrize(
    ("meters", "bills"),
    [(None, invoices()), (METERS, None), ((METERS[1],), invoices(("1", 1, "FH2")))],
)
async def test_nothing_to_ask(meters, bills) -> None:
    client = Client({})
    assert await finder(client).async_find(meters, bills) == ({}, None)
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


async def test_stored_tariffs_survive_failures_and_restarts() -> None:
    store = Store({"E1": "A1"})
    client = Client({"new": MvmConnectionError("x")})
    bills = invoices(("new", 9, "FH1"))
    assert await finder(client, store).async_find(METERS, bills) == ({"E1": "A1"}, None)
    assert await finder(client, store).async_find(None, None) == ({"E1": "A1"}, None)
    assert store.saved == 0


async def test_known_tariff_of_a_newly_unclear_meter_is_dropped() -> None:
    store = Store({"E1": "A1", "E2": "H"})
    client = Client({"new": billing("E1", "A1", "B")})
    found, _ = await finder(client, store).async_find(
        METERS, invoices(("new", 9, "FH1"))
    )
    assert found == {"E2": "H"}
    assert store.data == {"E2": "H"}


async def test_slow_answers_are_given_up(monkeypatch) -> None:
    class Slow(Client):
        async def async_get_billing_data(self, number: str) -> BillingData:
            if number == "slow":
                await asyncio.sleep(10)
            return await super().async_get_billing_data(number)

    monkeypatch.setattr(tariffs_module, "_SECONDS_PER_UPDATE", 0.01)
    client = Slow({"new": billing("E1", "A1")})
    bills = invoices(("new", 9, "FH1"), ("slow", 1, "FH1"))
    assert await finder(client).async_find(METERS, bills) == ({"E1": "A1"}, None)


def entity(hass):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{SUBJECT}_FH1_E100-1_reading"
    )
    return hass.states.get(entity_id)


KNOWN = {
    "json": {
        "diktalasAdatok": {"meroGyariszamList": ["E100"]},
        "partnerAdatok": {"tarifaList": ["A1"]},
    }
}


def serve(mock, billing_answer) -> None:
    answers(
        mock,
        meters={"json": meters_payload()},
        invoices={"json": invoices_payload()},
        billing=billing_answer,
    )


async def test_tariff_that_comes_later_renames_the_entity(
    hass, hass_storage, aioclient_mock, config_entry, frozen
) -> None:
    serve(aioclient_mock, {"status": 500})
    await setup(hass, config_entry)
    assert entity(hass).attributes["friendly_name"] == "Otthon Consumption"
    serve(aioclient_mock, KNOWN)
    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert entity(hass).attributes["friendly_name"] == "Otthon A1 consumption"
    key = f"{DOMAIN}.{config_entry.entry_id}.meter_tariffs"
    assert hass_storage[key]["data"] == {"E100": "A1"}

    # A restart that meets an MVM error keeps the name.
    serve(aioclient_mock, {"status": 500})
    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert entity(hass).attributes["friendly_name"] == "Otthon A1 consumption"

    await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


@pytest.mark.parametrize("reason", ["dictating", "sent", "rate_limited"])
async def test_no_reload_while_a_dictation_may_be_in_doubt(
    hass, aioclient_mock, config_entry, frozen, reason
) -> None:
    serve(aioclient_mock, {"status": 500})
    await setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    if reason == "dictating":
        coordinator.dictating = True
    elif reason == "rate_limited":
        coordinator.rate_limited(3600)
        # The update that finds the tariffs must still run.
        coordinator.retry_wait = iter([0.0, 3600.0]).__next__
    else:
        coordinator.remember_sent(("FH1", [("E100-1", 1)]))
    serve(aioclient_mock, KNOWN)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert config_entry.runtime_data is coordinator


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("A1", "A1"),
        ("H tarifa", "H tarifa"),
        ("x" * 21, "<other, 21 characters>"),
        ("A1 31N123456", "<other, 12 characters>"),
        ("A1 E1", "<other, 5 characters>"),
    ],
)
def test_only_codes_are_shareable(text, shown) -> None:
    assert shareable(text, {"E1"}) == shown


async def test_report_hides_texts_and_caps_the_list() -> None:
    address = "Example street 1, meter 31N123456"
    answer = BillingData(("E1",), (address, "a", "b", "c", "d", "e"))
    tariffs = finder(Client({"1": answer}))
    await tariffs.async_find(METERS, invoices(("1", 1, "FH1")))
    shown = tariffs.report()["answers"][0]["tariffs"]
    assert shown == [f"<other, {len(address)} characters>", "a", "b", "c", "d"]


@pytest.mark.parametrize(
    ("error", "message"),
    [(MvmRateLimitError(90), "Too many requests"), (TimeoutError(), "timeout")],
)
async def test_report_tells_of_rate_limit_and_timeout(error, message) -> None:
    client = Client({"1": error})
    tariffs = finder(client)
    await tariffs.async_find(METERS, invoices(("1", 1, "FH1")))
    assert tariffs.report()["errors"] == [message]
    client.answers["1"] = billing("E1", "A1")
    await tariffs.async_find(METERS, invoices(("1", 1, "FH1")))
    assert tariffs.report()["errors"] == []


@pytest.mark.parametrize("error", [MvmAuthError("no"), MvmConnectionError("down")])
async def test_unexplained_invoice_does_not_block_the_rest(error) -> None:
    client = Client({"bad": error, "good": billing("E1", "A1")})
    bills = invoices(("bad", 9, "FH1"), ("good", 1, "FH1"), available=False)
    assert await finder(client).async_find(METERS, bills) == ({"E1": "A1"}, None)


async def test_rate_limit_of_an_unexplained_invoice_still_stops() -> None:
    client = Client({"1": MvmRateLimitError(90), "2": billing("E1", "A1")})
    bills = invoices(("1", 9, "FH1"), ("2", 1, "FH1"), available=False)
    assert await finder(client).async_find(METERS, bills) == ({}, 90)
    assert client.asked == ["1"]


async def test_invoice_names_the_meter_if_the_explanation_does_not() -> None:
    client = Client({"1": billing("", 'ESZ "A1"'), "2": billing("", 'ESZ "H"')})
    bills = invoices(
        ("1", 9, "FH1"),
        ("2", 1, "FH1"),
        meters={"1": "E1", "2": "E2"},
        fields=("meroszam",),
    )
    tariffs = finder(client)
    assert (await tariffs.async_find(METERS, bills))[0] == {
        "E1": 'ESZ "A1"',
        "E2": 'ESZ "H"',
    }
    report = tariffs.report()
    assert report["invoice_meter_numbers"] == {"named": 2, "matching": 2}
    assert report["invoice_fields"] == ["meroszam"]


async def test_serials_of_the_explanation_come_first() -> None:
    client = Client({"1": billing("E2", "H")})
    bills = invoices(("1", 1, "FH1"), meters={"1": "E1"})
    assert (await finder(client).async_find(METERS, bills))[0] == {"E2": "H"}


@pytest.mark.parametrize("meters", [None, {"1": "OTHER"}])
async def test_no_tariff_without_a_known_meter(meters) -> None:
    client = Client({"1": billing("", "A1")})
    tariffs = finder(client)
    bills = invoices(("1", 1, "FH1"), meters=meters)
    assert (await tariffs.async_find(METERS, bills))[0] == {}
    report = tariffs.report()
    assert report["invoice_meter_numbers"]["matching"] == 0
    assert "OTHER" not in str(report)


async def test_long_name_with_a_short_code_counts() -> None:
    name = 'Egyetemes szolgáltatás "A2" lakossági fogyasztók'
    client = Client({"1": billing("E1", name)})
    bills = invoices(("1", 1, "FH1"))
    assert (await finder(client).async_find(METERS, bills))[0] == {"E1": name}


@pytest.fixture
def pdf_reader(monkeypatch):
    """Read the fake PDFs of a client."""

    def use(client: Client, tariffs: tuple[str, ...] = ()) -> Client:
        def read(data: bytes, serials: set[str]) -> BillingData:
            named = client.pdfs.get(data.decode(), "")
            if named == "broken":
                raise MvmParseError(named)
            found = tuple(s for s in named.split() if s in serials)
            return BillingData(found, tariffs)

        monkeypatch.setattr(tariffs_module, "parse_invoice_pdf", read)
        return client

    return use


NEWEST = (("a", 9, "FH1"), ("h", 8, "FH1"), ("a-old", 7, "FH1"), ("h-old", 6, "FH1"))


def nameless(pdfs: dict[str, Any]) -> Client:
    names = {"a": "A1", "h": "H", "a-old": "A1", "h-old": "H"}
    return Client({n: billing("", t) for n, t in names.items()}, pdfs)


async def test_the_pdf_names_the_meter(pdf_reader) -> None:
    client = pdf_reader(nameless({"a": "E1", "h": "E2"}))
    store = Store()
    tariffs = finder(client, store)
    bills = invoices(*NEWEST)
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1", "E2": "H"}
    # Older invoices are not needed once every meter is known.
    assert client.downloaded == ["a", "h"]
    assert tariffs.report()["pdfs"] == [
        {"matching_meters": 1, "tariffs": []},
        {"matching_meters": 1, "tariffs": []},
    ]
    # An invoice is downloaded once; the match survives a restart with no PDFs.
    await tariffs.async_find(METERS, bills)
    assert client.downloaded == ["a", "h"]
    failing = pdf_reader(nameless({"a": MvmConnectionError("down")}))
    assert (await finder(failing, store).async_find(METERS, bills))[0] == {
        "E1": "A1",
        "E2": "H",
    }


async def test_no_download_if_the_explanation_names_the_meter(pdf_reader) -> None:
    client = pdf_reader(Client({"a": billing("E1 E2", "A1")}))
    await finder(client).async_find(METERS, invoices(("a", 1, "FH1")))
    assert client.downloaded == []


async def test_pdf_alone_if_the_explanation_cannot_be_read(pdf_reader) -> None:
    client = pdf_reader(
        Client({"a": MvmRejectedError("no")}, {"a": "E1"}), tariffs=("A1",)
    )
    tariffs = finder(client)
    assert (await tariffs.async_find(METERS, invoices(("a", 1, "FH1"))))[0] == {
        "E1": "A1"
    }
    assert tariffs.choices() == ["A1"]


@pytest.mark.parametrize("bad", ["broken", MvmRejectedError("no"), "OTHER"])
async def test_a_useless_pdf_is_not_downloaded_again(pdf_reader, bad) -> None:
    client = pdf_reader(nameless({"a": bad, "a-old": "E1"}))
    tariffs = finder(client)
    bills = invoices(("a", 9, "FH1"), ("a-old", 1, "FH1"))
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1"}
    await tariffs.async_find(METERS, bills)
    assert client.downloaded == ["a", "a-old"]
    assert "OTHER" not in str(tariffs.report())


@pytest.mark.parametrize(
    ("error", "retry"),
    [(MvmConnectionError("down"), None), (MvmRateLimitError(90), 90)],
)
async def test_failed_download_is_tried_again(pdf_reader, error, retry) -> None:
    client = pdf_reader(nameless({"a": error, "h": "E2"}))
    tariffs = finder(client)
    bills = invoices(*NEWEST)
    assert await tariffs.async_find(METERS, bills) == ({}, retry)
    assert client.downloaded == ["a"]
    client.pdfs["a"] = "E1"
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1", "E2": "H"}


async def test_refused_pdf_of_an_unexplained_invoice_is_passed_over(
    pdf_reader,
) -> None:
    client = pdf_reader(nameless({"a": MvmAuthError("no"), "h": "E2"}))
    tariffs = finder(client)
    bills = invoices(*NEWEST, available=False)
    for _ in range(2):
        assert (await tariffs.async_find(METERS, bills))[0] == {}
    assert (await tariffs.async_find(METERS, bills))[0] == {"E2": "H"}


async def test_refused_pdf_of_an_explained_invoice_is_not_passed_over(
    pdf_reader,
) -> None:
    client = pdf_reader(nameless({"a": MvmAuthError("no"), "h": "E2"}))
    tariffs = finder(client)
    for _ in range(4):
        assert (await tariffs.async_find(METERS, invoices(*NEWEST)))[0] == {}


async def test_one_failing_pdf_blocks_only_for_a_while(pdf_reader) -> None:
    client = pdf_reader(nameless({"a": MvmConnectionError("down"), "h": "E2"}))
    tariffs = finder(client)
    bills = invoices(*NEWEST)
    assert (await tariffs.async_find(METERS, bills))[0] == {}
    assert (await tariffs.async_find(METERS, bills))[0] == {}
    assert (await tariffs.async_find(METERS, bills))[0] == {"E2": "H"}
    await tariffs.async_find(METERS, bills)
    assert client.downloaded.count("a") == 4
    client.pdfs["a"] = "E1"
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1", "E2": "H"}


async def test_meter_numbered_differently_on_the_invoice_list(pdf_reader) -> None:
    client = pdf_reader(nameless({"a": "E1"}))
    bills = invoices(("a", 1, "FH1"), meters={"a": "OTHER"})
    assert (await finder(client).async_find(METERS, bills))[0] == {"E1": "A1"}


async def test_older_invoice_does_not_decide_at_the_cap(
    pdf_reader, monkeypatch
) -> None:
    monkeypatch.setattr(tariffs_module, "_PDFS_PER_UPDATE", 0)
    client = pdf_reader(Client({"new": billing("", "H"), "old": billing("E1", "A1")}))
    bills = invoices(("new", 9, "FH1"), ("old", 1, "FH1"))
    assert (await finder(client).async_find(METERS, bills))[0] == {}


async def test_downloads_are_capped(pdf_reader, monkeypatch) -> None:
    monkeypatch.setattr(tariffs_module, "_PDFS_PER_UPDATE", 1)
    client = pdf_reader(nameless({"a": "E1", "h": "E2"}))
    tariffs = finder(client)
    bills = invoices(*NEWEST)
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1"}
    assert (await tariffs.async_find(METERS, bills))[0] == {"E1": "A1", "E2": "H"}


async def test_failing_pdfs_do_not_use_up_the_downloads(
    pdf_reader, monkeypatch
) -> None:
    monkeypatch.setattr(tariffs_module, "_PDFS_PER_UPDATE", 2)
    client = pdf_reader(
        nameless(
            {
                "a": MvmConnectionError("down"),
                "h": MvmConnectionError("down"),
                "a-old": "E1",
                "h-old": "E2",
            }
        )
    )
    tariffs = finder(client)
    bills = invoices(*NEWEST)
    for _ in range(10):
        found = (await tariffs.async_find(METERS, bills))[0]
    assert found == {"E1": "A1", "E2": "H"}


async def test_pdf_download_that_hangs_counts_as_a_failure(
    pdf_reader, monkeypatch
) -> None:
    monkeypatch.setattr(tariffs_module, "_SECONDS_PER_PDF", 0.01)
    client = pdf_reader(nameless({"h": "E2"}))
    download = client.async_get_invoice_pdf

    async def hang_on_the_newest(number: str) -> bytes:
        if number == "a":
            await asyncio.sleep(10)
        return await download(number)

    client.async_get_invoice_pdf = hang_on_the_newest
    tariffs = finder(client)
    bills = invoices(*NEWEST[:2])
    for _ in range(3):
        found = (await tariffs.async_find(METERS, bills))[0]
    assert found == {"E2": "H"}


def test_two_hanging_pdfs_both_count_before_the_update_is_cancelled() -> None:
    assert 2 * tariffs_module._SECONDS_PER_PDF < tariffs_module._SECONDS_PER_UPDATE

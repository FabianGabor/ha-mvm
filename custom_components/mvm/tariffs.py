"""Find which tariff each electricity meter is billed at."""

import asyncio
import re
from collections import Counter
from datetime import date
from typing import TYPE_CHECKING, Any

from aiomvm import (
    MvmAuthError,
    MvmConnectionError,
    MvmParseError,
    MvmRateLimitError,
    MvmRejectedError,
    Utility,
)
from homeassistant.helpers.storage import Store

from .const import DOMAIN, LOGGER
from .names import short_tariff

if TYPE_CHECKING:
    from aiomvm import BillingData, Invoice, Invoices, Meter, MvmClient
    from homeassistant.core import HomeAssistant

# Only electricity invoices name tariffs, each needs a request of its own.
_REQUESTS_PER_UPDATE = 6
_SECONDS_PER_UPDATE = 30
# Longer texts are descriptions that would not fit into a name.
_MAX_TARIFF_LENGTH = 40
# What diagnostics show: short texts without long numbers, and not too many.
_MAX_CODE_LENGTH = 20
_NUMBER = re.compile(r"\d{4}")
_MAX_REPORTED = 5
_DATE = re.compile(r"(\d{4})[.-]\s?(\d\d)[.-]\s?(\d\d)")
_DATES_OF_A_PERIOD = 2
_DIGIT = re.compile(r"\d")
_LETTER = re.compile(r"[^\W\d_]")


def shareable(tariff: str, serials: set[str]) -> str:
    """
    Return the tariff for diagnostics only if it looks like a tariff's code.

    The text is MVM's and could hold anything; diagnostics get posted publicly.
    """
    if (
        len(tariff) <= _MAX_CODE_LENGTH
        and not _NUMBER.search(tariff)
        and not any(serial in tariff for serial in serials)
    ):
        return tariff
    return f"<other, {len(tariff)} characters>"


def tariff_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, str]]:
    """Return where the tariffs of an account are remembered."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.tariffs")


def _serials(meters: tuple[Meter, ...]) -> set[str]:
    return {
        register.meter_serial
        for meter in meters
        if meter.place.utility is Utility.ELECTRICITY
        for register in meter.registers
    }


def _newest_first(invoices: Invoices, places: set[str]) -> list[Invoice]:
    """
    Order the invoices of the places: explained ones first, then newest first.

    Those that MVM says have no explanation are still tried, last, in case the
    flag is about something else.
    """
    return sorted(
        (invoice for invoice in invoices.invoices if invoice.place_id in places),
        key=lambda invoice: (
            invoice.explanation_available is not False,
            invoice.due_date or date.min,
        ),
        reverse=True,
    )


def _period_end(billing_period: str | None) -> date | None:
    """Return the last day of a billing period given as two dates."""
    found = _DATE.findall(billing_period or "")
    if len(found) != _DATES_OF_A_PERIOD:
        return None
    try:
        return date(*(int(part) for part in found[-1]))
    except ValueError:
        return None


def _shape(text: str) -> str:
    """Hide every letter and digit: diagnostics only need the format."""
    return _DIGIT.sub("9", _LETTER.sub("a", text[:_MAX_TARIFF_LENGTH]))


def _last_read(meters: tuple[Meter, ...], serials: set[str]) -> dict[str, date]:
    read: dict[str, date] = {}
    for meter in meters:
        for register in meter.registers:
            serial = register.meter_serial
            reading = register.last_reading
            if serial in serials and reading and reading.read_on:
                read[serial] = max(reading.read_on, read.get(serial, date.min))
    return read


def _match_by_dates(
    read: dict[str, date], serials: set[str], ends: dict[str, date]
) -> dict[str, str]:
    """
    Give each meter the tariff whose newest invoice ends with its last reading.

    Only if that tells every one of the meters its own, different tariff: one
    meter's reading alone can fall on the last day of another meter's invoice.
    Two meters with the same tariff have to be set by hand.
    """
    matched = {}
    for serial in serials:
        tariffs = [t for t, end in ends.items() if end == read.get(serial)]
        if len(tariffs) != 1:
            return {}
        matched[serial] = tariffs[0]
    return matched if len(set(matched.values())) == len(matched) else {}


def _billed_meters(invoice: Invoice, billing: BillingData) -> tuple[str, ...]:
    """
    Return the serials of the meters that the invoice bills.

    The explanation may list none; the invoice list names the meter then.
    """
    if billing.meter_serials:
        return billing.meter_serials
    return () if invoice.meter_serial is None else (invoice.meter_serial,)


class Tariffs:
    """
    The tariffs of the meters, read from the explanations of the invoices.

    An invoice never changes, so it is asked about once while loaded. What was
    found is stored, so that the names are right from the start and a failure
    takes nothing away.
    """

    def __init__(self, client: MvmClient, store: Store[dict[str, str]]) -> None:
        """Ask with the given client, remember in the given store."""
        self._client = client
        self._store = store
        self._known: dict[str, str] | None = None
        self._billing: dict[str, BillingData | None] = {}
        # For diagnostics: nothing that identifies the account or a meter.
        self._flags: dict[str, int] = {}
        self._wanted: set[str] = set()
        self._errors: set[str] = set()
        self._numbered: dict[str, int] = {}
        self._invoice_fields: list[str] = []
        self._periods: list[str] = []
        self._dated = 0

    def choices(self) -> list[str]:
        """Return the tariffs seen on the invoices, for choosing by hand."""
        seen = set((self._known or {}).values())
        for billing in self._billing.values():
            if billing is not None:
                seen.update(billing.tariffs)
        return sorted(t for t in seen if len(short_tariff(t)) <= _MAX_TARIFF_LENGTH)

    def report(self) -> dict[str, Any]:
        """Tell what the explanations held, without serials or numbers."""
        answers = [b for b in self._billing.values() if b is not None]
        return {
            "invoices_by_explanation_flag": self._flags,
            "electricity_meters": len(self._wanted),
            "invoice_meter_numbers": self._numbered,
            "invoice_fields": self._invoice_fields,
            "billing_period_formats": self._periods,
            "matched_by_date": self._dated,
            "asked": len(self._billing),
            "unreadable": len(self._billing) - len(answers),
            "errors": sorted(self._errors),
            "answers": [
                {
                    "meters": len(b.meter_serials),
                    "matching_meters": len(self._wanted.intersection(b.meter_serials)),
                    "tariffs": [
                        shareable(t, self._wanted | set(b.meter_serials))
                        for t in b.tariffs[:_MAX_REPORTED]
                    ],
                    "fields": list(b.fields),
                }
                for b in answers
            ],
        }

    async def async_find(
        self, meters: tuple[Meter, ...] | None, invoices: Invoices | None
    ) -> tuple[dict[str, str], float | None]:
        """
        Return the tariffs by meter serial, and MVM's Retry-After if it sent one.

        A meter whose newest invoice lists several tariffs gets none.
        """
        if self._known is None:
            self._known = dict(await self._store.async_load() or {})
        before = dict(self._known)
        self._errors.clear()
        retry_after = None
        if meters is not None and invoices is not None:
            try:
                # The account is locked meanwhile, so a slow MVM must not hold it.
                async with asyncio.timeout(_SECONDS_PER_UPDATE):
                    await self._async_read(meters, invoices, self._known)
            except TimeoutError:
                LOGGER.debug("The tariffs take too long to read")
                self._errors.add("timeout")
            except MvmRateLimitError as err:
                retry_after = err.retry_after
                self._errors.add(str(err))
            except (MvmAuthError, MvmConnectionError) as err:
                LOGGER.debug("The tariffs cannot be read now: %s", err)
                self._errors.add(str(err))
        if self._known != before:
            await self._store.async_save(self._known)
        return dict(self._known), retry_after

    async def _async_read(
        self,
        meters: tuple[Meter, ...],
        invoices: Invoices,
        known: dict[str, str],
    ) -> None:
        wanted = _serials(meters)
        places = {m.place.id for m in meters if m.place.utility is Utility.ELECTRICITY}
        billed: set[str] = set()
        requests = 0
        candidates = _newest_first(invoices, places)
        self._wanted = wanted
        self._dated = 0
        self._flags = dict(
            Counter(str(i.explanation_available).lower() for i in candidates)
        )
        self._numbered = {
            "named": sum(i.meter_serial is not None for i in candidates),
            "matching": sum(i.meter_serial in wanted for i in candidates),
        }
        self._invoice_fields = list(invoices.invoice_fields)
        self._periods = sorted(
            {_shape(i.billing_period) for i in candidates if i.billing_period}
        )[:_MAX_REPORTED]
        for invoice in candidates:
            if wanted <= billed:
                break
            if invoice.number not in self._billing:
                if requests == _REQUESTS_PER_UPDATE:
                    break
                requests += 1
                await self._async_ask(
                    invoice.number,
                    last_resort=invoice.explanation_available is False,
                )
            billing = self._billing[invoice.number]
            if billing is None or not billing.tariffs:
                continue
            new = wanted.intersection(_billed_meters(invoice, billing)) - billed
            billed |= new
            tariff = billing.tariffs[0]
            if (
                len(billing.tariffs) == 1
                and len(short_tariff(tariff)) <= _MAX_TARIFF_LENGTH
            ):
                known.update(dict.fromkeys(new, tariff))
            else:
                for serial in new:
                    known.pop(serial, None)
        for place in places:
            dated = self._dated_at(place, meters, candidates, billed)
            self._dated += len(dated)
            known.update(dated)

    def _dated_at(
        self,
        place: str,
        meters: tuple[Meter, ...],
        candidates: list[Invoice],
        billed: set[str],
    ) -> dict[str, str]:
        """
        Match the meters of one place to its invoices by the dates.

        Nothing is matched while an invoice of the place is still to be read, as
        it may be the one that tells, or if an invoice named one of the meters.
        """
        serials = _serials(tuple(m for m in meters if m.place.id == place))
        invoices = [i for i in candidates if i.place_id == place]
        if serials & billed or any(i.number not in self._billing for i in invoices):
            return {}
        # The last day of the newest invoice of each tariff.
        ends: dict[str, date] = {}
        for invoice in invoices:
            billing = self._billing[invoice.number]
            end = _period_end(invoice.billing_period)
            if billing is None or end is None or len(billing.tariffs) != 1:
                continue
            tariff = billing.tariffs[0]
            if len(short_tariff(tariff)) <= _MAX_TARIFF_LENGTH:
                ends[tariff] = max(end, ends.get(tariff, end))
        return _match_by_dates(_last_read(meters, serials), serials, ends)

    async def _async_ask(self, number: str, *, last_resort: bool) -> None:
        try:
            self._billing[number] = await self._client.async_get_billing_data(number)
        except (MvmParseError, MvmRejectedError) as err:
            # Asking again about this invoice would not help.
            self._errors.add(str(err))
            LOGGER.debug("An invoice has no readable tariffs: %s", err)
            self._billing[number] = None
        except (MvmAuthError, MvmConnectionError) as err:
            # An invoice that should have no explanation must not block the rest.
            if not last_resort or isinstance(err, MvmRateLimitError):
                raise
            self._errors.add(str(err))
            self._billing[number] = None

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
    parse_invoice_pdf,
)
from homeassistant.helpers.storage import Store

from .const import DOMAIN, LOGGER
from .names import short_tariff

if TYPE_CHECKING:
    from aiomvm import BillingData, Invoice, Invoices, Meter, MvmClient
    from homeassistant.core import HomeAssistant

# Only electricity invoices name tariffs, each needs a request of its own.
_REQUESTS_PER_UPDATE = 6
# A PDF is much larger than an answer, and one per meter is enough.
_PDFS_PER_UPDATE = 4
_PDF_ATTEMPTS = 3
_SECONDS_PER_UPDATE = 30
# Well below the limits of the request and of the update, so that two downloads
# which hang both count as failures before either of them cancels one.
_SECONDS_PER_PDF = 10
_PDF_TIMED_OUT = "An invoice PDF took too long"
# Longer texts are descriptions that would not fit into a name.
_MAX_TARIFF_LENGTH = 40
# What diagnostics show: short texts without long numbers, and not too many.
_MAX_CODE_LENGTH = 20
_NUMBER = re.compile(r"\d{4}")
_MAX_REPORTED = 5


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
    # Not ".tariffs": beta 8 kept guesses from dates there, which must not stay.
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.meter_tariffs")


async def async_remove_guessed_tariffs(hass: HomeAssistant, entry_id: str) -> None:
    """Delete what beta 8 guessed from dates; it holds meter serials."""
    await Store[dict[str, str]](hass, 1, f"{DOMAIN}.{entry_id}.tariffs").async_remove()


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


def _billed_meters(invoice: Invoice, billing: BillingData | None) -> tuple[str, ...]:
    """
    Return the serials of the meters that the invoice bills.

    The explanation may list none; the invoice list or the PDF may name them.
    """
    if billing is not None and billing.meter_serials:
        return billing.meter_serials
    return () if invoice.meter_serial is None else (invoice.meter_serial,)


class Tariffs:
    """
    The tariffs of the meters, read from the explanations of the invoices.

    The explanation of an invoice gives the tariff but usually not the meter,
    which its PDF does. An invoice never changes, so each is read once while
    loaded. What was found is stored, so that the names are right from the start
    and a failure takes nothing away.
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
        # What the PDFs of the invoices name; their text is not kept.
        self._pdfs: dict[str, BillingData | None] = {}
        self._failures: Counter[str] = Counter()

    def choices(self) -> list[str]:
        """Return the tariffs seen on the invoices, for choosing by hand."""
        seen = set((self._known or {}).values())
        for billing in (*self._billing.values(), *self._pdfs.values()):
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
            "pdfs": [
                None
                if pdf is None
                else {
                    "matching_meters": len(pdf.meter_serials),
                    "tariffs": [
                        shareable(t, self._wanted) for t in pdf.tariffs[:_MAX_REPORTED]
                    ],
                }
                for pdf in self._pdfs.values()
            ],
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
        pdfs: Counter[bool] = Counter()
        candidates = _newest_first(invoices, places)
        self._wanted = wanted
        self._flags = dict(
            Counter(str(i.explanation_available).lower() for i in candidates)
        )
        self._numbered = {
            "named": sum(i.meter_serial is not None for i in candidates),
            "matching": sum(i.meter_serial in wanted for i in candidates),
        }
        self._invoice_fields = list(invoices.invoice_fields)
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
            tariffs = () if billing is None else billing.tariffs
            serials = _billed_meters(invoice, billing)
            # The invoice list may number meters in another way than the meters.
            if not wanted.intersection(serials):
                if not await self._async_download(invoice, wanted, pdfs):
                    break
                if (pdf := self._pdfs.get(invoice.number)) is None:
                    continue
                serials, tariffs = pdf.meter_serials, tariffs or pdf.tariffs
            if not tariffs:
                continue
            new = wanted.intersection(serials) - billed
            billed |= new
            tariff = tariffs[0]
            if len(tariffs) == 1 and len(short_tariff(tariff)) <= _MAX_TARIFF_LENGTH:
                known.update(dict.fromkeys(new, tariff))
            else:
                for serial in new:
                    known.pop(serial, None)

    async def _async_download(
        self, invoice: Invoice, serials: set[str], spent: Counter[bool]
    ) -> bool:
        """Read the PDF if this update may; say whether older ones may decide."""
        if invoice.number in self._pdfs:
            return True
        # One that keeps failing gets one try per update of its own, or a few
        # of them would use up the downloads for good.
        failing = self._failures[invoice.number] >= _PDF_ATTEMPTS
        if spent[failing] < (1 if failing else _PDFS_PER_UPDATE):
            spent[failing] += 1
            await self._async_read_pdf(invoice, serials)
            return True
        # An older invoice must not decide while this one is unread.
        return failing

    async def _async_read_pdf(self, invoice: Invoice, serials: set[str]) -> None:
        number = invoice.number
        try:
            try:
                async with asyncio.timeout(_SECONDS_PER_PDF):
                    data = await self._client.async_get_invoice_pdf(number)
            except TimeoutError as err:
                raise MvmConnectionError(_PDF_TIMED_OUT) from err
            # Reading a PDF takes seconds and must not hold the event loop.
            self._pdfs[number] = await asyncio.to_thread(
                parse_invoice_pdf, data, serials
            )
        except (MvmParseError, MvmRejectedError) as err:
            self._errors.add(str(err))
            LOGGER.debug("An invoice has no readable PDF: %s", err)
            self._pdfs[number] = None
        except MvmRateLimitError:
            raise
        except (MvmAuthError, MvmConnectionError) as err:
            # A refused login counts only where MVM said there is no explanation.
            flagged = invoice.explanation_available is False
            if isinstance(err, MvmAuthError) and not flagged:
                raise
            # One PDF that keeps failing must not hold back the others, but a
            # passing fault must not lose it either: it is asked again next time.
            self._failures[number] += 1
            if self._failures[number] < _PDF_ATTEMPTS:
                raise
            self._errors.add(str(err))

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

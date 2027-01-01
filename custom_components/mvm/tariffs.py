"""Find which tariff each electricity meter is billed at."""

from datetime import date
from typing import TYPE_CHECKING

from aiomvm import (
    MvmAuthError,
    MvmConnectionError,
    MvmParseError,
    MvmRateLimitError,
    MvmRejectedError,
    Utility,
)

from .const import LOGGER

if TYPE_CHECKING:
    from aiomvm import BillingData, Invoice, Invoices, Meter, MvmClient

# Only electricity invoices name tariffs, each needs a request of its own.
_REQUESTS_PER_UPDATE = 6
# Longer texts are descriptions that would not fit into a name.
_MAX_TARIFF_LENGTH = 40


def _serials(meters: tuple[Meter, ...]) -> set[str]:
    return {
        register.meter_serial
        for meter in meters
        if meter.place.utility is Utility.ELECTRICITY
        for register in meter.registers
    }


def _newest_first(invoices: Invoices, places: set[str]) -> list[Invoice]:
    return sorted(
        (
            invoice
            for invoice in invoices.invoices
            if invoice.place_id in places and invoice.explanation_available is not False
        ),
        key=lambda invoice: invoice.due_date or date.min,
        reverse=True,
    )


class Tariffs:
    """
    The tariffs of the meters, read from the explanations of the invoices.

    An invoice never changes, so each one is asked about only once.
    """

    def __init__(self, client: MvmClient) -> None:
        """Ask with the given client."""
        self._client = client
        self._billing: dict[str, BillingData | None] = {}

    async def async_find(
        self, meters: tuple[Meter, ...] | None, invoices: Invoices | None
    ) -> tuple[dict[str, str], float | None]:
        """
        Return the tariffs by meter serial, and MVM's Retry-After if it sent one.

        A meter whose newest invoice lists several tariffs gets none. A failure
        only leaves tariffs unknown.
        """
        found: dict[str, str] = {}
        if meters is None or invoices is None:
            return found, None
        wanted = _serials(meters)
        places = {m.place.id for m in meters if m.place.utility is Utility.ELECTRICITY}
        billed: set[str] = set()
        requests = 0
        for invoice in _newest_first(invoices, places):
            if wanted <= billed:
                break
            if invoice.number not in self._billing:
                if requests == _REQUESTS_PER_UPDATE:
                    break
                requests += 1
                try:
                    self._billing[
                        invoice.number
                    ] = await self._client.async_get_billing_data(invoice.number)
                except MvmRateLimitError as err:
                    return found, err.retry_after
                except (MvmAuthError, MvmConnectionError) as err:
                    LOGGER.debug("The tariffs cannot be read now: %s", err)
                    break
                except (MvmParseError, MvmRejectedError) as err:
                    # Asking again about this invoice would not help.
                    LOGGER.debug("An invoice has no readable tariffs: %s", err)
                    self._billing[invoice.number] = None
            if (billing := self._billing[invoice.number]) is None:
                continue
            if not billing.tariffs:
                continue
            new = wanted.intersection(billing.meter_serials) - billed
            billed |= new
            tariff = billing.tariffs[0]
            if len(billing.tariffs) == 1 and len(tariff) <= _MAX_TARIFF_LENGTH:
                found.update(dict.fromkeys(new, tariff))
        return found, None

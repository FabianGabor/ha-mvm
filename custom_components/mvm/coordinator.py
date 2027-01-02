"""Download the data of one account."""

import asyncio
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from aiomvm import (
    Invoice,
    Invoices,
    Meter,
    MvmAuthError,
    MvmClient,
    MvmConnectionError,
    MvmError,
    MvmParseError,
    MvmRateLimitError,
    MvmRejectedError,
    Period,
    Place,
)
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .const import CONF_TARIFFS, DOMAIN, LOGGER, UPDATE_INTERVAL
from .tariffs import Tariffs, tariff_store

if TYPE_CHECKING:
    from collections.abc import Awaitable, Iterable

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


@dataclass(frozen=True, slots=True)
class MvmData:
    """
    Everything downloaded for the account.

    A part that cannot be read is ``None``, so that the other one stays usable.
    """

    meters: tuple[Meter, ...] | None
    invoices: Invoices | None
    errors: dict[str, str]
    # Tariff by meter serial, where an invoice tells it.
    tariffs: dict[str, str] = field(default_factory=dict)

    @property
    def places(self) -> dict[str, Place]:
        """Return every consumption place by its ID."""
        places = {}
        if self.invoices is not None:
            places = {place.id: place for place in self.invoices.places}
        # The meter list is the newer API, so its description wins.
        places.update({meter.place.id: meter.place for meter in self.meters or ()})
        return places

    def meters_of(self, place_id: str) -> tuple[Meter, ...]:
        """
        Return the meters of a place.

        MVM may list one place several times, e.g. with another tariff's meter,
        each time with its own periods.
        """
        return tuple(m for m in self.meters or () if m.place.id == place_id)

    def open_invoices(self, place_id: str | None = None) -> list[Invoice]:
        """Return the invoices still to be paid, of one place or of all."""
        return self._unpaid(settled=False, place_id=place_id)

    def unknown_invoices(self, place_id: str | None = None) -> list[Invoice]:
        """Return the invoices that may or may not be paid."""
        return self._unpaid(settled=None, place_id=place_id)

    def _unpaid(self, *, settled: bool | None, place_id: str | None) -> list[Invoice]:
        """
        Return the invoices of a state on which something may be left to pay.

        MVM leaves some unsettled although nothing is to be paid: those of zero or
        of a credit, and any of them while it says the account owes nothing. The
        latter is not trusted beside an unsettled credit: the total may set it off
        against a debt that is still to be paid.
        """
        if self.invoices is None:
            return []
        total = self.invoices.total_due
        if (
            total is not None
            and total <= 0
            and not any(
                i.settled is not True and i.amount_due is not None and i.amount_due < 0
                for i in self.invoices.invoices
            )
        ):
            return []
        return [
            invoice
            for invoice in self.invoices.invoices
            if invoice.settled is settled
            and place_id in (None, invoice.place_id)
            and (invoice.amount_due is None or invoice.amount_due > 0)
        ]


# MVM may ask for no wait at all, which would repeat the request at once.
_MIN_RETRY_SECONDS = 60
# How long values that may have been recorded are not sent again.
_SENT_BLOCK_SECONDS = 600
# MVM's status of an invoice whose payment is not booked yet.
_PAYMENT_UNDER_WAY = "FOLYAMATBAN"

type Target = tuple[str, list[tuple[str, int]]]


def _still_to_pay(invoices: list[Invoice]) -> list[Invoice]:
    """Leave out the invoices whose payment is under way."""
    return [i for i in invoices if i.status != _PAYMENT_UNDER_WAY]


def next_due_date(invoices: list[Invoice]) -> date | None:
    """
    Return the earliest due date; unknown if any invoice lacks one.

    An invoice whose payment is under way has no date to pay by.
    """
    invoices = _still_to_pay(invoices)
    if any(i.due_date is None for i in invoices):
        return None
    return min((i.due_date for i in invoices if i.due_date), default=None)


def is_overdue(invoices: list[Invoice]) -> bool | None:
    """
    Return whether any of the invoices is past its due date.

    ``None`` if none of the known dates is past but one is unknown.
    An invoice whose payment is under way is not overdue.
    """
    today = dt_util.now().date()
    invoices = _still_to_pay(invoices)
    if any(i.due_date is not None and i.due_date < today for i in invoices):
        return True
    return None if any(i.due_date is None for i in invoices) else False


def dictation_open(meter: Meter) -> bool | None:
    """Return whether a reading can be dictated today, ``None`` if unknown."""
    if not meter.dictation_enabled:
        return meter.dictation_enabled
    period = meter.dictation_period
    if period is None:
        return True
    today = dt_util.now().date()
    return (period.start is None or period.start <= today) and (
        period.end is None or today <= period.end
    )


def any_dictation_open(meters: tuple[Meter, ...]) -> bool | None:
    """Return whether any of the meters can be dictated, ``None`` if unknown."""
    states = [dictation_open(meter) for meter in meters]
    if any(states):
        return True
    return None if not states or None in states else False


def relevant_period(periods: Iterable[Period | None]) -> Period | None:
    """Return the running or next period, without one the last that ended."""
    today = dt_util.now().date()
    known = [p for p in periods if p is not None and (p.start or p.end)]
    if ahead := [p for p in known if p.end is None or p.end >= today]:
        return min(ahead, key=lambda p: (p.start or date.min, p.end or date.max))
    return max(known, key=lambda p: p.end or date.min, default=None)


class MvmCoordinator(DataUpdateCoordinator[MvmData]):
    """Poll the data of one account."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: MvmClient
    ) -> None:
        """Poll with the given client."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self._tariffs = Tariffs(client, tariff_store(hass, entry.entry_id))
        # The tariffs the entities are named after.
        self._named: dict[str, str] | None = None
        self.account_device_id: str | None = None
        self._reported: dict[str, str] = {}
        # The client's selected profile is shared: one dictation at a time, and no
        # update may change the profile between its steps.
        self.client_lock = asyncio.Lock()
        # Never queue a second write: after an unclear one it could record twice.
        self.dictating = False
        self.unloading = False
        # MVM's Retry-After holds for every update, not only the scheduled one.
        self._retry_at = 0.0
        # (place, register, value) to the time until which it is not sent again.
        self._sent: dict[tuple[str, str, int], float] = {}

    def tariff_report(self) -> dict[str, Any]:
        """Tell how reading the tariffs went."""
        return self._tariffs.report()

    def tariff_choices(self) -> list[str]:
        """Return the tariffs that can be chosen for a meter."""
        return self._tariffs.choices()

    def _chosen_over(self, found: dict[str, str]) -> dict[str, str]:
        """Let the tariffs chosen by hand win over the found ones."""
        options = self.config_entry.options if self.config_entry else {}
        tariffs = {**found, **options.get(CONF_TARIFFS, {})}
        return {serial: tariff for serial, tariff in tariffs.items() if tariff}

    def retry_wait(self) -> float:
        """Return how long MVM still wants no requests."""
        return max(self._retry_at - self.hass.loop.time(), 0)

    def rate_limited(self, retry_after: float | None) -> float | None:
        """Remember the Retry-After of MVM and return the delay to keep."""
        if retry_after is None:
            return None
        delay = max(retry_after, _MIN_RETRY_SECONDS)
        self._retry_at = max(self._retry_at, self.hass.loop.time() + delay)
        return delay

    def remember_sent(self, target: Target) -> None:
        """Note values that MVM may record, so that they are not sent twice."""
        until = self.hass.loop.time() + _SENT_BLOCK_SECONDS
        place, values = target
        self._sent.update(
            {(place, register, value): until for register, value in values}
        )

    def forget_sent(self, target: Target) -> None:
        """Allow values again that MVM surely did not record."""
        place, values = target
        for register, value in values:
            self._sent.pop((place, register, value), None)

    def recently_sent(self, target: Target) -> bool:
        """Return whether any of these values may just have been recorded."""
        now = self.hass.loop.time()
        place, values = target
        return any(
            now < self._sent.get((place, register, value), now)
            for register, value in values
        )

    def write_cancelled(self, target: Target, error: BaseException | None) -> None:
        """Handle a dictation whose caller is gone and cannot learn the outcome."""
        if isinstance(error, MvmRateLimitError):
            self.rate_limited(error.retry_after or _MIN_RETRY_SECONDS)
        # A timeout or an unreadable answer is not a refusal: it may be recorded.
        if isinstance(error, MvmRateLimitError | MvmRejectedError | MvmAuthError):
            self.forget_sent(target)
        else:
            self.remember_sent(target)
            LOGGER.warning(
                "A dictation was cancelled while it was being sent; "
                "check on MVM whether the reading was recorded"
            )
        if self.config_entry is not None:
            self.config_entry.async_create_task(
                self.hass, self.async_refresh(), "mvm refresh after a cancellation"
            )

    async def _async_update_data(self) -> MvmData:
        async with self.client_lock:
            # A new client takes over, so the old one must not use the token.
            if self.unloading:
                return self.data
            if (wait := self.retry_wait()) > 0:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="rate_limited",
                    # HA truncates the time, which would schedule it too early.
                    retry_after=wait + 1,
                )
            return await self._async_download()

    def busy(self) -> bool:
        """Tell if a reload now would forget something that still matters."""
        # What was sent, and how long MVM wants no requests.
        now = self.hass.loop.time()
        return (
            self.dictating
            or self.retry_wait() > 0
            or any(now < until for until in self._sent.values())
        )

    def _rename(self, tariffs: dict[str, str]) -> None:
        """Reload when the tariffs differ from those in the names."""
        if self._named is None:
            self._named = tariffs
            return
        entry = self.config_entry
        if tariffs != self._named and entry is not None and not self.busy():
            self._named = tariffs
            self.hass.config_entries.async_schedule_reload(entry.entry_id)

    async def _async_download(self) -> MvmData:
        errors: dict[str, str] = {}
        try:
            # Without the profile MVM uses the account's default one.
            await self._async_part("profile", self.client.async_load_profile(), errors)
            meters = await self._async_part(
                "meters", self.client.async_get_meters(), errors
            )
            invoices = await self._async_part(
                "invoices", self.client.async_get_invoices(), errors
            )
        except MvmAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except MvmRateLimitError as err:
            delay = self.rate_limited(err.retry_after)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="rate_limited",
                retry_after=None if delay is None else delay + 1,
            ) from err
        except MvmError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        if meters is None and invoices is None:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": "; ".join(errors.values())},
            )
        self._log_changes(errors)
        found, retry_after = await self._tariffs.async_find(meters, invoices)
        self.rate_limited(retry_after)
        tariffs = self._chosen_over(found)
        self._rename(tariffs)
        return MvmData(meters, invoices, errors, tariffs)

    @staticmethod
    async def _async_part[T](
        name: str, request: Awaitable[T], errors: dict[str, str]
    ) -> T | None:
        try:
            return await request
        except MvmRateLimitError:
            raise
        except (MvmConnectionError, MvmParseError, MvmRejectedError) as err:
            errors[name] = str(err)
            return None

    def _log_changes(self, errors: dict[str, str]) -> None:
        """Warn once when a part fails and say once when it recovers."""
        for name, error in errors.items():
            if name not in self._reported:
                LOGGER.warning("The %s of MVM cannot be read: %s", name, error)
        for name in self._reported.keys() - errors.keys():
            LOGGER.info("The %s of MVM can be read again", name)
        self._reported = errors

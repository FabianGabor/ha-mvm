"""Dictation periods and due dates in one calendar."""

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.util import dt as dt_util

from .entity import MvmEntity, add_when_found

if TYPE_CHECKING:
    from collections.abc import Iterable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import MvmCoordinator, MvmData
    from .data import MvmConfigEntry

PARALLEL_UPDATES = 0

# Event titles are shown as they are; MVM is a Hungarian service.
_DICTATION = "Mérőállás diktálása"
_DUE = "Számla fizetési határideje"


def events(data: MvmData) -> list[CalendarEvent]:
    """Return every known event, ordered by its start."""
    found = []
    dictations = set()
    places = data.places
    for meter in data.meters or ():
        period = meter.dictation_period
        if period and period.start and period.end and period.start <= period.end:
            # A place listed with several meters gets one event per period.
            if (key := (meter.place.id, period.start, period.end)) in dictations:
                continue
            dictations.add(key)
            title = meter.place.name or meter.place.address or meter.place.id
            found.append(
                CalendarEvent(
                    summary=f"{_DICTATION}: {title}",
                    start=period.start,
                    end=period.end + timedelta(days=1),
                )
            )
    for invoice in data.open_invoices():
        if invoice.due_date is None:
            continue
        place = places.get(invoice.place_id)
        name = (place and (place.name or place.address)) or invoice.place_id
        amount = invoice.amount_due
        found.append(
            CalendarEvent(
                summary=f"{_DUE}: {name}",
                description=f"{invoice.number}"
                + ("" if amount is None else f", {amount} Ft"),
                start=invoice.due_date,
                end=invoice.due_date + timedelta(days=1),
            )
        )
    return sorted(found, key=lambda event: (event.start, event.summary))


class MvmCalendar(MvmEntity, CalendarEntity):
    """The calendar of the account."""

    def __init__(self, coordinator: MvmCoordinator) -> None:
        """Belong to the account."""
        super().__init__(coordinator, "calendar")

    @property
    def event(self) -> CalendarEvent | None:
        """Return the current or next event."""
        today: date = dt_util.now().date()
        return next((e for e in events(self.coordinator.data) if e.end > today), None)

    async def async_get_events(
        self,
        hass: HomeAssistant,  # noqa: ARG002
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return the events that touch the range."""
        return [
            e
            for e in events(self.coordinator.data)
            if e.start_datetime_local < end_date and e.end_datetime_local > start_date
        ]


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: MvmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the calendar."""

    def find(coordinator: MvmCoordinator) -> Iterable[CalendarEntity]:
        yield MvmCalendar(coordinator)

    add_when_found(entry, async_add_entities, find)

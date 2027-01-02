"""Overdue invoices and open dictation periods."""

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change

from .coordinator import MvmCoordinator, any_dictation_open, is_overdue
from .entity import MvmEntity, MvmPlaceEntity, add_when_found

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .data import MvmConfigEntry

PARALLEL_UPDATES = 0


class _DailyBinarySensor(BinarySensorEntity):
    """The state depends on the date, so it is written again at midnight."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        @callback
        def new_day(_: datetime) -> None:
            self.async_write_ha_state()

        self.async_on_remove(
            async_track_time_change(self.hass, new_day, hour=0, minute=0, second=1)
        )


class MvmOverdueSensor(_DailyBinarySensor, MvmEntity):
    """Whether any invoice is past its due date."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: MvmCoordinator) -> None:
        """Belong to the account."""
        super().__init__(coordinator, "overdue")

    @property
    def is_on(self) -> bool | None:
        """Return whether something is overdue."""
        data = self.coordinator.data
        if data.invoices is None:
            return None
        overdue = is_overdue(data.open_invoices())
        # A past invoice of unknown state leaves the answer open.
        if overdue is False and is_overdue(data.unknown_invoices()) is not False:
            return None
        return overdue


class MvmDictationSensor(_DailyBinarySensor, MvmPlaceEntity):
    """Whether a reading of the place can be dictated."""

    def __init__(self, coordinator: MvmCoordinator, place_id: str) -> None:
        """Belong to the place."""
        super().__init__(coordinator, place_id, "dictation_open")

    @property
    def is_on(self) -> bool | None:
        """Return whether dictation is possible."""
        return any_dictation_open(self.meters)


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: MvmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensors."""

    def find(coordinator: MvmCoordinator) -> Iterable[BinarySensorEntity]:
        if coordinator.data.invoices is not None:
            yield MvmOverdueSensor(coordinator)
        for meter in coordinator.data.meters or ():
            # One per place: add_when_found drops the repeated ones.
            yield MvmDictationSensor(coordinator, meter.place.id)

    add_when_found(entry, async_add_entities, find)

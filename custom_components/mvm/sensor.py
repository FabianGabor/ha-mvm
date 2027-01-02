"""Amounts, dates and meter readings."""

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from aiomvm import Invoice, Period, Register, Utility
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy, UnitOfVolume

from .const import CURRENCY
from .coordinator import MvmCoordinator, MvmData, next_due_date, relevant_period
from .entity import (
    MvmEntity,
    MvmPlaceEntity,
    MvmRegisterEntity,
    add_when_found,
)
from .names import reading_names

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .data import MvmConfigEntry

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class MvmSensorDescription(SensorEntityDescription):
    """A sensor of the account or, with a place ID, of one place."""

    value_fn: Callable[[MvmData, str | None], int | date | None]
    exists_fn: Callable[[MvmData, str | None], bool]
    attributes_fn: Callable[[MvmData, str | None], Mapping[str, Any]] | None = None


def _has_invoices(data: MvmData, _: str | None) -> bool:
    return data.invoices is not None


def _amount_due(data: MvmData, place_id: str | None) -> int | None:
    if data.invoices is None:
        return None
    if place_id is None and data.invoices.total_due is not None:
        return data.invoices.total_due
    amounts = [invoice.amount_due for invoice in data.open_invoices(place_id)]
    # An unreadable amount or payment state would make the sum wrong.
    if data.unknown_invoices(place_id) or any(amount is None for amount in amounts):
        return None
    return sum(amount for amount in amounts if amount is not None)


def _next_due(data: MvmData, place_id: str | None) -> date | None:
    # An invoice that may be unpaid could be due before the known ones.
    if data.unknown_invoices(place_id):
        return None
    return next_due_date(data.open_invoices(place_id))


def _open_count(data: MvmData, _: str | None) -> int | None:
    if data.invoices is None or data.unknown_invoices():
        return None
    return len(data.open_invoices())


def _invoice_attributes(invoice: Invoice) -> dict[str, Any]:
    return {
        "invoice_number": invoice.number,
        "amount": invoice.amount,
        "amount_due": invoice.amount_due,
        "due_date": invoice.due_date,
        "billing_period": invoice.billing_period,
        "settled": invoice.settled,
    }


def _open_attributes(data: MvmData, place_id: str | None) -> Mapping[str, Any]:
    return {"invoices": [_invoice_attributes(i) for i in data.open_invoices(place_id)]}


def _place_invoices(data: MvmData, place_id: str | None) -> list[Invoice]:
    if data.invoices is None:
        return []
    return [i for i in data.invoices.invoices if i.place_id == place_id]


def _latest_invoice(data: MvmData, place_id: str | None) -> Invoice | None:
    invoices = _place_invoices(data, place_id)
    # Without all the dates nothing tells which invoice is the latest.
    if len(invoices) > 1 and any(i.due_date is None for i in invoices):
        return None
    latest = max(invoices, key=lambda i: i.due_date or date.min, default=None)
    # Neither do the dates of invoices that differ but are due on the same day.
    if latest and any(
        i.due_date == latest.due_date and i.amount != latest.amount for i in invoices
    ):
        return None
    return latest


def _balance(data: MvmData, place_id: str | None) -> int | None:
    if data.invoices is None or place_id is None:
        return None
    return data.invoices.balances.get(place_id)


def _period_date(
    period_fn: Callable[[MvmData, str], Period | None], *, end: bool
) -> Callable[[MvmData, str | None], date | None]:
    def value(data: MvmData, place_id: str | None) -> date | None:
        if place_id is None or (period := period_fn(data, place_id)) is None:
            return None
        return period.end if end else period.start

    return value


def _dictation_period(data: MvmData, place_id: str) -> Period | None:
    return relevant_period(m.dictation_period for m in data.meters_of(place_id))


def _annual_period(data: MvmData, place_id: str) -> Period | None:
    return relevant_period(m.annual_reading_period for m in data.meters_of(place_id))


def _has_meter(data: MvmData, place_id: str | None) -> bool:
    return place_id is not None and bool(data.meters_of(place_id))


def _money(key: str, **kwargs: Any) -> MvmSensorDescription:
    return MvmSensorDescription(
        key=key,
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=0,
        **kwargs,
    )


def _date(key: str, **kwargs: Any) -> MvmSensorDescription:
    return MvmSensorDescription(key=key, device_class=SensorDeviceClass.DATE, **kwargs)


_SHARED = (
    _money(
        "amount_due",
        value_fn=_amount_due,
        exists_fn=_has_invoices,
        attributes_fn=_open_attributes,
    ),
    _date(
        "next_due_date",
        value_fn=_next_due,
        exists_fn=_has_invoices,
    ),
)

ACCOUNT_SENSORS = (
    *_SHARED,
    MvmSensorDescription(
        key="open_invoices",
        value_fn=_open_count,
        exists_fn=_has_invoices,
    ),
)

PLACE_SENSORS = (
    *_SHARED,
    _money(
        "account_balance",
        value_fn=_balance,
        exists_fn=lambda data, place: _balance(data, place) is not None,
    ),
    _money(
        "latest_invoice",
        value_fn=lambda data, place: (
            invoice.amount if (invoice := _latest_invoice(data, place)) else None
        ),
        exists_fn=lambda data, place: bool(_place_invoices(data, place)),
        attributes_fn=lambda data, place: (
            _invoice_attributes(invoice)
            if (invoice := _latest_invoice(data, place))
            else {}
        ),
    ),
    _date(
        "dictation_start",
        value_fn=_period_date(_dictation_period, end=False),
        exists_fn=_has_meter,
    ),
    _date(
        "dictation_end",
        value_fn=_period_date(_dictation_period, end=True),
        exists_fn=_has_meter,
    ),
    _date(
        "annual_reading_start",
        entity_registry_enabled_default=False,
        value_fn=_period_date(_annual_period, end=False),
        exists_fn=lambda data, place: (
            place is not None and _annual_period(data, place) is not None
        ),
    ),
    _date(
        "annual_reading_end",
        entity_registry_enabled_default=False,
        value_fn=_period_date(_annual_period, end=True),
        exists_fn=lambda data, place: (
            place is not None and _annual_period(data, place) is not None
        ),
    ),
)


class _DescribedSensor(SensorEntity):
    """The value of a sensor comes from its description."""

    entity_description: MvmSensorDescription
    coordinator: MvmCoordinator

    @property
    def _place(self) -> str | None:
        return getattr(self, "place_id", None)

    @property
    def native_value(self) -> int | date | None:
        """Return the value."""
        return self.entity_description.value_fn(self.coordinator.data, self._place)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return the details."""
        if (attributes_fn := self.entity_description.attributes_fn) is None:
            return None
        return attributes_fn(self.coordinator.data, self._place)


class MvmAccountSensor(_DescribedSensor, MvmEntity):
    """A sensor of the whole account."""

    def __init__(
        self, coordinator: MvmCoordinator, description: MvmSensorDescription
    ) -> None:
        """Describe the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description


class MvmPlaceSensor(_DescribedSensor, MvmPlaceEntity):
    """A sensor of one consumption place."""

    def __init__(
        self,
        coordinator: MvmCoordinator,
        place_id: str,
        description: MvmSensorDescription,
    ) -> None:
        """Describe the sensor."""
        super().__init__(coordinator, place_id, description.key)
        self.entity_description = description


_UNITS = {
    Utility.ELECTRICITY: (SensorDeviceClass.ENERGY, UnitOfEnergy.KILO_WATT_HOUR),
    Utility.GAS: (SensorDeviceClass.GAS, UnitOfVolume.CUBIC_METERS),
}


class MvmReadingSensor(MvmRegisterEntity, SensorEntity):
    """The last reading of a register that MVM knows."""

    def __init__(
        self, coordinator: MvmCoordinator, place_id: str, register: Register
    ) -> None:
        """Take the name from the register, the unit from the kind of utility."""
        super().__init__(coordinator, place_id, register, "reading")
        data = coordinator.data
        utility = data.places[place_id].utility
        registers = [r for m in data.meters_of(place_id) for r in m.registers]
        name = reading_names(registers, utility, data.tariffs)[register.key]
        self._attr_translation_key = name.translation_key
        self._attr_translation_placeholders = name.placeholders
        if utility is not None:
            self._attr_device_class, self._attr_native_unit_of_measurement = _UNITS[
                utility
            ]
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def native_value(self) -> int | None:
        """Return the counter."""
        register = self.register
        if register is None or register.last_reading is None:
            return None
        return register.last_reading.value

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return what identifies the register and how it was read."""
        if (register := self.register) is None:
            return None
        reading = register.last_reading
        return {
            "meter_serial": register.meter_serial,
            "tariff": self.coordinator.data.tariffs.get(register.meter_serial),
            "register_type": register.register_type,
            "dictatable": register.dictatable,
            "read_on": reading.read_on if reading else None,
            "reason": reading.reason if reading else None,
        }


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: MvmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of the account, its places and their registers."""

    def find(coordinator: MvmCoordinator) -> Iterable[SensorEntity]:
        data = coordinator.data
        for description in ACCOUNT_SENSORS:
            if description.exists_fn(data, None):
                yield MvmAccountSensor(coordinator, description)
        for place_id in data.places:
            for description in PLACE_SENSORS:
                if description.exists_fn(data, place_id):
                    yield MvmPlaceSensor(coordinator, place_id, description)
        for meter in data.meters or ():
            for register in meter.registers:
                yield MvmReadingSensor(coordinator, meter.place.id, register)

    add_when_found(entry, async_add_entities, find)

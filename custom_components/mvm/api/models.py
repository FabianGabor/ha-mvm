"""Immutable results of the client."""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import date


class Utility(StrEnum):
    """Kind of public utility."""

    ELECTRICITY = "electricity"
    GAS = "gas"


class DictationStatus(StrEnum):
    """State of a dictation process."""

    PREPARED = "prepared"
    FINISHED = "finished"


class ReadingQuality(StrEnum):
    """How MVM judges a dictated value."""

    OK = "ok"
    BELOW_LAST = "below_last"
    ABOVE_LIMIT = "above_limit"


@dataclass(frozen=True, slots=True)
class Place:
    """A consumption place (felhasználási hely)."""

    id: str
    partner_id: str | None
    name: str | None
    address: str | None
    utility: Utility | None


@dataclass(frozen=True, slots=True)
class Period:
    """A period, for example the one when a reading may be dictated."""

    start: date | None
    end: date | None


@dataclass(frozen=True, slots=True)
class MeterReading:
    """The last known state of a register."""

    value: int
    read_on: date | None
    reason: str | None


@dataclass(frozen=True, slots=True)
class Register:
    """One counter of a meter, for example the night tariff."""

    meter_serial: str
    register_id: str
    register_type: str
    register_name: str | None
    dictatable: bool
    last_reading: MeterReading | None

    @property
    def key(self) -> str:
        """Return an identifier that is unique within the place."""
        return f"{self.meter_serial}-{self.register_id}"


@dataclass(frozen=True, slots=True)
class Meter:
    """The meters of one consumption place."""

    place: Place
    registers: tuple[Register, ...]
    dictation_period: Period | None
    annual_reading_period: Period | None
    dictation_enabled: bool


@dataclass(frozen=True, slots=True)
class Invoice:
    """One invoice."""

    number: str
    place_id: str
    amount: int | None
    amount_due: int | None
    due_date: date | None
    settled: bool | None
    status: str | None
    billing_period: str | None


@dataclass(frozen=True, slots=True)
class Invoices:
    """Open and latest invoices of the account."""

    total_due: int | None
    invoices: tuple[Invoice, ...]
    places: tuple[Place, ...]
    balances: dict[str, int]


@dataclass(frozen=True, slots=True)
class ReadingInput:
    """A value to dictate for a register."""

    register: Register
    value: int


@dataclass(frozen=True, slots=True)
class PreparedValue:
    """A value as MVM understood it."""

    meter_serial: str | None
    register_type: str | None
    value: str | None
    quality: ReadingQuality | None


@dataclass(frozen=True, slots=True)
class DictationResult:
    """Answer of MVM to a step of the dictation."""

    status: DictationStatus
    session_id: str | None
    expected_invoice: str | None
    values: tuple[PreparedValue, ...]

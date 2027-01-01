"""
Pure parsers of the API responses.

The field names are those of the Android app's own data classes.
"""

from typing import Any

from .errors import MvmParseError
from .models import (
    DictationResult,
    DictationStatus,
    Invoice,
    Invoices,
    Meter,
    MeterReading,
    Period,
    Place,
    PreparedValue,
    ReadingQuality,
    Register,
    Utility,
)
from .values import (
    read_amount,
    read_bool,
    read_date,
    read_id,
    read_int,
    read_list,
    read_object,
    read_text,
    require_text,
)

_UTILITIES = {"ARAM": Utility.ELECTRICITY, "GAZ": Utility.GAS}
_QUALITIES = {
    "OK": ReadingQuality.OK,
    "KEVESEBB_MINT_LEGUTOBBI": ReadingQuality.BELOW_LAST,
    "HATARERTEK_FELETTI": ReadingQuality.ABOVE_LIMIT,
}
_STATUSES = {
    "ELOKESZITETT": DictationStatus.PREPARED,
    "BEFEJEZETT": DictationStatus.FINISHED,
}
_SETTLED = {
    "KIEGYENLITETT": True,
    "NYITOTT": False,
    "FOLYAMATBAN": False,
    "RESZBEN_KIEGYENLITETT": False,
}


def parse_active_profile(data: object) -> str | None:
    """Return the ID of the selected user profile."""
    profile = read_int(read_object(data, "profiles").get("aktivProfil"))
    return str(profile) if profile else None


def parse_meters(data: object) -> tuple[Meter, ...]:
    """Parse the response of ``meroora/v3/meroorak``."""
    items = read_object(data, "meters").get("meroorak")
    if items is None:
        msg = "The list of meters is missing"
        raise MvmParseError(msg)
    return tuple(_parse_meter(item) for item in read_list(items, "meters"))


def _parse_meter(item: dict[str, Any]) -> Meter:
    place = read_object(item.get("felhasznalasiHely"), "consumption place")
    functions = item.get("funkciok") or {}
    button = read_object(functions, "functions").get("diktalasButtonConfig") or {}
    return Meter(
        place=Place(
            id=read_id(place.get("felhasznalasiHelyAzonosito"), "place ID"),
            partner_id=read_id(place.get("uzletiPartnerAzonosito"), "partner ID"),
            name=read_text(place.get("nev")),
            address=read_text(place.get("cim")),
            utility=_UTILITIES.get(str(place.get("kozmuSzolgaltatas"))),
        ),
        registers=tuple(
            _parse_register(register)
            for register in read_list(item.get("meroorak"), "registers")
        ),
        dictation_period=_parse_period(item.get("diktalasiIdoszak")),
        annual_reading_period=_parse_period(item.get("evesLeolvasasiIdoszak")),
        dictation_enabled=read_bool(
            read_object(button, "dictation button").get("enabled")
        ),
    )


def _parse_register(item: dict[str, Any]) -> Register:
    meter = read_object(item.get("meroora"), "meter")
    return Register(
        meter_serial=require_text(meter.get("gyariSzam"), "serial number"),
        register_id=require_text(meter.get("szamlaloAzonosito"), "register ID"),
        register_type=require_text(meter.get("szamlaloTipus"), "register type"),
        register_name=read_text(meter.get("szamlaloTipusMegnevezes")),
        dictatable=read_bool(meter.get("diktalhato")) is True,
        last_reading=_parse_reading(item.get("utolsoMeroallas")),
    )


def _parse_reading(value: object) -> MeterReading | None:
    if not isinstance(value, dict):
        return None
    number = read_int(value.get("meroallasErtek"))
    if number is None:
        return None
    return MeterReading(
        value=number,
        read_on=read_date(value.get("leolvasasDatum")),
        reason=read_text(value.get("leolvasasOka")),
    )


def _parse_period(value: object) -> Period | None:
    if not isinstance(value, dict):
        return None
    period = Period(read_date(value.get("kezdet")), read_date(value.get("vege")))
    return period if period.start or period.end else None


def parse_invoices(data: object) -> Invoices:
    """Parse the response of ``api/v1/szamla/list``."""
    response = read_object(data, "invoices")
    current = response.get("aktualisSzamlaList")
    latest = response.get("legutobbiSzamlaList")
    # Without the current list the debts would look smaller than they may be.
    if current is None:
        msg = "The list of current invoices is missing"
        raise MvmParseError(msg)

    invoices: dict[str, Invoice] = {}
    places: dict[str, Place] = {}
    balances: dict[str, int] = {}

    def add(entries: list[dict[str, Any]]) -> None:
        for entry in entries:
            place = _parse_legacy_place(entry.get("felhasznalasiHely"))
            places.setdefault(place.id, place)
            invoice = _parse_invoice(entry.get("szamlaInfo"), place.id)
            invoices.setdefault(invoice.number, invoice)

    # The current list comes first: its places and invoices are the fresher ones.
    add(read_list(current, "current invoices"))
    for group in read_list(latest, "latest invoices"):
        place = _parse_legacy_place(group.get("felhasznalasiHely"))
        places.setdefault(place.id, place)
        balance = read_amount(group.get("folyoszamlaEgyenleg"))
        if balance is not None:
            balances[place.id] = balance
        # An invoice of a group may leave out the place that the group names.
        add(
            [
                {
                    **info,
                    "felhasznalasiHely": info.get("felhasznalasiHely")
                    or group.get("felhasznalasiHely"),
                }
                for info in read_list(group.get("szamlaList"), "invoices of a place")
            ]
        )

    return Invoices(
        total_due=read_amount(response.get("aktualisOsszegOsszesen")),
        invoices=tuple(invoices.values()),
        places=tuple(places.values()),
        balances=balances,
    )


def _parse_legacy_place(value: object) -> Place:
    place = read_object(value, "consumption place of an invoice")
    return Place(
        id=require_text(place.get("felhasznalasiHelyId"), "place ID"),
        partner_id=read_text(place.get("upId")),
        name=read_text(place.get("nev")),
        address=read_text(place.get("teljesCim")) or read_text(place.get("cim")),
        utility=_UTILITIES.get(str(place.get("szolgaltatasTipus"))),
    )


def _parse_invoice(value: object, place_id: str) -> Invoice:
    info = read_object(value, "invoice")
    status = read_text(info.get("status"))
    return Invoice(
        number=require_text(info.get("szamlaSorszam"), "invoice number"),
        place_id=place_id,
        amount=read_amount(info.get("szamlaOsszeg")),
        amount_due=read_amount(info.get("fizetendoOsszeg")),
        due_date=read_date(info.get("hatarido")),
        settled=_parse_settled(
            flag=read_bool(info.get("kiegyenlitett")), status=status
        ),
        status=status,
        billing_period=read_text(info.get("elszamolasiIdoszak")),
    )


def _parse_settled(*, flag: bool | None, status: str | None) -> bool | None:
    known = _SETTLED.get(status) if status else None
    # The two fields disagree: the payment state is unknown.
    if flag is not None and known is not None and flag != known:
        return None
    return flag if flag is not None else known


def parse_dictation(
    data: object, status: DictationStatus | None = None
) -> DictationResult:
    """
    Parse the response of a dictation step.

    The validation step has no status of its own, so the caller passes it.
    """
    response = read_object(data, "dictation")
    if status is None:
        status = _STATUSES.get(str(response.get("diktalasAllapot")))
        if status is None:
            msg = "Unknown state of the dictation"
            raise MvmParseError(msg)
    prepared = response.get("elokeszitettAdatok", response)
    prepared = prepared if isinstance(prepared, dict) else {}
    return DictationResult(
        status=status,
        session_id=read_text(prepared.get("diktalasSessionId")),
        expected_invoice=read_text(prepared.get("varhatoSzamlaertek")),
        values=tuple(
            PreparedValue(
                meter_serial=read_text(value.get("gyariSzam")),
                register_type=read_text(value.get("szamlaloTipus")),
                value=read_text(value.get("rogzitettErtek")),
                quality=_QUALITIES.get(str(value.get("rogzitettErtekMinosites"))),
            )
            for value in read_list(
                prepared.get("elokeszitettErtekek"), "prepared values"
            )
        ),
    )

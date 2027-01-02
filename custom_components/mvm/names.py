"""Plain names for the registers of meters."""

import re
from collections import Counter
from typing import TYPE_CHECKING, NamedTuple

from aiomvm import Utility

if TYPE_CHECKING:
    from collections.abc import Mapping

    from aiomvm import Register

# What MVM's register types measure. The app calls NYARI and TELI H tariff.
_KINDS = {
    "MINDENNAPSZAKI": "consumption",
    "FOGYASZTOTT": "consumption",
    "ELMU_HATASOS_24": "consumption",
    "VISSZATAPLALT": "export",
    "ELMU_HATASOS_24_BETAPLALT": "export",
    "CSUCS": "peak",
    "ELMU_HATASOS_CSUCSIDO": "peak",
    "CSKIVULI": "off_peak",
    "ELMU_HATASOS_CSUCSIDON_KIVULI": "off_peak",
    "ELMU_HATASOS_CSUCSIDO_BETAPLALT": "peak_export",
    "ELMU_HATASOS_CSUCSIDON_KIVULI_BETAPLALT": "off_peak_export",
    "VEZERELT": "controlled",
    "ELMU_HATASOS_VEZERELT": "controlled",
    "ELMU_VEZERELT_EON": "controlled",
    "ELMU_VEZERELT_TITASZ": "controlled",
    "ELMU_VEZERELT_DEMASZ": "controlled",
    "NYARI": "summer",
    "TELI": "winter",
    "TERM_FOGYASZTOTT": "producer_consumption",
    "TERM_VISSZATAPLALT": "producer_export",
    "ELMU_MEDDO_INDUKTIV": "inductive",
    "ELMU_MEDDO_KAPACITIV": "capacitive",
    "ELMU_INDUKTIV_BETAPLALT": "inductive_export",
    "ELMU_KAPACITIV_BETAPLALT": "capacitive_export",
    "ELORE_FIZETOS": "prepaid",
}


# MVM's tariff names are like `ESZ "A1" Lakosság`; the quoted code is enough.
_QUOTED = re.compile(r"[\"„“]\s*([^\"„“”]*[^\"„“”\s])\s*[\"“”]")


def short_tariff(tariff: str) -> str:
    """Return the quoted code of a tariff's name, or the name as it is."""
    codes = _QUOTED.findall(tariff)
    return str(codes[0]) if len(codes) == 1 else tariff


class ReadingName(NamedTuple):
    """The translation of a register's name."""

    translation_key: str
    placeholders: dict[str, str]


def reading_names(
    registers: list[Register],
    utility: Utility | None,
    tariffs: Mapping[str, str],
) -> dict[str, ReadingName]:
    """
    Name the registers of one place, by register key.

    The serial number is added only where the name would not tell the meter.
    """
    several_meters = len({r.meter_serial for r in registers}) > 1
    parts = {r.key: _parts(r, utility, tariffs) for r in registers}
    same = Counter(parts.values())
    suffixes = {
        r.key: r.meter_serial[-4:]
        if same[parts[r.key]] > 1 or (several_meters and parts[r.key][1] is None)
        else ""
        for r in registers
    }
    # The end of the serial, then all of it, may still not be enough.
    for longer in (
        lambda r: r.meter_serial,
        lambda r: f"{r.meter_serial}, {r.register_id or r.register_type or '-'}",
    ):
        taken = Counter((parts[r.key], suffixes[r.key]) for r in registers)
        for r in registers:
            if taken[parts[r.key], suffixes[r.key]] > 1:
                suffixes[r.key] = longer(r)
    names = {}
    for register in registers:
        kind, tariff, label = parts[register.key]
        suffix = suffixes[register.key]
        placeholders = {"suffix": f" ({suffix})" if suffix else ""}
        key = f"reading_{kind}"
        if label is not None:
            placeholders["register"] = label
        if tariff is not None:
            placeholders["tariff"] = tariff
            key += "_tariff"
        names[register.key] = ReadingName(key, placeholders)
    return names


def _parts(
    register: Register, utility: Utility | None, tariffs: Mapping[str, str]
) -> tuple[str, str | None, str | None]:
    """Return the kind, the tariff and MVM's label of an unknown kind."""
    kind = _KINDS.get(register.register_type or "")
    # Gas meters have one counter, and no tariff to tell apart.
    if utility is Utility.GAS and kind in (None, "consumption"):
        return "meter", None, None
    tariff = tariffs.get(register.meter_serial)
    if tariff is not None:
        tariff = short_tariff(tariff)
    if kind is not None:
        return kind, tariff, None
    # MVM does not name or number every counter.
    label = (
        register.register_name or register.register_id or register.register_type or "-"
    )
    return "other", tariff, label

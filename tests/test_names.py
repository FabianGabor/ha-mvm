"""The names of the registers."""

import json
from pathlib import Path

import pytest
from aiomvm import Register, Utility

from custom_components.mvm.names import _KINDS, reading_names, short_tariff

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "mvm"


def register(
    serial: str = "E100", ident: str | None = "1", kind: str | None = None, label=None
) -> Register:
    return Register(
        meter_serial=serial,
        register_id=ident,
        register_type=kind,
        register_name=label,
        dictatable=True,
        last_reading=None,
    )


def translated(language: str, names: dict) -> dict[str, str]:
    path = INTEGRATION / "translations" / f"{language}.json"
    sensors = json.loads(path.read_text())["entity"]["sensor"]
    return {
        key: sensors[name.translation_key]["name"].format(**name.placeholders)
        for key, name in names.items()
    }


def named(registers, tariffs=None, utility=Utility.ELECTRICITY) -> list[str]:
    return list(
        translated("hu", reading_names(registers, utility, tariffs or {})).values()
    )


def test_names_with_tariffs() -> None:
    registers = [
        register("E100", "1", "ELMU_HATASOS_24"),
        register("E100", "2", "ELMU_HATASOS_24_BETAPLALT"),
        register("E200", "1", "ELMU_HATASOS_CSUCSIDO"),
        register("E200", "2", "ELMU_HATASOS_CSUCSIDON_KIVULI"),
        register("E300", "1", "VEZERELT"),
        register("E400", "1", "NYARI"),
        register("E400", "2", "TELI"),
    ]
    tariffs = {"E100": "A1", "E200": "H", "E300": "B", "E400": "GEO"}
    assert named(registers, tariffs) == [
        "A1 fogyasztás",
        "A1 betáplálás",
        "H fogyasztás csúcsidőben",
        "H fogyasztás csúcsidőn kívül",
        "B fogyasztás (vezérelt)",
        "GEO fogyasztás nyáron",
        "GEO fogyasztás télen",
    ]


def test_one_meter_needs_no_serial() -> None:
    registers = [
        register(kind="MINDENNAPSZAKI"),
        register(ident="2", kind="VEZERELT"),
    ]
    assert named(registers) == ["Fogyasztás", "Vezérelt fogyasztás"]


def test_several_meters_without_tariff_show_the_serial_end() -> None:
    registers = [
        register("AAA11234", kind="MINDENNAPSZAKI"),
        register("AAA15678", kind="CSUCS"),
    ]
    assert named(registers) == [
        "Fogyasztás (1234)",
        "Fogyasztás csúcsidőben (5678)",
    ]


def test_same_name_of_two_meters_shows_the_serial_end() -> None:
    registers = [
        register("AAA11234", kind="MINDENNAPSZAKI"),
        register("AAA15678", kind="MINDENNAPSZAKI"),
    ]
    assert named(registers, {"AAA11234": "A1", "AAA15678": "A1"}) == [
        "A1 fogyasztás (1234)",
        "A1 fogyasztás (5678)",
    ]


def test_same_serial_end_shows_the_whole_serial() -> None:
    registers = [
        register("A1234", kind="MINDENNAPSZAKI"),
        register("B1234", kind="MINDENNAPSZAKI"),
    ]
    assert named(registers) == ["Fogyasztás (A1234)", "Fogyasztás (B1234)"]


def test_two_counters_of_a_kind_show_their_ids() -> None:
    registers = [
        register("E100", "1", "VEZERELT"),
        register("E100", "2", "ELMU_VEZERELT_EON"),
    ]
    assert named(registers) == [
        "Vezérelt fogyasztás (E100, 1)",
        "Vezérelt fogyasztás (E100, 2)",
    ]


@pytest.mark.parametrize("kind", [None, "FOGYASZTOTT", "NEM_ISMERT"])
def test_gas_is_just_the_reading(kind) -> None:
    assert named([register(kind=kind)], {"E100": "x"}, Utility.GAS) == ["Mérőállás"]


def test_two_gas_meters() -> None:
    registers = [register("G1111"), register("G2222")]
    assert named(registers, utility=Utility.GAS) == [
        "Mérőállás (1111)",
        "Mérőállás (2222)",
    ]


@pytest.mark.parametrize(
    ("ident", "kind", "label", "expected"),
    [
        ("7", "UJ_TIPUS", "Új számláló", "Új számláló"),
        ("7", None, None, "7"),
        (None, "UJ_TIPUS", None, "UJ_TIPUS"),
        (None, None, None, "-"),
    ],
)
def test_unknown_kind_keeps_mvms_label(ident, kind, label, expected) -> None:
    item = register(ident=ident, kind=kind, label=label)
    assert named([item]) == [expected]
    assert named([item], {"E100": "A1"}) == [f"A1 {expected}"]


@pytest.mark.parametrize("language", ["hu", "en"])
@pytest.mark.parametrize("tariffs", [{}, {"E100": "A1"}])
def test_every_kind_is_translated(language, tariffs) -> None:
    registers = [register(ident=kind, kind=kind) for kind in [*_KINDS, "OTHER"]]
    names = reading_names(registers, Utility.ELECTRICITY, tariffs)
    icons = json.loads((INTEGRATION / "icons.json").read_text())["entity"]["sensor"]
    assert all("{" not in name for name in translated(language, names).values())
    assert {name.translation_key for name in names.values()} <= icons.keys()


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ('ESZ "A1" Lakosság', "A1"),
        ("ESZ „H” Lakosság", "H"),
        ('ESZ "B GEO" Lakosság', "B GEO"),
        ("A1", "A1"),
        ('"A1" és "B"', '"A1" és "B"'),
        ('ESZ "" Lakosság', 'ESZ "" Lakosság'),
        ('ESZ "A1 Lakosság', 'ESZ "A1 Lakosság'),
    ],
)
def test_short_tariff(name, shown) -> None:
    assert short_tariff(name) == shown

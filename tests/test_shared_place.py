"""A place that MVM lists twice, e.g. with the meter of another tariff."""

import copy
from datetime import date
from typing import Any

import pytest
from aiomvm import Meter, Period, Place
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.mvm.const import DOMAIN
from custom_components.mvm.coordinator import any_dictation_open, relevant_period

from .conftest import SUBJECT, invoices_payload, meters_payload
from .test_init import answers, setup, state
from .test_services import calls, report, sensor


def two_meters(
    *, first: dict[str, Any] | None = None, second: dict[str, Any] | None = None
) -> dict[str, Any]:
    """
    List FH1 twice: a meter without a period, then one with the tariff's own.

    ``first`` and ``second`` override fields of the two items.
    """
    payload = meters_payload()
    plain = payload["meroorak"][0]
    tariff = copy.deepcopy(plain)
    del plain["diktalasiIdoszak"]
    del plain["evesLeolvasasiIdoszak"]
    plain["funkciok"]["diktalasButtonConfig"]["enabled"] = False
    for number, register in enumerate(tariff["meroorak"], start=1):
        register["meroora"]["gyariSzam"] = "E300"
        register["utolsoMeroallas"]["meroallasErtek"] = 700 * number
    plain.update(first or {})
    tariff.update(second or {})
    payload["meroorak"].insert(1, tariff)
    return payload


async def load(hass, mock, entry, meters: dict[str, Any]) -> None:
    answers(mock, meters={"json": meters}, invoices={"json": invoices_payload()})
    await setup(hass, entry)


@pytest.mark.parametrize("tariff_first", [False, True])
async def test_every_meter_of_the_place_is_read(
    hass, aioclient_mock, config_entry, frozen, tariff_first
) -> None:
    payload = two_meters()
    if tariff_first:
        payload["meroorak"][:2] = reversed(payload["meroorak"][:2])
    await load(hass, aioclient_mock, config_entry, payload)
    expected = {
        ("sensor", "FH1_E100-1_reading"): "12000",
        ("sensor", "FH1_E100-2_reading"): "3000",
        ("sensor", "FH1_E300-1_reading"): "700",
        ("sensor", "FH1_E300-2_reading"): "1400",
        ("sensor", "FH1_dictation_start"): "2027-01-08",
        ("sensor", "FH1_dictation_end"): "2027-01-15",
        ("binary_sensor", "FH1_dictation_open"): "on",
    }
    for (platform, unique), value in expected.items():
        assert state(hass, platform, unique) == value, unique
    end = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{SUBJECT}_FH1_annual_reading_end"
    )
    assert end


async def test_same_period_is_one_calendar_event(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    period = meters_payload()["meroorak"][0]["diktalasiIdoszak"]
    await load(
        hass,
        aioclient_mock,
        config_entry,
        two_meters(first={"diktalasiIdoszak": period}),
    )
    calendar = er.async_get(hass).async_get_entity_id(
        "calendar", DOMAIN, f"{SUBJECT}_calendar"
    )
    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": calendar,
            "start_date_time": "2027-01-01 00:00:00",
            "end_date_time": "2027-02-01 00:00:00",
        },
        blocking=True,
        return_response=True,
    )
    assert [e["summary"] for e in result[calendar]["events"]] == [
        "Mérőállás diktálása: Otthon",
        "Számla fizetési határideje: Otthon",
    ]


@pytest.mark.usefixtures("dictation_enabled")
async def test_meters_listed_separately_are_not_dictated_together(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    await load(hass, aioclient_mock, config_entry, two_meters())
    readings = {
        sensor(hass, "FH1_E100-1"): 12100,
        sensor(hass, "FH1_E300-1"): 800,
    }
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, readings, confirm=True)
    assert error.value.translation_key == "different_meters"
    assert calls(aioclient_mock) == []


@pytest.mark.usefixtures("dictation_enabled")
async def test_dictation_follows_the_meter_of_the_register(
    hass, aioclient_mock, config_entry, frozen
) -> None:
    await load(hass, aioclient_mock, config_entry, two_meters())
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert error.value.translation_key == "dictation_closed"
    assert calls(aioclient_mock) == []


TODAY = date(2027, 1, 10)


def span(start: int | None, end: int | None) -> Period:
    return Period(
        start=None if start is None else date(2027, 1, start),
        end=None if end is None else date(2027, 1, end),
    )


@pytest.mark.parametrize(
    ("periods", "expected"),
    [
        ([], None),
        ([None, span(None, None)], None),
        ([span(22, 28), span(13, 16)], span(13, 16)),
        ([span(1, 5), span(22, 28)], span(22, 28)),
        ([span(1, 5), span(8, TODAY.day)], span(8, 10)),
        ([span(1, 3), span(4, 9)], span(4, 9)),
        ([span(22, 28), span(12, None)], span(12, None)),
        ([span(None, 28), span(13, 16)], span(None, 28)),
        ([span(2, None), None], span(2, None)),
        ([span(8, TODAY.day), span(22, 28)], span(8, 10)),
        ([span(12, 28), span(12, 16)], span(12, 16)),
    ],
)
def test_relevant_period(frozen, periods, expected) -> None:
    assert relevant_period(periods) == expected


def meter(enabled: bool | None) -> Meter:
    return Meter(
        place=Place(id="FH1", partner_id=None, name=None, address=None, utility=None),
        registers=(),
        dictation_period=None,
        annual_reading_period=None,
        dictation_enabled=enabled,
    )


@pytest.mark.parametrize(
    ("enabled", "expected"),
    [
        ([], None),
        ([False, False], False),
        ([False, True], True),
        ([None, True], True),
        ([False, None], None),
    ],
)
def test_any_dictation_open(frozen, enabled, expected) -> None:
    assert any_dictation_open(tuple(map(meter, enabled))) is expected

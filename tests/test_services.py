"""Dictating a reading."""

import asyncio
import json
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import probatio as vol
import pytest
from aiomvm import MvmClient, MvmConnectionError, MvmUnknownOutcomeError
from aiomvm.const import TOKEN_URL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.mvm import async_unload_entry, services
from custom_components.mvm.const import DOMAIN
from custom_components.mvm.services import _echoed_value

from .conftest import (
    DICTATION_URL,
    PROFILES_URL,
    SUBJECT,
    invoices_payload,
    meters_payload,
    token_response,
)
from .test_init import answers, setup

pytestmark = pytest.mark.usefixtures("dictation_enabled")


VALIDATE = f"{DICTATION_URL}/meroallas-validacio"
START = f"{DICTATION_URL}/inditas"
FINISH = f"{DICTATION_URL}/befejezes"


def prepared(*qualities: str, value: int = 12100) -> dict[str, Any]:
    return {
        "elokeszitettErtekek": [
            {
                "gyariSzam": "E100",
                "szamlaloTipus": "MINDENNAPSZAKI",
                "rogzitettErtek": str(value),
                "rogzitettErtekMinosites": q,
            }
            for q in qualities
        ]
    }


def dictation(
    mock: AiohttpClientMocker,
    *,
    validated: tuple[str, ...] = ("OK",),
    started: tuple[str, ...] = ("OK",),
    status: str = "ELOKESZITETT",
    session: str | None = "S1",
    value: int = 12100,
) -> None:
    mock.post(VALIDATE, json=prepared(*validated, value=value))
    mock.post(
        START,
        json={
            "diktalasAllapot": status,
            "elokeszitettAdatok": {
                **prepared(*started, value=value),
                "diktalasSessionId": session,
                "varhatoSzamlaertek": "5 000 Ft",
            },
        },
    )
    mock.put(FINISH, json={"meroallasSztornozva": False})


def sensor(hass: HomeAssistant, unique: str) -> str:
    return er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{SUBJECT}_{unique}_reading"
    )


async def report(hass: HomeAssistant, readings: dict, **data: Any):
    return await hass.services.async_call(
        DOMAIN,
        "report_reading",
        {"readings": readings, **data},
        blocking=True,
        return_response=True,
    )


def calls(mock: AiohttpClientMocker) -> list[str]:
    return [str(c[1]) for c in mock.mock_calls if "diktalas" in str(c[1])]


async def test_check_records_nothing(hass, mvm, config_entry, frozen) -> None:
    dictation(mvm, validated=("HATARERTEK_FELETTI",))
    await setup(hass, config_entry)
    result = await report(hass, {sensor(hass, "FH1_E100-1"): 12100})
    assert result["recorded"] is False
    assert result["values"][0]["quality"] == "above_limit"
    assert calls(mvm) == [VALIDATE]


async def test_confirmed(hass, mvm, config_entry, frozen) -> None:
    dictation(mvm)
    await setup(hass, config_entry)
    result = await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert result["recorded"] is True
    assert result["expected_invoice"] == "5 000 Ft"
    assert calls(mvm) == [VALIDATE, START, FINISH]
    sent = next(c[2] for c in mvm.mock_calls if str(c[1]) == FINISH)
    body = json.loads(b"".join([chunk async for chunk in sent]))
    assert body["jovahagyas"] is True
    assert body["diktalasSessionId"] == "S1"
    assert body["felhasznalasiHelyAzonosito"] == {"id": "FH1"}
    assert body["meroallasok"] == [
        {
            "gyariSzam": "E100",
            "meroallas": 12100,
            "szamlaloAzonosito": "1",
            "szamlaloTipus": "MINDENNAPSZAKI",
        }
    ]


async def test_already_finished(hass, mvm, config_entry, frozen) -> None:
    dictation(mvm, status="BEFEJEZETT")
    await setup(hass, config_entry)
    await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert calls(mvm) == [VALIDATE, START]


@pytest.mark.parametrize(
    ("answers", "made"),
    [
        ({"validated": ("KEVESEBB_MINT_LEGUTOBBI",)}, [VALIDATE]),
        ({"started": ("?",)}, [VALIDATE, START]),
    ],
)
async def test_unusual_value_needs_permission(
    hass, mvm, config_entry, frozen, answers, made
) -> None:
    dictation(mvm, value=1, **answers)
    await setup(hass, config_entry)
    readings = {sensor(hass, "FH1_E100-1"): 1}
    with pytest.raises(ServiceValidationError):
        await report(hass, readings, confirm=True)
    assert calls(mvm) == made
    result = await report(hass, readings, confirm=True, allow_unusual=True)
    assert result["recorded"] is True
    assert result["values"][0]["register_type"] == "MINDENNAPSZAKI"


@pytest.mark.parametrize(
    "answers",
    [{"validated": ()}, {"validated": ("OK", "OK")}, {"value": 999}],
)
async def test_answer_about_other_readings_is_refused(
    hass, mvm, config_entry, frozen, answers
) -> None:
    dictation(mvm, **answers)
    await setup(hass, config_entry)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    with pytest.raises(HomeAssistantError) as error:
        await report(hass, readings, confirm=True, allow_unusual=True)
    assert error.value.translation_key == "mismatched_answer"
    assert calls(mvm) == [VALIDATE]


@pytest.mark.parametrize("echo", ["12100,4", "12099,6"])
def test_fraction_is_another_value(echo: str) -> None:
    assert _echoed_value(echo) == -1


@pytest.mark.parametrize("value", [12100.9, -0.5, True, "x", -1, 100_000_000])
async def test_only_whole_readings(hass, mvm, config_entry, value) -> None:
    await setup(hass, config_entry)
    with pytest.raises(vol.Invalid):
        await report(hass, {sensor(hass, "FH1_E100-1"): value})
    assert calls(mvm) == []


async def test_needs_control_of_the_sensor(
    hass, mvm, config_entry, frozen, hass_read_only_user
) -> None:
    await setup(hass, config_entry)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            "report_reading",
            {"readings": {sensor(hass, "FH1_E100-1"): 1}, "confirm": True},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    assert calls(mvm) == []


async def test_no_session(hass, mvm, config_entry, frozen) -> None:
    dictation(mvm, session=None)
    await setup(hass, config_entry)
    with pytest.raises(HomeAssistantError):
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert FINISH not in calls(mvm)


async def test_mvm_refuses(hass, mvm, config_entry, frozen) -> None:
    mvm.post(VALIDATE, status=400)
    await setup(hass, config_entry)
    with pytest.raises(HomeAssistantError, match="HTTP 400"):
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100})


@pytest.mark.parametrize(
    ("registers", "key"),
    [
        (["sensor.unknown"], "unknown_register"),
        (["FH1_E100-1", "FH2_G200-1"], "different_places"),
        (["FH2_G200-1"], "dictation_closed"),
    ],
)
async def test_refused_before_sending(
    hass, mvm, config_entry, frozen, registers, key
) -> None:
    await setup(hass, config_entry)
    readings = {
        name if name.startswith("sensor.") else sensor(hass, name): 5000
        for name in registers
    }
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, readings)
    assert error.value.translation_key == key
    assert calls(mvm) == []


async def test_outside_the_period(hass, mvm, config_entry, frozen) -> None:
    await setup(hass, config_entry)
    frozen.move_to("2027-02-01T12:00:00+01:00")
    with pytest.raises(ServiceValidationError):
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100})


async def test_refused_finish_is_not_repeated(hass, mvm, config_entry, frozen) -> None:
    mvm.put(FINISH, status=401)
    dictation(mvm)
    await setup(hass, config_entry)
    with pytest.raises(HomeAssistantError):
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert calls(mvm).count(FINISH) == 1


async def test_finished_for_other_values_is_not_a_success(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    mvm.post(VALIDATE, json=prepared("OK"))
    mvm.post(
        START,
        json={
            "diktalasAllapot": "BEFEJEZETT",
            "elokeszitettAdatok": prepared("OK", value=12000),
        },
    )
    with pytest.raises(HomeAssistantError) as error:
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert error.value.translation_key == "unverified_record"
    assert FINISH not in calls(mvm)


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500},
        {"status": 204},
        {"exc": TimeoutError},
        {"text": ""},
        {"json": {}},
        {"json": []},
        {"json": {"valami": False}},
        {"json": {"meroallasSztornozva": "false"}},
    ],
)
async def test_unknown_outcome_is_told(hass, mvm, config_entry, frozen, answer) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    mvm.clear_requests()
    mvm.post(TOKEN_URL, json=token_response())
    mvm.post(VALIDATE, json=prepared("OK"))
    mvm.post(
        START,
        json={
            "diktalasAllapot": "ELOKESZITETT",
            "elokeszitettAdatok": {**prepared("OK"), "diktalasSessionId": "S1"},
        },
    )
    mvm.put(FINISH, **answer)
    with pytest.raises(HomeAssistantError) as error:
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert error.value.translation_key == "unknown_outcome"
    assert calls(mvm).count(FINISH) == 1


async def test_dictations_of_a_place_do_not_overlap(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    async with config_entry.runtime_data.client_lock:
        first = asyncio.create_task(report(hass, readings, confirm=True))
        for _ in range(20):
            await asyncio.sleep(0)
        second = asyncio.create_task(report(hass, readings, confirm=True))
        await spin()
        # Without the guard it would wait for the lock; the frozen clock would
        # keep a timeout from ever ending that.
        assert second.done()
        with pytest.raises(ServiceValidationError) as error:
            await second
        assert error.value.translation_key == "dictation_running"
    assert (await first)["recorded"]
    assert calls(mvm) == [VALIDATE, START, FINISH]
    # The refusal ends with the running dictation.
    frozen.tick(601)
    await report(hass, readings, confirm=True)
    assert calls(mvm) == [VALIDATE, START, FINISH] * 2


async def test_no_update_between_the_steps_of_a_dictation(
    hass, mvm, config_entry, frozen, monkeypatch
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    coordinator = config_entry.runtime_data
    validate = MvmClient.async_validate_readings
    updates: list[asyncio.Task] = []

    async def validate_while_an_update_is_due(self: MvmClient, *args: Any):
        result = await validate(self, *args)
        updates.append(asyncio.create_task(coordinator.async_refresh()))
        for _ in range(20):
            await asyncio.sleep(0)
        return result

    monkeypatch.setattr(
        MvmClient, "async_validate_readings", validate_while_an_update_is_due
    )
    mvm.mock_calls.clear()
    await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    await asyncio.gather(*updates)
    urls = [str(call[1]) for call in mvm.mock_calls]
    # The profile is loaded again only after the reading was finished.
    assert urls.index(FINISH) < urls.index(PROFILES_URL)


@pytest.mark.parametrize("change", ["meters_gone", "update_failed"])
async def test_targets_are_resolved_again_after_waiting_for_an_update(
    hass, mvm, config_entry, frozen, change
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    coordinator = config_entry.runtime_data
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    async with coordinator.client_lock:
        task = asyncio.create_task(report(hass, readings, confirm=True))
        for _ in range(20):
            await asyncio.sleep(0)
        if change == "update_failed":
            coordinator.last_update_success = False
        else:
            coordinator.data = replace(coordinator.data, meters=())
    with pytest.raises(ServiceValidationError) as error:
        await task
    assert (
        error.value.translation_key
        == {
            "meters_gone": "unknown_register",
            "update_failed": "stale_data",
        }[change]
    )
    assert calls(mvm) == []


async def test_unload_waits_for_a_running_dictation(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    async with config_entry.runtime_data.client_lock:
        unload = asyncio.create_task(
            hass.config_entries.async_unload(config_entry.entry_id)
        )
        for _ in range(20):
            await asyncio.sleep(0)
        assert not unload.done()
        assert config_entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS
        with pytest.raises(ServiceValidationError):
            await report(hass, readings, confirm=True)
    assert await unload
    assert calls(mvm) == []


async def test_no_update_of_an_unloaded_entry_after_a_dictation(
    hass, mvm, config_entry, frozen, monkeypatch
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    validate = MvmClient.async_validate_readings
    unloads: list[asyncio.Task] = []

    async def validate_while_unloading(self: MvmClient, *args: Any):
        unloads.append(
            asyncio.create_task(hass.config_entries.async_unload(config_entry.entry_id))
        )
        for _ in range(20):
            await asyncio.sleep(0)
        return await validate(self, *args)

    monkeypatch.setattr(MvmClient, "async_validate_readings", validate_while_unloading)
    mvm.mock_calls.clear()
    await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert await unloads[0]
    assert PROFILES_URL not in [str(call[1]) for call in mvm.mock_calls]


@pytest.mark.parametrize("change", ["account", "register", "value"])
async def test_reassigned_target_after_waiting_is_refused(
    hass, mvm, config_entry, frozen, monkeypatch, change
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    resolve = services._resolve
    results: list[Any] = []

    def reassigned(*args: Any):
        coordinator, meter, readings = resolve(*args)
        results.append(coordinator)
        # The second resolution finds the entity under another account or register.
        if len(results) > 1 and change == "account":
            coordinator = object()
        elif len(results) > 1 and change == "value":
            # Swapped entity IDs give a register the other one's value.
            readings = [replace(readings[0], value=readings[0].value + 1)]
        elif len(results) > 1:
            other = replace(readings[0].register, meter_serial="E999")
            readings = [replace(readings[0], register=other)]
        return coordinator, meter, readings

    monkeypatch.setattr(services, "_resolve", reassigned)
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert error.value.translation_key == "unknown_register"
    assert calls(mvm) == []


async def test_follow_up_update_ignores_the_cooldown(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    await config_entry.runtime_data.async_request_refresh()
    mvm.mock_calls.clear()
    await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    urls = [str(call[1]) for call in mvm.mock_calls]
    assert urls.index(FINISH) < urls.index(PROFILES_URL)


@pytest.mark.parametrize("failure", [RuntimeError, asyncio.CancelledError])
async def test_failed_unload_keeps_updating(
    hass, mvm, config_entry, frozen, monkeypatch, failure
) -> None:
    await setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    with monkeypatch.context() as patch:
        patch.setattr(
            hass.config_entries,
            "async_unload_platforms",
            AsyncMock(side_effect=failure),
        )
        with pytest.raises(failure):
            await async_unload_entry(hass, config_entry)
    assert not coordinator.unloading


async def spin() -> None:
    for _ in range(20):
        await asyncio.sleep(0)


@pytest.mark.parametrize("step", ["async_start_dictation", "async_finish_dictation"])
async def test_cancelled_write_ends_and_is_not_repeated(
    hass, mvm, config_entry, frozen, monkeypatch, caplog, step
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    original = getattr(MvmClient, step)
    sending, release, ended = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def slow(self: MvmClient, *args: Any):
        sending.set()
        await release.wait()
        result = await original(self, *args)
        ended.set()
        return result

    monkeypatch.setattr(MvmClient, step, slow)
    mvm.mock_calls.clear()
    task = asyncio.create_task(report(hass, readings, confirm=True))
    await sending.wait()
    task.cancel()
    await spin()
    # A second cancellation must not abandon the request either.
    task.cancel()
    await spin()
    assert not task.done()
    assert config_entry.runtime_data.dictating
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ended.is_set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "check on MVM" in caplog.text
    assert PROFILES_URL in [str(call[1]) for call in mvm.mock_calls]
    assert (FINISH in calls(mvm)) is (step == "async_finish_dictation")

    monkeypatch.setattr(MvmClient, step, original)
    mvm.mock_calls.clear()
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, readings, confirm=True)
    assert error.value.translation_key == "recently_sent"
    assert calls(mvm) == []
    # Checking only records nothing, and other values may be sent.
    assert not (await report(hass, readings))["recorded"]
    frozen.tick(601)
    assert (await report(hass, readings, confirm=True))["recorded"]


async def test_cancelled_write_that_fails(
    hass, mvm, config_entry, frozen, monkeypatch
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    sending, release = asyncio.Event(), asyncio.Event()

    async def failing(*_: Any):
        sending.set()
        await release.wait()
        raise MvmUnknownOutcomeError

    monkeypatch.setattr(MvmClient, "async_finish_dictation", failing)
    task = asyncio.create_task(
        report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    )
    await sending.wait()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not config_entry.runtime_data.dictating


@pytest.mark.parametrize("header", [{}, {"Retry-After": "600"}])
async def test_rate_limited_dictation_waits(
    hass, mvm, config_entry, frozen, header
) -> None:
    await setup(hass, config_entry)
    mvm.post(VALIDATE, status=429, headers=header)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    with pytest.raises(HomeAssistantError):
        await report(hass, readings)
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, readings)
    assert error.value.translation_key == "rate_limited"
    assert calls(mvm) == [VALIDATE]
    assert config_entry.runtime_data.last_update_success


@pytest.mark.parametrize("outcome", ["unknown", "unverified"])
async def test_update_follows_an_unclear_record(
    hass, mvm, config_entry, frozen, outcome
) -> None:
    await setup(hass, config_entry)
    if outcome == "unknown":
        mvm.put(FINISH, status=500)
        dictation(mvm)
    else:
        mvm.post(VALIDATE, json=prepared("OK"))
        mvm.post(
            START,
            json={
                "diktalasAllapot": "BEFEJEZETT",
                "elokeszitettAdatok": prepared("OK", value=12000),
            },
        )
    # An active cooldown must not delay the update.
    await config_entry.runtime_data.async_request_refresh()
    mvm.mock_calls.clear()
    with pytest.raises(HomeAssistantError):
        await report(hass, {sensor(hass, "FH1_E100-1"): 12100}, confirm=True)
    assert PROFILES_URL in [str(call[1]) for call in mvm.mock_calls]


async def test_register_order_does_not_matter(
    hass, mvm, config_entry, frozen, monkeypatch
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    mvm.mock_calls.clear()
    resolve = services._resolve
    seen: list[int] = []

    def reordered(*args: Any):
        coordinator, meter, readings = resolve(*args)
        seen.append(len(readings))
        return coordinator, meter, readings[::-1] if len(seen) > 1 else readings

    monkeypatch.setattr(services, "_resolve", reordered)
    readings = {
        sensor(hass, "FH1_E100-1"): 12100,
        sensor(hass, "FH1_E100-2"): 12100,
    }
    with pytest.raises(HomeAssistantError) as error:
        await report(hass, readings)
    # Past the comparison: MVM's mock answers about one register only.
    assert error.value.translation_key == "mismatched_answer"


async def test_cancelled_follow_up_does_not_send_again(
    hass, mvm, config_entry, frozen, monkeypatch
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    refreshing = asyncio.Event()

    async def waiting() -> None:
        refreshing.set()
        await asyncio.Event().wait()

    with monkeypatch.context() as patch:
        patch.setattr(config_entry.runtime_data, "async_refresh", waiting)
        task = asyncio.create_task(report(hass, readings, confirm=True))
        await refreshing.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, readings, confirm=True)
    assert error.value.translation_key == "recently_sent"
    assert calls(mvm).count(FINISH) == 1


@pytest.mark.parametrize(
    ("answer", "sent"),
    [({"status": 500}, 1), ({"status": 400}, 2), ({"json": {}}, 1)],
)
async def test_only_a_clear_refusal_allows_the_values_again(
    hass, mvm, config_entry, frozen, answer, sent
) -> None:
    await setup(hass, config_entry)
    mvm.put(FINISH, **answer)
    dictation(mvm)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    for _ in range(2):
        with pytest.raises(HomeAssistantError):
            await report(hass, readings, confirm=True)
    assert calls(mvm).count(FINISH) == sent


async def test_sent_values_are_blocked_in_any_combination(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    coordinator.remember_sent(("FH1", [("a", 1)]))
    coordinator.remember_sent(("FH2", [("b", 2)]))
    assert coordinator.recently_sent(("FH1", [("a", 1), ("c", 3)]))
    assert coordinator.recently_sent(("FH2", [("b", 2)]))
    assert not coordinator.recently_sent(("FH1", [("a", 2)]))
    assert not coordinator.recently_sent(("FH2", [("a", 1)]))
    coordinator.forget_sent(("FH1", [("a", 1)]))
    assert not coordinator.recently_sent(("FH1", [("a", 1)]))
    frozen.tick(601)
    assert not coordinator.recently_sent(("FH2", [("b", 2)]))


@pytest.mark.parametrize("header", [{}, {"Retry-After": "3600"}])
async def test_rate_limit_of_a_cancelled_write_is_kept(
    hass, mvm, config_entry, frozen, monkeypatch, header
) -> None:
    await setup(hass, config_entry)
    mvm.put(FINISH, status=429, headers=header)
    dictation(mvm)
    original = MvmClient.async_finish_dictation
    sending, release = asyncio.Event(), asyncio.Event()

    async def slow(self: MvmClient, *args: Any):
        sending.set()
        await release.wait()
        return await original(self, *args)

    monkeypatch.setattr(MvmClient, "async_finish_dictation", slow)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    task = asyncio.create_task(report(hass, readings, confirm=True))
    await sending.wait()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    coordinator = config_entry.runtime_data
    assert coordinator.retry_wait() >= 59
    # MVM refused the values, so they may be sent again.
    assert not coordinator.recently_sent(("FH1", [("MINDENNAPSZAKI", 12100)]))
    assert not coordinator._sent


async def test_a_shorter_wait_does_not_replace_a_longer_one(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    coordinator.rate_limited(600)
    coordinator.rate_limited(60)
    assert coordinator.retry_wait() == pytest.approx(600, abs=1)


async def test_cancelled_start_that_times_out_is_not_a_refusal(
    hass, mvm, config_entry, frozen, monkeypatch
) -> None:
    await setup(hass, config_entry)
    dictation(mvm)
    sending, release = asyncio.Event(), asyncio.Event()

    async def timing_out(*_: Any):
        sending.set()
        await release.wait()
        raise MvmConnectionError

    monkeypatch.setattr(MvmClient, "async_start_dictation", timing_out)
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    task = asyncio.create_task(report(hass, readings, confirm=True))
    await sending.wait()
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, readings, confirm=True)
    assert error.value.translation_key == "recently_sent"


async def test_unverified_record_is_not_sent_again(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    mvm.post(VALIDATE, json=prepared("OK"))
    mvm.post(
        START,
        json={
            "diktalasAllapot": "BEFEJEZETT",
            "elokeszitettAdatok": prepared("OK", value=12000),
        },
    )
    readings = {sensor(hass, "FH1_E100-1"): 12100}
    keys = []
    for _ in range(2):
        with pytest.raises(HomeAssistantError) as error:
            await report(hass, readings, confirm=True)
        keys.append(error.value.translation_key)
    assert keys == ["unverified_record", "recently_sent"]


@pytest.mark.parametrize("names", [True, False])
async def test_counters_without_an_id_or_a_type(
    hass, aioclient_mock, config_entry, frozen, names
) -> None:
    payload = meters_payload()
    first, second = payload["meroorak"][0]["meroorak"]
    for item in (first, second):
        del item["meroora"]["szamlaloAzonosito"]
        if not names:
            del item["meroora"]["szamlaloTipusMegnevezes"]
    # One counter keeps its type, the other has none at all.
    del second["meroora"]["szamlaloTipus"]
    answers(
        aioclient_mock,
        meters={"json": payload},
        invoices={"json": invoices_payload()},
    )
    await setup(hass, config_entry)
    readings = {
        sensor(hass, "FH1_E100-MINDENNAPSZAKI"): 12100,
        sensor(hass, "FH1_E100"): 3100,
    }
    for entity_id in readings:
        assert entity_id is not None
        assert "None" not in hass.states.get(entity_id).name
        assert "none" not in entity_id
    echo = prepared("OK")
    echo["elokeszitettErtekek"].append(
        {
            "gyariSzam": "E100",
            "rogzitettErtek": "3100",
            "rogzitettErtekMinosites": "OK",
        }
    )
    aioclient_mock.post(VALIDATE, json=echo)
    result = await report(hass, readings)
    assert result["recorded"] is False
    assert len(result["values"]) == 2

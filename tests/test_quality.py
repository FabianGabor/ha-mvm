"""What the Integration Quality Scale asks for, and the paths not covered elsewhere."""

import importlib.util
from dataclasses import replace
from pathlib import Path
from types import ModuleType

import probatio as vol
import pytest
from aiomvm import MvmClient, MvmRateLimitError
from aiomvm.const import TOKEN_URL
from homeassistant.auth.models import User
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.mvm import async_remove_config_entry_device
from custom_components.mvm.const import DOMAIN
from custom_components.mvm.coordinator import MvmData, dictation_open
from custom_components.mvm.services import SERVICE_REPORT_READING, _whole_number

from .conftest import PROFILES_URL, SUBJECT, token_response
from .test_init import setup
from .test_services import report, sensor

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def test_only_devices_of_vanished_places_can_be_removed(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    registry = dr.async_get(hass)
    old = registry.async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, f"{SUBJECT}_GONE")},
    )
    for device in dr.async_entries_for_config_entry(registry, config_entry.entry_id):
        allowed = await async_remove_config_entry_device(hass, config_entry, device)
        assert allowed is (device.id == old.id)


async def test_rate_limit_delays_the_next_update(
    hass, mvm, config_entry, frozen, monkeypatch
) -> None:
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    coordinator = config_entry.runtime_data

    async def limited(self: MvmClient) -> None:
        raise MvmRateLimitError(120)

    monkeypatch.setattr(MvmClient, "async_get_meters", limited)
    await coordinator.async_refresh()
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.retry_after == 121

    # Any other update before that time sends no request either.
    monkeypatch.undo()
    mvm.mock_calls.clear()
    frozen.tick(50)
    await coordinator.async_refresh()
    assert mvm.mock_calls == []
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert 70 <= coordinator.last_exception.retry_after <= 71

    # In the last second the next try still lies in the future.
    frozen.tick(69.5)
    await coordinator.async_refresh()
    assert mvm.mock_calls == []
    assert coordinator.last_exception.retry_after >= 1

    frozen.tick(1)
    await coordinator.async_refresh()
    assert coordinator.last_update_success


@pytest.mark.parametrize("header", ["0", "1"])
async def test_too_short_retry_after_does_not_loop(
    hass, mvm, config_entry, frozen, header
) -> None:
    await setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    mvm.clear_requests()
    mvm.post(TOKEN_URL, json=token_response())
    mvm.post(PROFILES_URL, status=429, headers={"Retry-After": header})
    await coordinator.async_refresh()
    assert coordinator.last_exception.retry_after == 61
    assert coordinator.retry_wait() == pytest.approx(60, abs=1)


def test_without_invoices_there_is_nothing_unknown() -> None:
    data = MvmData(meters=None, invoices=None, errors={})
    assert data.unknown_invoices() == []
    assert data.open_invoices() == []


async def test_dictation_without_a_period_is_open(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    meter = config_entry.runtime_data.data.meters[0]
    assert dictation_open(meter) is True
    assert dictation_open(replace(meter, dictation_period=None)) is True
    assert dictation_open(replace(meter, dictation_enabled=None)) is None


@pytest.mark.parametrize(("value", "number"), [(" 12 ", 12), (12.0, 12), (0, 0)])
def test_whole_numbers(value: object, number: int) -> None:
    assert _whole_number(value) == number


@pytest.mark.parametrize("value", ["1.5", "", None, float("inf")])
def test_other_values_are_refused(value: object) -> None:
    with pytest.raises(vol.Invalid):
        _whole_number(value)


@pytest.mark.usefixtures("dictation_enabled")
async def test_registers_of_two_places_at_once(hass, mvm, config_entry, frozen) -> None:
    await setup(hass, config_entry)
    readings = {sensor(hass, "FH1_E100-1"): 12100, sensor(hass, "FH2_G200-1"): 4600}
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, readings)
    assert error.value.translation_key == "different_places"


@pytest.mark.usefixtures("dictation_enabled")
async def test_admin_user_and_unloaded_entry(
    hass, mvm, config_entry, frozen, hass_admin_user: User
) -> None:
    await setup(hass, config_entry)
    entity_id = sensor(hass, "FH1_E100-1")
    mvm.post(
        "https://omniapi.mvmnext.hu/meroora/v3/diktalas/meroallas-validacio",
        json={
            "elokeszitettErtekek": [
                {
                    "gyariSzam": "E100",
                    "szamlaloTipus": "MINDENNAPSZAKI",
                    "rogzitettErtek": "12100",
                    "rogzitettErtekMinosites": "OK",
                }
            ]
        },
    )
    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_REPORT_READING,
        {"readings": {entity_id: 12100}},
        context=Context(user_id=hass_admin_user.id),
        blocking=True,
        return_response=True,
    )
    assert result["recorded"] is False
    await hass.config_entries.async_unload(config_entry.entry_id)
    with pytest.raises(ServiceValidationError) as error:
        await report(hass, {entity_id: 12100})
    assert error.value.translation_key == "unknown_register"


def test_module_coverage() -> None:
    script = load("check_module_coverage")

    def report_of(**files: float) -> dict:
        return {
            "files": {
                f"x/{name}.py": {"summary": {"percent_covered": percent}}
                for name, percent in files.items()
            }
        }

    assert script.too_low(report_of(client=95.1, config_flow=100.0, data=0.0)) == []
    assert len(script.too_low(report_of(client=95.0, config_flow=99.9))) == 2


def test_quality_scale_statuses() -> None:
    script = load("check_quality_scale")
    source = 'ALL_RULES = [Rule("a", T.BRONZE), Rule("b", T.PLATINUM, v)]'
    rules = script.core_rules(source)
    assert rules == {"a": "BRONZE", "b": "PLATINUM"}
    assert script.check_statuses(rules, {"a": "done", "b": "done"}) == []
    assert script.check_statuses(rules, {"a": "done", "b": "todo"}, "GOLD") == []
    errors = script.check_statuses(rules, {"a": {"status": "exempt"}, "c": "done"})
    assert errors == [
        "a: an exemption needs a comment",
        "b: not listed",
        "c: unknown rule",
    ]
    assert script.check_statuses(rules, {"a": "todo", "b": "?"}) == [
        "a: required for platinum",
        "b: unknown status '?'",
    ]
    assert script.done_rules(
        {"a": "done", "b": {"status": "done", "comment": "c"}, "c": "todo"}
    ) == ["a", "b"]
    with pytest.raises(ValueError, match="ALL_RULES"):
        script.core_rules("x = 1")


@pytest.mark.parametrize("part", ["meters", "invoices"])
async def test_no_device_removal_while_a_list_is_unknown(
    hass, mvm, config_entry, frozen, part
) -> None:
    await setup(hass, config_entry)
    registry = dr.async_get(hass)
    old = registry.async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, f"{SUBJECT}_GONE")},
    )
    coordinator = config_entry.runtime_data
    coordinator.data = replace(coordinator.data, **{part: None})
    assert not await async_remove_config_entry_device(hass, config_entry, old)


async def test_no_device_removal_while_unloaded(
    hass, mvm, config_entry, frozen
) -> None:
    await setup(hass, config_entry)
    device = dr.async_entries_for_config_entry(
        dr.async_get(hass), config_entry.entry_id
    )[0]
    await hass.config_entries.async_unload(config_entry.entry_id)
    assert not await async_remove_config_entry_device(hass, config_entry, device)

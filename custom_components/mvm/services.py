"""The action that dictates meter readings."""

import asyncio
import re
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, Any

import probatio as vol
from aiomvm import (
    DictationResult,
    DictationStatus,
    Meter,
    MvmError,
    MvmRateLimitError,
    MvmUnknownOutcomeError,
    ReadingInput,
    ReadingQuality,
)
from aiomvm.values import read_amount
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .coordinator import dictation_open
from .entity import account_id

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Mapping

    from .coordinator import MvmCoordinator, Target

SERVICE_REPORT_READING = "report_reading"
ATTR_READINGS = "readings"
ATTR_CONFIRM = "confirm"
ATTR_ALLOW_UNUSUAL = "allow_unusual"
_MAX_READING = 99_999_999


def _whole_number(value: object) -> int:
    """Accept a whole reading only; rounding it would record another value."""
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if type(value) is not int or not 0 <= value <= _MAX_READING:
        msg = "expected a whole, non-negative reading"
        raise vol.Invalid(msg)
    return value


_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_READINGS): vol.All(
            {cv.entity_id: _whole_number},
            vol.Length(min=1),
        ),
        vol.Optional(ATTR_CONFIRM, default=False): cv.boolean,
        vol.Optional(ATTR_ALLOW_UNUSUAL, default=False): cv.boolean,
    }
)


def _invalid(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


def _resolve(
    hass: HomeAssistant, values: dict[str, int]
) -> tuple[MvmCoordinator, Meter, list[ReadingInput]]:
    """Find the registers behind the entities; all must belong to one place."""
    registry = er.async_get(hass)
    targets: dict[str, tuple[MvmCoordinator, Meter, ReadingInput]] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        coordinator: MvmCoordinator = entry.runtime_data
        account = account_id(coordinator)
        for meter in coordinator.data.meters or ():
            for register in meter.registers:
                entity_id = registry.async_get_entity_id(
                    "sensor",
                    DOMAIN,
                    f"{account}_{meter.place.id}_{register.key}_reading",
                )
                if entity_id in values:
                    targets[entity_id] = (
                        coordinator,
                        meter,
                        ReadingInput(register, values[entity_id]),
                    )
    if unknown := values.keys() - targets.keys():
        msg = "unknown_register"
        raise _invalid(msg, entity=", ".join(sorted(unknown)))
    found = list(targets.values())
    coordinator, meter = found[0][0], found[0][1]
    if any(c is not coordinator or m.place.id != meter.place.id for c, m, _ in found):
        msg = "different_places"
        raise _invalid(msg)
    # MVM lists such meters separately; one dictation for them is untested.
    if any(m is not meter for _, m, _ in found):
        msg = "different_meters"
        raise _invalid(msg)
    return coordinator, meter, [reading for _, _, reading in found]


def _check(meter: Meter, readings: list[ReadingInput]) -> None:
    if not dictation_open(meter):
        msg = "dictation_closed"
        raise _invalid(msg)
    for reading in readings:
        if not reading.register.dictatable:
            msg = "not_dictatable"
            raise _invalid(msg, register=reading.register.key)


def _unusual(result: DictationResult, readings: list[ReadingInput]) -> bool:
    """Return whether MVM does not call every value fine."""
    return len(result.values) != len(readings) or any(
        value.quality is not ReadingQuality.OK for value in result.values
    )


def _check_echo(
    result: DictationResult,
    readings: list[ReadingInput],
    error: str = "mismatched_answer",
) -> None:
    """Refuse an answer about other registers or values than the submitted ones."""
    sent = sorted(
        (r.register.meter_serial, r.register.register_type or "", r.value)
        for r in readings
    )
    answered = sorted(
        (v.meter_serial or "", v.register_type or "", _echoed_value(v.value))
        for v in result.values
    )
    if sent != answered:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key=error)


def _echoed_value(value: str | None) -> int:
    # read_amount rounds fillérs, but a reading with a fraction is another value.
    if value is not None and re.search(r",\d*[1-9]", value):
        return -1
    number = read_amount(value)
    return -1 if number is None else number


def _response(result: DictationResult, *, recorded: bool) -> dict[str, Any]:
    return {
        "recorded": recorded,
        "expected_invoice": result.expected_invoice,
        "values": [
            {
                "meter_serial": value.meter_serial,
                "register_type": value.register_type,
                "value": value.value,
                "quality": value.quality,
            }
            for value in result.values
        ],
    }


async def _async_check_permission(call: ServiceCall) -> None:
    """Require the right to control every sensor whose meter is written."""
    if call.context.user_id is None:
        return
    user = await call.hass.auth.async_get_user(call.context.user_id)
    if user is None:
        raise UnknownUser(context=call.context)
    for entity_id in call.data[ATTR_READINGS]:
        if not user.permissions.check_entity(entity_id, POLICY_CONTROL):
            raise Unauthorized(
                context=call.context, entity_id=entity_id, permission=POLICY_CONTROL
            )


async def _async_report_reading(call: ServiceCall) -> ServiceResponse:
    await _async_check_permission(call)
    coordinator, meter, readings = _resolve(call.hass, call.data[ATTR_READINGS])
    if coordinator.dictating:
        msg = "dictation_running"
        raise _invalid(msg)
    coordinator.dictating = True
    try:
        return await _async_report_alone(call, coordinator, _target(meter, readings))
    finally:
        coordinator.dictating = False


def _target(meter: Meter, readings: list[ReadingInput]) -> Target:
    """Return which value goes to which register, in a stable order."""
    return meter.place.id, sorted((r.register.key, r.value) for r in readings)


async def _async_report_alone(
    call: ServiceCall,
    coordinator: MvmCoordinator,
    target: Target,
) -> ServiceResponse:
    try:
        # The refresh afterwards needs the lock too, so it stays outside.
        async with coordinator.client_lock:
            # An update or a reload may have finished while waiting for the lock.
            current, meter, readings = _resolve(call.hass, call.data[ATTR_READINGS])
            # A renamed entity can point to another meter or account by now.
            if current is not coordinator or _target(meter, readings) != target:
                msg = "unknown_register"
                raise _invalid(msg, entity=", ".join(call.data[ATTR_READINGS]))
            # A failed update may have left another profile selected.
            if not coordinator.last_update_success:
                msg = "stale_data"
                raise _invalid(msg)
            _check(meter, readings)
            if coordinator.retry_wait() > 0:
                msg = "rate_limited"
                raise _invalid(msg)
            if call.data[ATTR_CONFIRM] and coordinator.recently_sent(target):
                msg = "recently_sent"
                raise _invalid(msg)
            response = await _async_dictate(
                coordinator, meter, readings, call.data, target
            )
    except MvmUnknownOutcomeError as err:
        await coordinator.async_refresh()
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="unknown_outcome"
        ) from err
    except MvmError as err:
        if isinstance(err, MvmRateLimitError):
            # Without a header the smallest wait applies.
            coordinator.rate_limited(err.retry_after or 0)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="dictation_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    except HomeAssistantError as err:
        # MVM says it is finished, so the data has to be read again.
        if err.translation_key == "unverified_record":
            await coordinator.async_refresh()
        raise
    if response["recorded"]:
        await coordinator.async_refresh()
    return response


async def _async_to_end[T](
    write: Coroutine[Any, Any, T], on_cancel: Callable[[BaseException | None], None]
) -> T:
    """
    Let a request that may record a reading end even if the caller is cancelled.

    Otherwise a restarted script could send the next one while MVM still works.
    """
    task = asyncio.ensure_future(write)
    try:
        # Unlike awaiting the task, ``wait`` does not cancel it with the caller.
        await asyncio.wait([task])
    except asyncio.CancelledError:
        while not task.done():
            with suppress(asyncio.CancelledError):
                await asyncio.wait([task])
        on_cancel(None if task.cancelled() else task.exception())
        raise
    return task.result()


async def _async_finish(
    coordinator: MvmCoordinator, target: Target, write: Coroutine[Any, Any, None]
) -> None:
    """Record the values; only a clear refusal allows sending them again soon."""
    coordinator.remember_sent(target)
    try:
        await _async_to_end(write, partial(coordinator.write_cancelled, target))
    except MvmUnknownOutcomeError:
        raise
    except MvmError:
        coordinator.forget_sent(target)
        raise


async def _async_dictate(
    coordinator: MvmCoordinator,
    meter: Meter,
    readings: list[ReadingInput],
    options: Mapping[str, Any],
    target: Target,
) -> dict[str, Any]:
    client = coordinator.client
    on_cancel = partial(coordinator.write_cancelled, target)
    checked = await client.async_validate_readings(meter.place, readings)
    _check_echo(checked, readings)
    if not options[ATTR_CONFIRM]:
        return _response(checked, recorded=False)
    if not options[ATTR_ALLOW_UNUSUAL] and _unusual(checked, readings):
        msg = "unusual_value"
        raise _invalid(msg)
    result = await _async_to_end(
        client.async_start_dictation(meter.place, readings), on_cancel
    )
    if result.status is DictationStatus.FINISHED:
        coordinator.remember_sent(target)
        # Already recorded: don't report success for something else.
        _check_echo(result, readings, "unverified_record")
    else:
        if result.session_id is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="no_session"
            )
        _check_echo(result, readings)
        if not options[ATTR_ALLOW_UNUSUAL] and _unusual(result, readings):
            msg = "unusual_value"
            raise _invalid(msg)
        await _async_finish(
            coordinator,
            target,
            client.async_finish_dictation(meter.place, readings, result.session_id),
        )
    return _response(result, recorded=True)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions of the integration."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_REPORT_READING,
        _async_report_reading,
        schema=_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )

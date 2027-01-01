"""The action that dictates meter readings."""

from typing import TYPE_CHECKING, Any

import probatio as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .api import (
    DictationResult,
    DictationStatus,
    Meter,
    MvmError,
    ReadingInput,
    ReadingQuality,
)
from .const import DOMAIN
from .coordinator import dictation_open
from .entity import account_id

if TYPE_CHECKING:
    from .coordinator import MvmCoordinator

SERVICE_REPORT_READING = "report_reading"
ATTR_READINGS = "readings"
ATTR_CONFIRM = "confirm"
ATTR_ALLOW_UNUSUAL = "allow_unusual"

_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_READINGS): vol.All(
            {cv.entity_id: vol.All(vol.Coerce(int), vol.Range(min=0, max=99_999_999))},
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


def _response(result: DictationResult, *, recorded: bool) -> dict[str, Any]:
    return {
        "recorded": recorded,
        "expected_invoice": result.expected_invoice,
        "values": [
            {
                "meter_serial": value.meter_serial,
                "value": value.value,
                "quality": value.quality,
            }
            for value in result.values
        ],
    }


async def _async_report_reading(call: ServiceCall) -> ServiceResponse:
    coordinator, meter, readings = _resolve(call.hass, call.data[ATTR_READINGS])
    _check(meter, readings)
    client = coordinator.client
    allow_unusual = call.data[ATTR_ALLOW_UNUSUAL]
    try:
        checked = await client.async_validate_readings(meter.place, readings)
        if not call.data[ATTR_CONFIRM]:
            return _response(checked, recorded=False)
        if not allow_unusual and _unusual(checked, readings):
            msg = "unusual_value"
            raise _invalid(msg)
        result = await client.async_start_dictation(meter.place, readings)
        if result.status is not DictationStatus.FINISHED:
            if result.session_id is None:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="no_session"
                )
            if not allow_unusual and _unusual(result, readings):
                msg = "unusual_value"
                raise _invalid(msg)
            await client.async_finish_dictation(
                meter.place, readings, result.session_id
            )
    except MvmError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="dictation_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    await coordinator.async_request_refresh()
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

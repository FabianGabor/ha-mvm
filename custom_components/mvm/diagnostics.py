"""Diagnostics without anything that identifies the account or the home."""

from typing import TYPE_CHECKING, Any

from .tariffs import shareable

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import MvmConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,  # noqa: ARG001
    entry: MvmConfigEntry,
) -> dict[str, Any]:
    """
    Report the shape of the data.

    This is an explicit allowlist: no names, addresses, identifiers, serial
    numbers, amounts, readings or tokens.
    """
    data = entry.runtime_data.data
    invoices = data.invoices
    return {
        "errors": data.errors,
        "tariffs": entry.runtime_data.tariff_report(),
        "meters": None
        if data.meters is None
        else [
            {
                "utility": meter.place.utility,
                "dictation_enabled": meter.dictation_enabled,
                "has_dictation_period": meter.dictation_period is not None,
                "registers": [
                    {
                        "type": register.register_type,
                        "has_id": register.register_id is not None,
                        "dictatable": register.dictatable,
                        "has_reading": register.last_reading is not None,
                        "tariff": None
                        if (tariff := data.tariffs.get(register.meter_serial)) is None
                        else shareable(tariff, {register.meter_serial}),
                    }
                    for register in meter.registers
                ],
            }
            for meter in data.meters
        ],
        "invoices": None
        if invoices is None
        else {
            "count": len(invoices.invoices),
            "open": len(data.open_invoices()),
            "unknown_state": len(data.unknown_invoices()),
            "places": len(invoices.places),
            "balances": len(invoices.balances),
            "has_total": invoices.total_due is not None,
            "without_amount": sum(i.amount is None for i in invoices.invoices),
            "without_due_date": sum(i.due_date is None for i in invoices.invoices),
            "statuses": sorted({i.status for i in invoices.invoices if i.status}),
        },
    }

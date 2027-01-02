"""Diagnostics without anything that identifies the account or the home."""

from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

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
            "total_is_positive": None
            if invoices.total_due is None
            else invoices.total_due > 0,
            # Why each unsettled invoice counts or not, without its amount or date.
            "unsettled": [
                {
                    "status": invoice.status,
                    "settled": invoice.settled,
                    "something_to_pay": None
                    if invoice.amount_due is None
                    else invoice.amount_due > 0,
                    # A credit keeps the total from closing the other invoices.
                    "credit": None
                    if invoice.amount_due is None
                    else invoice.amount_due < 0,
                    "past_due": None
                    if invoice.due_date is None
                    else invoice.due_date < dt_util.now().date(),
                }
                for invoice in invoices.invoices
                if invoice.settled is not True
            ],
        },
    }

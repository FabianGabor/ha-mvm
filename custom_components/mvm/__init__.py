"""MVM: invoices, debts, meters and meter reading for Home Assistant."""

from typing import TYPE_CHECKING

from aiomvm import MvmAuth, MvmClient
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_integration

from .const import (
    CONF_REFRESH_TOKEN,
    DOMAIN,
    MANUFACTURER,
    dictation_offered,
)
from .coordinator import MvmCoordinator
from .services import async_setup_services
from .tariffs import async_remove_guessed_tariffs, tariff_store

if TYPE_CHECKING:
    from homeassistant.helpers.typing import ConfigType

    from .data import MvmConfigEntry
from .entity import account_id

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR, Platform.CALENDAR, Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:  # noqa: ARG001
    """Register the actions."""
    version = (await async_get_integration(hass, DOMAIN)).version
    if dictation_offered(None if version is None else str(version)):
        async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MvmConfigEntry) -> bool:
    """Set up one account."""
    await async_remove_guessed_tariffs(hass, entry.entry_id)

    @callback
    def store_refresh_token(token: str) -> None:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_REFRESH_TOKEN: token}
        )

    session = async_get_clientsession(hass)
    auth = MvmAuth(session, entry.data[CONF_REFRESH_TOKEN], store_refresh_token)
    coordinator = MvmCoordinator(hass, entry, MvmClient(session, auth))
    await coordinator.async_config_entry_first_refresh()
    # The places hang under the account's device, so it must exist first.
    account = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, account_id(coordinator))},
        entry_type=dr.DeviceEntryType.SERVICE,
        manufacturer=MANUFACTURER,
        translation_key="account",
    )
    coordinator.account_device_id = account.id
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_remove_config_entry_device(
    hass: HomeAssistant,  # noqa: ARG001
    entry: MvmConfigEntry,
    device: dr.DeviceEntry,
) -> bool:
    """
    Allow deleting the device of a place that MVM no longer lists.

    Only when both lists are known: a place may be in only one of them.
    """
    if entry.state is not ConfigEntryState.LOADED:
        return False
    data = entry.runtime_data.data
    if data.meters is None or data.invoices is None:
        return False
    account = account_id(entry.runtime_data)
    current = {(DOMAIN, account)} | {
        (DOMAIN, f"{account}_{place_id}") for place_id in data.places
    }
    return not device.identifiers & current


async def async_remove_entry(hass: HomeAssistant, entry: MvmConfigEntry) -> None:
    """Forget what was stored about a removed account."""
    await tariff_store(hass, entry.entry_id).async_remove()
    await async_remove_guessed_tariffs(hass, entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MvmConfigEntry) -> bool:
    """Unload one account, after its running update or dictation."""
    # A new client must not refresh the token while the old one still works.
    coordinator = entry.runtime_data
    coordinator.unloading = True
    unloaded = False
    try:
        async with coordinator.client_lock:
            unloaded = await hass.config_entries.async_unload_platforms(
                entry, PLATFORMS
            )
    finally:
        coordinator.unloading = unloaded
    return unloaded

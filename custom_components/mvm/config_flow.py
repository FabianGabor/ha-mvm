"""Log in to an MVM account."""

from typing import TYPE_CHECKING, Any

import probatio as vol
from aiomvm import (
    AuthorizationRequest,
    MvmAuth,
    MvmAuthError,
    MvmConnectionError,
    MvmError,
    MvmRedirectError,
    Tokens,
    Utility,
)
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
)

from .const import CONF_REFRESH_TOKEN, CONF_TARIFFS, DOMAIN, LOGGER

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .data import MvmConfigEntry

CONF_REDIRECT_URL = "redirect_url"
CONF_METER = "meter"
CONF_TARIFF = "tariff"
AUTOMATIC = "automatic"
NO_TARIFF = "none"
_SCHEMA = vol.Schema({vol.Required(CONF_REDIRECT_URL): TextSelector()})


class MvmConfigFlow(ConfigFlow, domain=DOMAIN):
    """Let the user log in in a browser and keep only the refresh token."""

    VERSION = 1

    def __init__(self) -> None:
        """Prepare one login attempt for the whole flow."""
        self._request = AuthorizationRequest.create()

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: MvmConfigEntry,  # noqa: ARG004
    ) -> MvmOptionsFlow:
        """Choose the tariffs of the meters."""
        return MvmOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Log in."""
        return await self._async_login_step("user", user_input)

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],  # noqa: ARG002
    ) -> ConfigFlowResult:
        """Start again after the session expired."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Log in again."""
        return await self._async_login_step("reauth_confirm", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Log in again on request, without waiting for the session to expire."""
        return await self._async_login_step("reconfigure", user_input)

    async def _async_login_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            auth = MvmAuth(async_get_clientsession(self.hass))
            try:
                tokens = await auth.async_exchange(
                    self._request, user_input[CONF_REDIRECT_URL]
                )
            except MvmRedirectError:
                errors["base"] = "invalid_url"
            except MvmAuthError:
                errors["base"] = "code_expired"
            except MvmConnectionError:
                errors["base"] = "cannot_connect"
            except MvmError as err:
                LOGGER.warning("Logging in to MVM failed: %s", err)
                errors["base"] = "unknown"
            else:
                return await self._async_finish(tokens)
        return self.async_show_form(
            step_id=step_id,
            data_schema=_SCHEMA,
            errors=errors,
            description_placeholders={"url": self._request.url},
        )

    async def _async_finish(self, tokens: Tokens) -> ConfigFlowResult:
        await self.async_set_unique_id(tokens.subject)
        data = {CONF_REFRESH_TOKEN: tokens.refresh_token}
        if self.source in (SOURCE_REAUTH, SOURCE_RECONFIGURE):
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            entry = (
                self._get_reauth_entry()
                if self.source == SOURCE_REAUTH
                else self._get_reconfigure_entry()
            )
            return self.async_update_reload_and_abort(entry, data=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=tokens.username or "MVM", data=data)


class MvmOptionsFlow(OptionsFlowWithReload):
    """Let the user tell the tariff of a meter, which MVM does not."""

    _serial: str

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the meter."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        if user_input is not None:
            self._serial = user_input[CONF_METER]
            return await self.async_step_tariff()
        coordinator = self.config_entry.runtime_data
        meters = {
            register.meter_serial: meter.place.name or meter.place.address
            for meter in coordinator.data.meters or ()
            if meter.place.utility is Utility.ELECTRICITY
            for register in meter.registers
        }
        # An earlier choice can be changed even if no invoice shows a tariff now.
        chosen = self.config_entry.options.get(CONF_TARIFFS)
        if not meters or not (coordinator.tariff_choices() or chosen):
            return self.async_abort(reason="no_tariffs")
        options = [
            SelectOptionDict(
                value=serial,
                label=", ".join(
                    part
                    for part in (place, serial, coordinator.data.tariffs.get(serial))
                    if part
                ),
            )
            for serial, place in meters.items()
        ]
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_METER): SelectSelector(
                        SelectSelectorConfig(options=options)
                    )
                }
            ),
        )

    async def async_step_tariff(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose its tariff."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        chosen = dict(self.config_entry.options.get(CONF_TARIFFS, {}))
        if user_input is not None:
            # Saving reloads, which would lose the guard against sending twice.
            if self.config_entry.runtime_data.busy():
                return self.async_abort(reason="busy")
            tariff = user_input[CONF_TARIFF]
            if tariff == AUTOMATIC:
                chosen.pop(self._serial, None)
            else:
                chosen[self._serial] = "" if tariff == NO_TARIFF else tariff
            return self.async_create_entry(
                data={**self.config_entry.options, CONF_TARIFFS: chosen}
            )
        choices = self.config_entry.runtime_data.tariff_choices()
        current = chosen.get(self._serial)
        default = AUTOMATIC if current is None else current or NO_TARIFF
        # A tariff chosen earlier stays offered, even if no invoice shows it now.
        if current and current not in choices:
            choices.append(current)
        return self.async_show_form(
            step_id="tariff",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TARIFF, default=default): SelectSelector(
                        SelectSelectorConfig(
                            options=[AUTOMATIC, NO_TARIFF, *choices],
                            translation_key="tariff",
                        )
                    )
                }
            ),
            description_placeholders={"serial": self._serial},
        )

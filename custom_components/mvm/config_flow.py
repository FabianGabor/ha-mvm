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
)
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector

from .const import CONF_REFRESH_TOKEN, DOMAIN, LOGGER

if TYPE_CHECKING:
    from collections.abc import Mapping

CONF_REDIRECT_URL = "redirect_url"
_SCHEMA = vol.Schema({vol.Required(CONF_REDIRECT_URL): TextSelector()})


class MvmConfigFlow(ConfigFlow, domain=DOMAIN):
    """Let the user log in in a browser and keep only the refresh token."""

    VERSION = 1

    def __init__(self) -> None:
        """Prepare one login attempt for the whole flow."""
        self._request = AuthorizationRequest.create()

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

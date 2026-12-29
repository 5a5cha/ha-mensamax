"""Config flow for the MensaMax Plan integration."""

from collections.abc import Mapping
from typing import Any, override

import probatio
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    MensaMaxAuthError,
    MensaMaxClient,
    MensaMaxConnectionError,
    MensaMaxResponseError,
    create_cookie_jar,
)
from .const import CONF_FACILITY, CONF_PROJECT, DOMAIN

_CREDENTIALS = {
    probatio.Required(CONF_USERNAME): TextSelector(
        TextSelectorConfig(autocomplete="username")
    ),
    probatio.Required(probatio.Secret(CONF_PASSWORD)): TextSelector(
        TextSelectorConfig(
            type=TextSelectorType.PASSWORD, autocomplete="current-password"
        )
    ),
}
REAUTH_SCHEMA = probatio.Schema(_CREDENTIALS)
ACCOUNT_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): TextSelector(),
        probatio.Required(CONF_PROJECT): TextSelector(),
        probatio.Required(CONF_FACILITY): TextSelector(),
        **_CREDENTIALS,
    }
)


class MensaMaxConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up an account or change its credentials."""

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for an account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            errors = await self._async_identify(data)
            if not errors:
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=data[CONF_USERNAME], data=data)
        return self._show_form("user", ACCOUNT_SCHEMA, user_input or {}, errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start after the portal rejected the credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for new credentials."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **_clean(user_input)}
            errors = await self._async_identify(data)
            if not errors:
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(entry, data=data)
        return self._show_form(
            "reauth_confirm", REAUTH_SCHEMA, user_input or entry.data, errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change all settings of an account."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _clean(user_input)
            errors = await self._async_identify(data)
            if not errors:
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(entry, data=data)
        return self._show_form(
            "reconfigure", ACCOUNT_SCHEMA, user_input or entry.data, errors
        )

    def _show_form(
        self,
        step_id: str,
        schema: probatio.Schema,
        values: Mapping[str, Any],
        errors: dict[str, str],
    ) -> ConfigFlowResult:
        """Show a form with all known values except the password."""
        suggested = {
            key: value for key, value in values.items() if key != CONF_PASSWORD
        }
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )

    async def _async_identify(self, data: Mapping[str, Any]) -> dict[str, str]:
        """Log in and set the unique ID. Return the errors for the form."""
        session = async_create_clientsession(
            self.hass, auto_cleanup=False, cookie_jar=create_cookie_jar()
        )
        try:
            client = MensaMaxClient(
                session,
                data[CONF_HOST],
                data[CONF_PROJECT],
                data[CONF_FACILITY],
                data[CONF_USERNAME],
                data[CONF_PASSWORD],
            )
            person_id = await client.async_get_person_id()
        except ValueError:
            return {CONF_HOST: "invalid_host"}
        except MensaMaxAuthError:
            return {"base": "invalid_auth"}
        except MensaMaxConnectionError:
            return {"base": "cannot_connect"}
        except MensaMaxResponseError:
            return {"base": "invalid_response"}
        finally:
            session.detach()
        # A person ID may exist in several projects.
        await self.async_set_unique_id(f"{data[CONF_PROJECT].lower()}_{person_id}")
        return {}


def _clean(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Return the input without the spaces that copying leaves behind."""
    return {
        key: value if key == CONF_PASSWORD else value.strip()
        for key, value in user_input.items()
    }

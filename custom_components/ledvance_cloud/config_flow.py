"""Config flow for LEDVANCE SMART+ Cloud."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    LedvanceApiError,
    LedvanceAuthError,
    LedvanceCloudClient,
    LedvanceConnectionError,
)
from .const import CONF_REGION, DEFAULT_REGION, DOMAIN, REGIONS

_LOGGER = logging.getLogger(__name__)


def _region_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=REGIONS, mode=SelectSelectorMode.DROPDOWN)
    )


class LedvanceCloudConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for LEDVANCE SMART+ Cloud."""

    VERSION = 1

    async def _async_validate(self, data: Mapping[str, Any]) -> str | None:
        """Try to log in. Returns an error key or None on success."""
        client = LedvanceCloudClient(
            async_get_clientsession(self.hass),
            data[CONF_EMAIL],
            data[CONF_PASSWORD],
            data[CONF_REGION],
        )
        try:
            await client.async_login()
        except LedvanceAuthError:
            return "invalid_auth"
        except (LedvanceConnectionError, LedvanceApiError):
            return "cannot_connect"
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error during login")
            return "unknown"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Initial step: email, password, region."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip().lower()
            user_input = {**user_input, CONF_EMAIL: email}
            await self.async_set_unique_id(email)
            self._abort_if_unique_id_configured()
            if error := await self._async_validate(user_input):
                errors["base"] = error
            else:
                return self.async_create_entry(title=email, data=user_input)

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_EMAIL, default=(user_input or {}).get(CONF_EMAIL, "")
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL)),
                vol.Required(CONF_PASSWORD): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
                vol.Required(
                    CONF_REGION,
                    default=(user_input or {}).get(CONF_REGION, DEFAULT_REGION),
                ): _region_selector(),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            if error := await self._async_validate(data):
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(entry, data=data)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            description_placeholders={CONF_EMAIL: entry.data[CONF_EMAIL]},
            errors=errors,
        )

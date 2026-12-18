"""Config flow for LEDVANCE SMART+ Cloud."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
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
from .const import (
    CONF_APPID,
    CONF_REGION,
    CONF_SESSIONID,
    DEFAULT_APPID,
    DEFAULT_REGION,
    DOMAIN,
    REGIONS,
)

_LOGGER = logging.getLogger(__name__)


def _sessionid_selector() -> TextSelector:
    return TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


class LedvanceCloudConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for LEDVANCE SMART+ Cloud."""

    VERSION = 2

    async def _async_validate(
        self, data: Mapping[str, Any]
    ) -> tuple[str | None, str | None]:
        """Check the session. Returns (error_key, unique_id)."""
        client = LedvanceCloudClient(
            async_get_clientsession(self.hass),
            data[CONF_SESSIONID].strip(),
            data.get(CONF_APPID) or DEFAULT_APPID,
            data[CONF_REGION],
        )
        try:
            families = await client.async_validate()
        except LedvanceAuthError:
            return "invalid_auth", None
        except (LedvanceConnectionError, LedvanceApiError):
            return "cannot_connect", None
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error while validating the session")
            return "unknown", None
        unique = f"{data[CONF_REGION]}_{families[0]}" if families else data[CONF_REGION]
        return None, unique

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Initial step: sessionid (+ optional appid, region)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = {
                **user_input,
                CONF_SESSIONID: user_input[CONF_SESSIONID].strip(),
                CONF_APPID: (user_input.get(CONF_APPID) or DEFAULT_APPID).strip(),
            }
            error, unique = await self._async_validate(user_input)
            if error:
                errors["base"] = error
            else:
                await self.async_set_unique_id(unique)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="LEDVANCE SMART+", data=user_input
                )

        defaults = user_input or {}
        schema = vol.Schema(
            {
                vol.Required(CONF_SESSIONID): _sessionid_selector(),
                vol.Optional(
                    CONF_APPID, default=defaults.get(CONF_APPID, DEFAULT_APPID)
                ): str,
                vol.Required(
                    CONF_REGION, default=defaults.get(CONF_REGION, DEFAULT_REGION)
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=REGIONS, mode=SelectSelectorMode.DROPDOWN
                    )
                ),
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
        """Ask for a fresh sessionid (and optionally appid / region)."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                **entry.data,
                CONF_SESSIONID: user_input[CONF_SESSIONID].strip(),
                CONF_APPID: (
                    user_input.get(CONF_APPID)
                    or entry.data.get(CONF_APPID)
                    or DEFAULT_APPID
                ).strip(),
                CONF_REGION: user_input.get(CONF_REGION, entry.data[CONF_REGION]),
            }
            error, _ = await self._async_validate(data)
            if error:
                errors["base"] = error
            else:
                return self.async_update_reload_and_abort(entry, data=data)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SESSIONID): _sessionid_selector(),
                    vol.Optional(
                        CONF_APPID,
                        default=entry.data.get(CONF_APPID, DEFAULT_APPID),
                    ): str,
                    vol.Required(
                        CONF_REGION, default=entry.data[CONF_REGION]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=REGIONS, mode=SelectSelectorMode.DROPDOWN
                        )
                    ),
                }
            ),
            errors=errors,
        )

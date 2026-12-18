"""LEDVANCE SMART+ Cloud integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import LedvanceCloudClient
from .const import CONF_APPID, CONF_REGION, CONF_SESSIONID, DEFAULT_APPID
from .coordinator import LedvanceConfigEntry, LedvanceCoordinator

PLATFORMS: list[Platform] = [Platform.LIGHT, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: LedvanceConfigEntry) -> bool:
    """Set up the integration from a config entry."""
    client = LedvanceCloudClient(
        async_get_clientsession(hass),
        entry.data[CONF_SESSIONID],
        entry.data.get(CONF_APPID) or DEFAULT_APPID,
        entry.data[CONF_REGION],
    )
    coordinator = LedvanceCoordinator(hass, entry, client)
    # Raises ConfigEntryAuthFailed / ConfigEntryNotReady as appropriate.
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LedvanceConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

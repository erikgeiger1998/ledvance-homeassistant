"""Data update coordinator for LEDVANCE SMART+ Cloud."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    LedvanceApiError,
    LedvanceAuthError,
    LedvanceCloudClient,
    LedvanceConnectionError,
    LedvanceDevice,
)
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)

type LedvanceConfigEntry = ConfigEntry[LedvanceCoordinator]


class LedvanceCoordinator(DataUpdateCoordinator[dict[str, LedvanceDevice]]):
    """Polls the cloud for all devices of the account."""

    config_entry: LedvanceConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: LedvanceConfigEntry,
        client: LedvanceCloudClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> dict[str, LedvanceDevice]:
        try:
            return await self.client.async_get_devices()
        except LedvanceAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (LedvanceConnectionError, LedvanceApiError) as err:
            raise UpdateFailed(f"Error communicating with Ledvance cloud: {err}") from err

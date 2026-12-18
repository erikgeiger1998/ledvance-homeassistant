"""Base entity for LEDVANCE SMART+ Cloud."""

from __future__ import annotations

from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import LedvanceApiError, LedvanceAuthError, LedvanceConnectionError, LedvanceDevice
from .const import DOMAIN, MANUFACTURER
from .coordinator import LedvanceCoordinator


class LedvanceEntity(CoordinatorEntity[LedvanceCoordinator]):
    """Entity bound to one cloud device_id."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator: LedvanceCoordinator, device_id: str) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = device_id
        device = coordinator.data[device_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)},
            name=device.name,
            manufacturer=MANUFACTURER,
            model="SMART+ (cloud)",
        )

    @property
    def device(self) -> LedvanceDevice | None:
        return self.coordinator.data.get(self._device_id)

    @property
    def available(self) -> bool:
        device = self.device
        return super().available and device is not None and device.online

    async def _async_command(self, commands: dict[str, Any]) -> None:
        """Send a command, then update state optimistically."""
        try:
            await self.coordinator.client.async_send_command(self._device_id, commands)
        except LedvanceAuthError as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(f"Authentication failed: {err}") from err
        except (LedvanceConnectionError, LedvanceApiError) as err:
            raise HomeAssistantError(f"Command failed: {err}") from err
        if device := self.device:
            device.apply_commands(commands)
        self.async_write_ha_state()

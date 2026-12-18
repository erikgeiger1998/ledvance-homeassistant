"""Switch platform for LEDVANCE SMART+ Cloud (plugs, relays, other non-lights)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CATEGORIES_IGNORED, CATEGORY_LIGHT
from .coordinator import LedvanceConfigEntry
from .entity import LedvanceEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create switch entities, including devices discovered later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [
            LedvanceSwitch(coordinator, dev_id)
            for dev_id, dev in coordinator.data.items()
            if dev.category != CATEGORY_LIGHT
            and dev.category not in CATEGORIES_IGNORED
            and dev_id not in known
        ]
        known.update(e.unique_id for e in new)
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class LedvanceSwitch(LedvanceEntity, SwitchEntity):
    """A Ledvance plug / relay."""

    _attr_device_class = SwitchDeviceClass.OUTLET

    @property
    def is_on(self) -> bool | None:
        return self.device.is_on if self.device else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_command({"power": True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_command({"power": False})

"""Light platform for LEDVANCE SMART+ Cloud."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CATEGORY_LIGHT, MAX_KELVIN, MIN_KELVIN
from .coordinator import LedvanceConfigEntry, LedvanceCoordinator
from .entity import LedvanceEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LedvanceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create light entities, including devices discovered later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new = [
            LedvanceLight(coordinator, dev_id)
            for dev_id, dev in coordinator.data.items()
            if dev.category == CATEGORY_LIGHT and dev_id not in known
        ]
        known.update(e.unique_id for e in new)
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class LedvanceLight(LedvanceEntity, LightEntity):
    """A Ledvance light."""

    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN

    def __init__(self, coordinator: LedvanceCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id)
        device = coordinator.data[device_id]
        modes: set[ColorMode] = set()
        if device.supports_color:
            modes.add(ColorMode.RGB)
        if device.supports_color_temp:
            modes.add(ColorMode.COLOR_TEMP)
        if not modes:
            modes.add(
                ColorMode.BRIGHTNESS if device.supports_brightness else ColorMode.ONOFF
            )
        self._attr_supported_color_modes = modes

    @property
    def is_on(self) -> bool | None:
        return self.device.is_on if self.device else None

    @property
    def color_mode(self) -> ColorMode:
        modes = self._attr_supported_color_modes
        device = self.device
        if device and ColorMode.RGB in modes and (
            device.in_color_mode or ColorMode.COLOR_TEMP not in modes
        ):
            return ColorMode.RGB
        if ColorMode.COLOR_TEMP in modes:
            return ColorMode.COLOR_TEMP
        return next(iter(modes))

    @property
    def brightness(self) -> int | None:
        return self.device.brightness if self.device else None

    @property
    def color_temp_kelvin(self) -> int | None:
        return self.device.color_temp_kelvin if self.device else None

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        return self.device.rgb_color if self.device else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        commands: dict[str, Any] = {"power": True}
        device = self.device
        if ATTR_RGB_COLOR in kwargs:
            commands["rgb_color"] = tuple(kwargs[ATTR_RGB_COLOR])
            commands["brightness"] = kwargs.get(
                ATTR_BRIGHTNESS, (device.brightness if device else None) or 255
            )
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            commands["color_temp_kelvin"] = kwargs[ATTR_COLOR_TEMP_KELVIN]
            if ATTR_BRIGHTNESS in kwargs:
                commands["brightness"] = kwargs[ATTR_BRIGHTNESS]
        elif ATTR_BRIGHTNESS in kwargs:
            commands["brightness"] = kwargs[ATTR_BRIGHTNESS]
        await self._async_command(commands)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_command({"power": False})

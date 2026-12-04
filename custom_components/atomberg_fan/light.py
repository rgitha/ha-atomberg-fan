"""The fan's LED: on and off, and on some series brightness and colour."""
from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ColorMode,
    LightEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AtombergFanConfigEntry
from .aioatombergfan import ir
from .aioatombergfan.const import (
    LIGHT_COOL,
    LIGHT_DAYLIGHT,
    LIGHT_WARM,
    MAX_BRIGHTNESS,
    MIN_BRIGHTNESS,
)
from .entity import AtombergFanEntity

PARALLEL_UPDATES = 1

# The fan's three colours on the colour-temperature slider, and where the
# slider snaps from one to the next.
KELVIN = {LIGHT_WARM: 3000, LIGHT_DAYLIGHT: 4000, LIGHT_COOL: 6500}
WARM_BELOW = 3500
COOL_ABOVE = 5250


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtombergFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([AtombergLed(entry.runtime_data)])


def snap_kelvin(kelvin: int) -> str:
    """The fan's colour nearest a slider value."""
    if kelvin < WARM_BELOW:
        return LIGHT_WARM
    if kelvin <= COOL_ABOVE:
        return LIGHT_DAYLIGHT
    return LIGHT_COOL


def to_percent(brightness: int) -> int:
    """Home Assistant's 0-255 as the fan's 10-100 percent."""
    return max(MIN_BRIGHTNESS, min(MAX_BRIGHTNESS, round(brightness * 100 / 255)))


class AtombergLed(AtombergFanEntity, LightEntity):
    """The LED: on or off, with brightness and colour where the series has them."""

    _key = "led"
    _infrared = True  # on and off
    _attr_translation_key = "led"
    _attr_min_color_temp_kelvin = KELVIN[LIGHT_WARM]
    _attr_max_color_temp_kelvin = KELVIN[LIGHT_COOL]

    def __init__(self, coordinator: Any) -> None:
        super().__init__(coordinator)
        if self._model.colour:
            mode = ColorMode.COLOR_TEMP
        elif self._model.brightness:
            mode = ColorMode.BRIGHTNESS
        else:
            mode = ColorMode.ONOFF
        self._attr_color_mode = mode
        self._attr_supported_color_modes = {mode}

    @property
    def is_on(self) -> bool | None:
        return None if self.fan_state is None else self.fan_state.led

    @property
    def brightness(self) -> int | None:
        st = self.fan_state
        if not self._model.brightness or st is None or not st.brightness:
            return None
        return round(st.brightness * 255 / 100)

    @property
    def color_temp_kelvin(self) -> int | None:
        st = self.fan_state
        if not self._model.colour or st is None or st.light_mode is None:
            return None
        return KELVIN[st.light_mode]

    async def async_turn_on(self, **kwargs: Any) -> None:
        brightness = None
        light_mode = None
        if self._model.brightness and ATTR_BRIGHTNESS in kwargs:
            brightness = to_percent(kwargs[ATTR_BRIGHTNESS])
        if self._model.colour and ATTR_COLOR_TEMP_KELVIN in kwargs:
            light_mode = snap_kelvin(kwargs[ATTR_COLOR_TEMP_KELVIN])
        if brightness is None and light_mode is None:
            await self._set_led(True)
            return
        await self._send(
            self.coordinator.fan.set_light(brightness=brightness, light_mode=light_mode)
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_led(False)

    async def _set_led(self, on: bool) -> None:
        fan = self.coordinator.fan
        await self._route(lambda: fan.set_led(on), lambda st: ir.led(on, st))

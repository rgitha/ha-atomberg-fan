"""The fan: power, speeds 1-5 and Boost, and on some series direction."""
from __future__ import annotations

import math
from typing import Any

from homeassistant.components.fan import (
    DIRECTION_FORWARD,
    DIRECTION_REVERSE,
    FanEntity,
    FanEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.percentage import (
    percentage_to_ranged_value,
    ranged_value_to_percentage,
)

from . import AtombergFanConfigEntry
from .aioatombergfan import ir
from .entity import AtombergFanEntity

PARALLEL_UPDATES = 1

SPEED_RANGE = (1, 5)
BOOST_SPEED = 6
PRESET_BOOST = "boost"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtombergFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([AtombergFan(entry.runtime_data)])


class AtombergFan(AtombergFanEntity, FanEntity):
    """Power, speed 1-5 and the Boost preset (the fan's speed 6)."""

    _key = "fan"
    _infrared = True
    _attr_name = None
    _attr_translation_key = "fan"
    _attr_speed_count = SPEED_RANGE[1]
    _attr_preset_modes = [PRESET_BOOST]
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: Any) -> None:
        super().__init__(coordinator)
        if self._model.motion_extras:
            self._attr_supported_features |= FanEntityFeature.DIRECTION

    @property
    def current_direction(self) -> str | None:
        """The direction last sent (the fan doesn't report it)."""
        reverse = self.extras.get("reverse")
        if reverse is None:
            return None
        return DIRECTION_REVERSE if reverse else DIRECTION_FORWARD

    async def async_set_direction(self, direction: str) -> None:
        await self._send(self.coordinator.fan.set_reverse(direction == DIRECTION_REVERSE))

    @property
    def is_on(self) -> bool | None:
        return None if self.fan_state is None else self.fan_state.power

    @property
    def percentage(self) -> int | None:
        st = self.fan_state
        if st is None:
            return None
        if not st.power:
            return 0
        if st.speed >= BOOST_SPEED:
            return 100
        return ranged_value_to_percentage(SPEED_RANGE, st.speed)

    @property
    def preset_mode(self) -> str | None:
        st = self.fan_state
        if st is not None and st.power and st.speed >= BOOST_SPEED:
            return PRESET_BOOST
        return None

    async def async_set_percentage(self, percentage: int) -> None:
        if percentage == 0:
            await self.async_turn_off()
            return
        speed = math.ceil(percentage_to_ranged_value(SPEED_RANGE, percentage))
        await self._set_speed(speed)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self._set_speed(BOOST_SPEED)

    async def _set_speed(self, speed: int) -> None:
        fan = self.coordinator.fan
        await self._route(lambda: fan.set_speed(speed), lambda _st: ir.speed(speed))

    async def _set_power(self, on: bool) -> None:
        fan = self.coordinator.fan
        await self._route(lambda: fan.set_power(on), lambda st: ir.power(on, st))

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
        elif percentage is not None:
            await self.async_set_percentage(percentage)
        else:
            await self._set_power(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_power(False)

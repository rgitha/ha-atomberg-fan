"""Sleep mode, and on some series Motor lock and Buzzer."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AtombergFanConfigEntry
from .aioatombergfan import ir, model
from .const import CONF_SERIES
from .entity import AtombergFanEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtombergFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    fan_model = model(entry.data.get(CONF_SERIES))
    entities: list[SwitchEntity] = [AtombergSleep(coordinator)]
    if fan_model.motion_extras:
        entities.append(AtombergExtraSwitch(coordinator, "motor_lock"))
    if fan_model.buzzer:
        entities.append(AtombergExtraSwitch(coordinator, "buzzer"))
    async_add_entities(entities)


class AtombergSleep(AtombergFanEntity, SwitchEntity):
    """Sleep mode on or off."""

    _key = "sleep"
    _infrared = True
    _attr_translation_key = "sleep"

    @property
    def is_on(self) -> bool | None:
        return None if self.fan_state is None else self.fan_state.sleep

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

    async def _set(self, on: bool) -> None:
        fan = self.coordinator.fan
        await self._route(lambda: fan.set_sleep(on), lambda st: ir.sleep(on, st))


class AtombergExtraSwitch(AtombergFanEntity, SwitchEntity):
    """An extra the fan doesn't report: shows what was last sent."""

    _attr_assumed_state = True

    def __init__(self, coordinator: Any, key: str) -> None:
        self._key = key
        self._attr_translation_key = key
        super().__init__(coordinator)

    @property
    def is_on(self) -> bool | None:
        value = self.extras.get(self._key)
        return None if value is None else bool(value)

    async def _set(self, on: bool) -> None:
        fan = self.coordinator.fan
        setter = fan.set_motor_lock if self._key == "motor_lock" else fan.set_buzzer
        await self._send(setter(on))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

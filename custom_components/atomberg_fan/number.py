"""On some series: Speed trim and Custom timer. The fan doesn't report
them, so each shows what was last sent."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AtombergFanConfigEntry
from .aioatombergfan import model
from .aioatombergfan.const import MAX_CUSTOM_TIMER, MAX_SPEED_TRIM
from .const import CONF_SERIES
from .entity import AtombergFanEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtombergFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if not model(entry.data.get(CONF_SERIES)).motion_extras:
        return
    coordinator = entry.runtime_data
    async_add_entities([AtombergSpeedTrim(coordinator), AtombergCustomTimer(coordinator)])


class _ExtraNumber(AtombergFanEntity, NumberEntity):
    _attr_assumed_state = True
    _attr_native_min_value = 0
    _attr_native_step = 1

    @property
    def native_value(self) -> float | None:
        value = self.extras.get(self._key)
        return None if value is None else float(value)  # type: ignore[arg-type]


class AtombergSpeedTrim(_ExtraNumber):
    """Fine speed trim, as a percentage."""

    _key = "speed_trim"
    _attr_translation_key = "speed_trim"
    _attr_native_max_value = MAX_SPEED_TRIM
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    async def async_set_native_value(self, value: float) -> None:
        await self._send(self.coordinator.fan.set_speed_trim(int(value)))


class AtombergCustomTimer(_ExtraNumber):
    """Off after this many minutes."""

    _key = "custom_timer"
    _attr_translation_key = "custom_timer"
    _attr_native_max_value = MAX_CUSTOM_TIMER
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX

    async def async_set_native_value(self, value: float) -> None:
        await self._send(self.coordinator.fan.set_custom_timer(int(value)))

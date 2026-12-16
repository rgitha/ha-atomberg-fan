"""The off-timer, and on some series Breeze mode."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AtombergFanConfigEntry
from .aioatombergfan import ir, model
from .const import CONF_SERIES
from .entity import AtombergFanEntity

PARALLEL_UPDATES = 1

# Option -> hours.
TIMER_OPTIONS = {"off": 0, "1h": 1, "2h": 2, "3h": 3, "6h": 6}
_HOURS_TO_OPTION = {hours: option for option, hours in TIMER_OPTIONS.items()}

# Option -> breeze mode.
BREEZE_OPTIONS = {"off": 0, "breeze_1": 1, "breeze_2": 2, "breeze_3": 3}
_MODE_TO_OPTION = {mode: option for option, mode in BREEZE_OPTIONS.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtombergFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = [
        AtombergTimer(coordinator),
    ]
    if model(entry.data.get(CONF_SERIES)).motion_extras:
        entities.append(AtombergBreezeMode(coordinator))
    async_add_entities(entities)


class AtombergTimer(AtombergFanEntity, SelectEntity):
    """Turns the fan off after 1, 2, 3 or 6 hours."""

    _key = "timer"
    _infrared = True
    _attr_translation_key = "timer"
    _attr_options = list(TIMER_OPTIONS)

    @property
    def current_option(self) -> str | None:
        if self.fan_state is None:
            return None
        return _HOURS_TO_OPTION.get(self.fan_state.timer_hours)

    async def async_select_option(self, option: str) -> None:
        hours = TIMER_OPTIONS[option]
        fan = self.coordinator.fan
        await self._route(
            lambda: fan.set_timer_hours(hours), lambda _st: ir.timer(hours)
        )


class AtombergBreezeMode(AtombergFanEntity, SelectEntity):
    """The breeze profile. The fan doesn't report it: shows what was last sent."""

    _key = "breeze_mode"
    _attr_translation_key = "breeze_mode"
    _attr_options = list(BREEZE_OPTIONS)
    _attr_assumed_state = True

    @property
    def current_option(self) -> str | None:
        mode = self.extras.get("breeze_mode")
        return None if mode is None else _MODE_TO_OPTION.get(int(mode))  # type: ignore[call-overload]

    async def async_select_option(self, option: str) -> None:
        await self._send(self.coordinator.fan.set_breeze_mode(BREEZE_OPTIONS[option]))

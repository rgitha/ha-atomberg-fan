"""The off-timer, on some series Breeze mode, and the infrared settings."""
from __future__ import annotations

from homeassistant.components.infrared import DOMAIN as INFRARED_DOMAIN, InfraredDeviceClass
from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_added_domain

from . import AtombergFanConfigEntry
from .aioatombergfan import ir, model
from .const import (
    CONF_IR_EMITTER,
    CONF_IR_RECEIVER,
    CONF_ROUTE,
    CONF_SERIES,
    DOMAIN,
    ROUTE_AUTOMATIC,
    ROUTE_INFRARED,
    ROUTES,
)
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
        AtombergInfraredDevice(coordinator, CONF_IR_EMITTER, InfraredDeviceClass.EMITTER),
        AtombergInfraredDevice(coordinator, CONF_IR_RECEIVER, InfraredDeviceClass.RECEIVER),
        AtombergRouteSetting(coordinator),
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


class _Setting(AtombergFanEntity, SelectEntity):
    """A setting saved with the fan's entry; applies at once, no reload."""

    _attr_entity_category = EntityCategory.CONFIG

    @property
    def available(self) -> bool:
        return True  # a setting, not the fan

    def _save(self, key: str, value: str | None) -> None:
        entry = self.coordinator.config_entry
        options = {k: v for k, v in entry.options.items() if k != key}
        if value is not None:
            options[key] = value
        self.hass.config_entries.async_update_entry(entry, options=options)
        self.coordinator.async_ir_settings_changed()
        self.async_write_ha_state()


NONE = "none"


class AtombergInfraredDevice(_Setting):
    """The infrared emitter or receiver to use: Home Assistant's own, listed
    by name. Saved by entity registry id, so a rename keeps it."""

    def __init__(self, coordinator, key: str, device_class: InfraredDeviceClass) -> None:  # type: ignore[no-untyped-def]
        self._key = key
        self._attr_translation_key = key
        self._device_class = device_class
        super().__init__(coordinator)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_state_added_domain(self.hass, INFRARED_DOMAIN, self._refresh)
        )
        self.async_on_remove(
            self.hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_updated)
        )

    @callback
    def _refresh(self, _event: Event | None = None) -> None:
        self.async_write_ha_state()

    @callback
    def _registry_updated(self, event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        entity_id = event.data.get("entity_id", "")
        if entity_id.startswith(f"{INFRARED_DOMAIN}."):
            self.coordinator.async_ir_settings_changed()  # a rename moves the entity id
            self.async_write_ha_state()

    def _choices(self) -> dict[str, str]:
        """Option -> entity registry id, for each emitter (or receiver)."""
        registry = er.async_get(self.hass)
        found: list[tuple[str, str, str]] = []  # name, registry id, entity id
        for entry in registry.entities.values():
            if entry.domain != INFRARED_DOMAIN:
                continue
            if (entry.device_class or entry.original_device_class) != self._device_class:
                continue
            state = self.hass.states.get(entry.entity_id)
            name = state.name if state is not None else entry.entity_id
            found.append((name, entry.id, entry.entity_id))
        names = [name for name, _, _ in found]
        return {
            (f"{name} ({entity_id})" if names.count(name) > 1 else name): entry_id
            for name, entry_id, entity_id in found
        }

    @property
    def available(self) -> bool:
        """Greyed out while Home Assistant has none to choose from (and none
        is chosen, which can always be cleared)."""
        return bool(self._choices()) or bool(self.coordinator.config_entry.options.get(self._key))

    @property
    def options(self) -> list[str]:
        return [NONE, *sorted(self._choices())]

    @property
    def current_option(self) -> str | None:
        chosen = self.coordinator.config_entry.options.get(self._key)
        if not chosen:
            return NONE
        for name, entry_id in self._choices().items():
            if entry_id == chosen:
                return name
        return None  # chosen, but not in Home Assistant now

    async def async_select_option(self, option: str) -> None:
        self._save(self._key, None if option == NONE else self._choices()[option])


class AtombergRouteSetting(_Setting):
    """Automatic (the best route available), or one fixed route. Every route
    is listed; one that isn't set up can't be chosen (an error says why)."""

    _key = "route"
    _attr_translation_key = "route"
    _attr_options = [ROUTE_AUTOMATIC, *ROUTES]

    @property
    def current_option(self) -> str | None:
        return self.coordinator.config_entry.options.get(CONF_ROUTE, ROUTE_AUTOMATIC)

    async def async_select_option(self, option: str) -> None:
        options = self.coordinator.config_entry.options
        if option == ROUTE_INFRARED and not options.get(CONF_IR_EMITTER):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="no_infrared_emitter"
            )
        self._save(CONF_ROUTE, None if option == ROUTE_AUTOMATIC else option)

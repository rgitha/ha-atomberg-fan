"""Diagnostic binary sensors: connection status, Wi-Fi configured (best guess)
and the Bluetooth link."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AtombergFanConfigEntry
from .const import ROUTE_BLUETOOTH
from .entity import AtombergFanEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtombergFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            AtombergConnectionStatus(coordinator),
            AtombergWifiConfigured(coordinator),
            AtombergLink(coordinator),
        ]
    )


class AtombergConnectionStatus(AtombergFanEntity, BinarySensorEntity):
    """OK / Unreachable, for the route in use. Unreachable only on real
    trouble: the last exchange failed, or the route doesn't hear the fan
    (Infrared: the emitter isn't usable). Connect-on-demand closes the link
    after every exchange, so the link itself says nothing about the fan."""

    _key = "connection_status"
    _attr_translation_key = "connection_status"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return True  # it reports the fan not being heard too

    @property
    def is_on(self) -> bool:
        return self.coordinator.reachable


class AtombergWifiConfigured(AtombergFanEntity, BinarySensorEntity):
    """Field 17 of the state string: went from 0 to 1 after Wi-Fi credentials were written."""

    _key = "wifi_configured"
    _attr_translation_key = "wifi_configured"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        # Unknown until the first read; unavailable on models that don't report it.
        details = self.coordinator.fan.details
        return super().available and (details is None or details.wifi_configured is not None)

    @property
    def is_on(self) -> bool | None:
        details = self.coordinator.fan.details
        return None if details is None else details.wifi_configured


class AtombergLink(AtombergFanEntity, BinarySensorEntity):
    """Whether the Bluetooth link is open: Active or Idle. Only while
    Bluetooth is the route in use."""

    _key = "connection_link"
    _attr_translation_key = "connection_link"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    @property
    def available(self) -> bool:
        return self.coordinator.route == ROUTE_BLUETOOTH

    @property
    def is_on(self) -> bool:
        return self.coordinator.fan.connected

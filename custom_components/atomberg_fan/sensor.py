"""Diagnostic sensors: the route in use, signal strength, how recently
the fan reported, the subscriptions switched on, and the extra fields of its
state string (best-guess names, not yet confirmed)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components import bluetooth
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    REVOLUTIONS_PER_MINUTE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AtombergFanConfigEntry
from .aioatombergfan import FanDetails
from .const import ROUTE_BLUETOOTH, ROUTES, UPDATED_LAST_JUST_NOW, UPDATED_LAST_OLDEST, UPDATED_LAST_STEPS
from .coordinator import AtombergFanCoordinator
from .entity import AtombergFanEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class DetailDescription(SensorEntityDescription):
    value: Callable[[FanDetails], float | int | None]


DETAILS: tuple[DetailDescription, ...] = (
    DetailDescription(
        key="motor_speed",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        translation_key="motor_speed",
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda d: d.rpm,
    ),
    DetailDescription(
        key="voltage",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda d: d.voltage,
    ),
    DetailDescription(
        key="current",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda d: d.current,
    ),
    DetailDescription(
        key="board_temperature",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        translation_key="board_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda d: d.board_temp,
    ),
    DetailDescription(
        key="runtime",
        translation_key="runtime",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=0,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda d: d.runtime_s,
    ),
    DetailDescription(
        key="restarts",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        translation_key="restarts",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value=lambda d: d.restarts,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AtombergFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [
            AtombergRouteInUse(coordinator),
            AtombergSignal(coordinator),
            AtombergUpdatedLast(coordinator),
            AtombergSubscriptions(coordinator),
            *(AtombergDetail(coordinator, description) for description in DETAILS),
        ]
    )


class AtombergRouteInUse(AtombergFanEntity, SensorEntity):
    """The chosen route, whether or not the fan is reachable on it (that's
    Connection status)."""

    _key = "route_in_use"
    _attr_translation_key = "route"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(ROUTES)
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str:
        return self.coordinator.route


class AtombergSignal(AtombergFanEntity, SensorEntity):
    """Signal strength of the fan's last advertisement."""

    _key = "signal_strength"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return self.coordinator.route == ROUTE_BLUETOOTH and self.coordinator.route_available

    @property
    def native_value(self) -> int | None:
        info = bluetooth.async_last_service_info(
            self.hass, self.coordinator.fan.address, connectable=True
        )
        return None if info is None else info.rssi


class AtombergUpdatedLast(AtombergFanEntity, SensorEntity):
    """How recently the fan's full state was read, in steps: it changes only
    when the age crosses a step (checked at each read check) or a read
    succeeds after one, so it adds no Activity entry at every read. The exact
    time is the Fan status updated attribute."""

    _key = "updated_last"
    _attr_translation_key = "updated_last"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [UPDATED_LAST_JUST_NOW] + [value for _limit, value in UPDATED_LAST_STEPS] + [UPDATED_LAST_OLDEST]
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> str | None:
        return self.coordinator.updated_last

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        last = self.coordinator.last_update
        return {"fan_status_updated": last.isoformat() if last else None}


class AtombergSubscriptions(AtombergFanEntity, SensorEntity):
    """The subscriptions (CCCDs) switched on for the link, read at each full
    read: None when all are off. For debugging the fan's lock-ups, which
    follow subscriptions left on when a link ends."""

    _key = "subscriptions"
    _attr_translation_key = "subscriptions"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    @property
    def available(self) -> bool:
        return self.coordinator.route == ROUTE_BLUETOOTH and self.coordinator.route_available

    @property
    def native_value(self) -> str | None:
        on = self.coordinator.fan.subscriptions
        if on is None:
            return None
        return ", ".join(on) if on else "None"


class AtombergDetail(AtombergFanEntity, SensorEntity):
    """One extra field of the fan's state string. Diagnostic, except Runtime
    (with the sensors)."""

    entity_description: DetailDescription

    def __init__(
        self, coordinator: AtombergFanCoordinator, description: DetailDescription
    ) -> None:
        self._key = description.key
        self.entity_description = description
        super().__init__(coordinator)

    @property
    def native_value(self) -> float | int | None:
        details = self.coordinator.fan.details
        return None if details is None else self.entity_description.value(details)

"""Base entity and command handling for Atomberg fans."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
import logging

from .aioatombergfan import AtombergError, CommandNotConfirmed, DeviceBusy, FanState, Model, model
from bleak.exc import BleakError

from homeassistant.components.bluetooth.passive_update_coordinator import (
    PassiveBluetoothCoordinatorEntity,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import (
    CONNECTION_BLUETOOTH,
    CONNECTION_NETWORK_MAC,
    DeviceInfo,
)

from .aioatombergfan.wifi import format_device_id
from .const import CONF_DEVICE_ID, CONF_SERIES, DOMAIN, ROUTE_INFRARED
from .coordinator import AtombergFanCoordinator
from .ir_route import IrUnavailable

_LOGGER = logging.getLogger(__name__)


class AtombergFanEntity(PassiveBluetoothCoordinatorEntity[AtombergFanCoordinator]):  # type: ignore[type-var]
    """An entity of one fan, on whichever route it uses. Available while the
    route in use hears the fan; values not read yet show as unknown."""

    _attr_has_entity_name = True
    _key: str
    _infrared = False  # also works over infrared

    def __init__(self, coordinator: AtombergFanCoordinator) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        address: str | None = entry.data.get(CONF_ADDRESS)
        device_id: str | None = entry.data.get(CONF_DEVICE_ID)
        series: str | None = entry.data.get(CONF_SERIES)
        self._model: Model = model(series)
        self._attr_unique_id = f"{device_id or address}_{self._key}"
        connections: set[tuple[str, str]] = set()
        if address:
            connections.add((CONNECTION_BLUETOOTH, address))
        if device_id:
            connections.add((CONNECTION_NETWORK_MAC, format_device_id(device_id).lower()))
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device_id)} if device_id else set(),
            connections=connections,
            manufacturer="Atomberg",
            model=self._model.name,
            model_id=series,
            name=entry.title,
        )

    @property
    def fan_state(self) -> FanState | None:
        return self.coordinator.state

    @property
    def extras(self) -> dict[str, object]:
        """Extras last sent (the fan doesn't report them)."""
        return self.coordinator.fan.extras

    @property
    def available(self) -> bool:
        """While the route in use hears the fan; with Infrared, only for
        controls that work over it, while the emitter is usable."""
        coordinator = self.coordinator
        if coordinator.route == ROUTE_INFRARED and not self._infrared:
            return False
        return coordinator.route_available

    async def _route(
        self,
        command: Callable[[], Awaitable[object]],
        infrared: Callable[[FanState | None], list[str]] | None = None,
    ) -> None:
        """A command that can go by infrared too: by the route in use."""
        await self._send(self.coordinator.async_command(command, infrared))

    async def _send(self, command: Awaitable[object]) -> None:
        """Run a command or a read someone asked for. A command returns once
        it is acknowledged; the library reads the state back in the
        background. Failures show as a translated error (a toast)."""
        try:
            await command
        except DeviceBusy as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="device_busy"
            ) from err
        except CommandNotConfirmed as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_not_confirmed"
            ) from err
        except (AtombergError, BleakError, TimeoutError, IrUnavailable) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cannot_connect"
            ) from err

    async def async_update(self) -> None:
        """update_entity: read the fan now (sharing a read in progress).
        Home Assistant only logs a failure, so it is logged here briefly."""
        if not self.coordinator.reads_used:
            _LOGGER.warning(
                "Could not update %s: the route is Infrared, which can't read the fan",
                self.coordinator.fan.address,
            )
            return
        try:
            await self.coordinator.async_user_read()
        except (AtombergError, BleakError, TimeoutError) as err:
            _LOGGER.warning("Could not update %s: %s", self.coordinator.fan.address, err)

"""When to read the fan, and its entities' updates.

Each fan uses one route, chosen in Configure: Bluetooth, Wi-Fi or Infrared.
The coordinator holds the route list (one entry for now, so a preferred route
and a fallback can be added later) and runs the route in use: commands,
background reads and, for Bluetooth, the Stay connected link. With Wi-Fi or
Infrared, no Bluetooth link is opened.

``BluetoothFanCoordinator`` serves the Bluetooth route (Home Assistant's
Bluetooth coordinator: advertisements, being heard). ``LocalFanCoordinator``
serves Wi-Fi (the fan's broadcasts) and Infrared (the emitter).

The fan is read about once a minute while it is heard: every
``CHECK_INTERVAL`` seconds, a read is started when the last successful read
(from any source) and the last background attempt are older than
``STALE_AFTER``. A fan heard again after it was gone is read straight away.
After failed background reads in a row, the next waits
``FAILED_READ_BACKOFF`` (2, 3, then 5 minutes); any successful exchange (a
read, a command, Update status) resets it.

Over Bluetooth, changes the fan reports while the link is open (commands, the
remote) update the entities straight away; with Stay connected the link
stays open, so every change shows at once. Over Wi-Fi, every state broadcast
updates the entities straight away, and counts as a full read at most once a
minute, so the minute read only goes out when broadcasts don't carry the
state. Over Infrared, presses are assumed to work and a receiver's presses
update the controls; the fan isn't read. The last known state is saved per
fan whenever it changes, so Infrared starts from it after a reload or a
restart.

Background reads run one at a time across all fans (``_BACKGROUND_READS``),
so fans that fall due together don't all connect at once through one proxy.
Commands, Update status and Identify never wait for it.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from bluetooth_data_tools import monotonic_time_coarse

from .aioatombergfan import AtombergFan, AtombergWifiFan, FanState

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.active_update_coordinator import (
    ActiveBluetoothDataUpdateCoordinator,
)
from homeassistant.core import CALLBACK_TYPE, CoreState, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import (
    CHECK_INTERVAL,
    CONF_IR_EMITTER,
    CONF_IR_RECEIVER,
    DOMAIN,
    FAILED_READ_BACKOFF,
    JUST_NOW_FOR,
    ROUTE_INFRARED,
    ROUTE_WIFI,
    STALE_AFTER,
    UPDATED_LAST_JUST_NOW,
    UPDATED_LAST_OLDEST,
    UPDATED_LAST_STEPS,
    entry_route,
)
from .ir_route import IrRoute, IrUnavailable
from . import saved_state

if TYPE_CHECKING:
    from . import AtombergFanConfigEntry

_LOGGER = logging.getLogger(__name__)

# One background read at a time, across all fans.
_BACKGROUND_READS: HassKey[asyncio.Lock] = HassKey(f"{DOMAIN}_background_reads")

FanController = AtombergFan | AtombergWifiFan


class AtombergFanCoordinator:
    """What every route shares: the route list, commands, reads, Updated
    last and the entities' updates. Subclasses say whether the route in use
    hears the fan, and how a read is started."""

    hass: HomeAssistant
    config_entry: AtombergFanConfigEntry
    fan: FanController
    _last_poll: float | None

    def _setup_common(self, entry: AtombergFanConfigEntry, fan: FanController) -> None:
        self.config_entry = entry
        self.fan = fan
        # The routes to use, best first: one for now.
        self.routes: list[str] = [entry_route(entry.options, entry.data)]
        self.last_update: datetime | None = None  # the last full read (Updated last)
        self._last_full_read: float | None = None  # fan.last_read when last_update was set
        self._unsubs: list[CALLBACK_TYPE] = []
        self._stopped = False
        self._failed_reads = 0  # background reads failed in a row
        self._read_when_heard = False  # it was gone: read as soon as it's heard again
        self._updated_last_shown: str | None = None  # Updated last, as entities last saw it
        self._user_read = False  # a read the user asked for is in progress
        self._just_read: datetime | None = None  # last_update of the last such read
        self.ir = IrRoute(self.hass, fan, self.async_update_listeners)
        self.saved = saved_state.async_get(self.hass, entry.entry_id)

    # ------------------------------------------------------------- routes
    @property
    def route(self) -> str:
        """The route in use: the first in the list."""
        return self.routes[0]

    @property
    def reads_used(self) -> bool:
        """The route reads the fan (Bluetooth and Wi-Fi; not Infrared)."""
        return self.route != ROUTE_INFRARED

    @property
    def route_available(self) -> bool:
        """The route in use hears the fan (Infrared: the emitter is usable)."""
        raise NotImplementedError

    @property
    def reachable(self) -> bool:
        """Connection status: False when the route in use doesn't hear the
        fan or the last exchange with it failed (Infrared: the emitter)."""
        if self.route == ROUTE_INFRARED:
            return self.route_available
        return self.route_available and self.fan.exchange_ok is not False

    @property
    def state(self) -> FanState | None:
        return self.fan.state

    async def async_command(
        self,
        command: Callable[[], Awaitable[object]],
        infrared: Callable[[FanState | None], list[str]] | None = None,
    ) -> None:
        """Send a command by the route in use. ``infrared`` gives the buttons
        to press; None if the command has no infrared code."""
        if self.route == ROUTE_INFRARED:
            if infrared is None:
                raise IrUnavailable("the command has no infrared code")
            await self.ir.async_press(infrared(self.fan.state))
        else:
            await command()
        _LOGGER.debug("%s: command sent by %s", self.fan.address, self.route)

    # ------------------------------------------------------------- start
    def _common_unsubs(self) -> list[CALLBACK_TYPE]:
        options = self.config_entry.options
        if self.route == ROUTE_INFRARED:
            self.ir.async_set(options.get(CONF_IR_EMITTER), options.get(CONF_IR_RECEIVER))
        return [
            self.fan.add_callback(self._on_state),
            self.fan.add_command_callback(self._on_command),
            self.fan.add_link_callback(self._on_link),
            self.fan.add_exchange_callback(self._on_exchange),
            self.fan.add_subscriptions_callback(self.async_update_listeners),
            async_track_time_interval(
                self.hass, self._async_check, timedelta(seconds=CHECK_INTERVAL)
            ),
            self.ir.async_stop,
        ]

    @callback
    def async_stop_reads(self) -> None:
        """Stop reading the fan (before unloading). Safe to call twice."""
        self._stopped = True
        unsubs, self._unsubs = self._unsubs, []
        for unsub in unsubs:
            unsub()

    # ------------------------------------------------------- fan's reports
    @callback
    def _on_state(self, _state: FanState) -> None:
        """The fan reported its state. Updated last follows full reads only
        (a background read, Update status, Identify, a Wi-Fi state broadcast
        at most once a minute): a command's confirmation over Bluetooth
        reports just the controls, not the extra details."""
        if self.fan.last_read is not None and self.fan.last_read != self._last_full_read:
            self._last_full_read = self.fan.last_read
            self.last_update = dt_util.utcnow()
            self._just_read = self.last_update if self._user_read else None
            self._updated_last_shown = self.updated_last  # written just below
        self.saved.async_save(self.fan.state)
        self.async_update_listeners()

    @callback
    def _on_command(self, _fields: dict[str, object]) -> None:
        """A command was acknowledged (or, over Infrared, sent or heard from
        the remote): its controls show it. Not a report from the fan, so
        Updated last stays as it is."""
        self.saved.async_save(self.fan.state)
        self.async_update_listeners()

    @callback
    def _on_exchange(self, ok: bool) -> None:
        if ok:
            self._failed_reads = 0  # reachable again: no back-off
        self.async_update_listeners()

    @callback
    def _on_link(self, up: bool) -> None:
        self.async_update_listeners()
        if not up:
            self._async_check()  # Stay connected: reconnect after a drop

    # --------------------------------------------------------------- reads
    def _is_due(self) -> bool:
        if self._stopped or self.hass.state is not CoreState.running:
            return False
        if not self.reads_used:  # Infrared: nothing to read
            return False
        if not self.route_available:  # not heard
            return False
        if self._read_when_heard:
            return True  # heard again after being gone: it may have changed meanwhile
        if self.fan.persistent and not self.fan.connected and not self._failed_reads:
            return True  # the link dropped, and the last background read didn't fail
        # Due a minute after the last successful full read or the last
        # background attempt, whichever is later. After failed attempts in a
        # row, longer: FAILED_READ_BACKOFF.
        times = [t for t in (self.fan.last_read, self._last_poll) if t is not None]
        if not times:
            return True
        wait = STALE_AFTER
        if self._failed_reads:
            wait = FAILED_READ_BACKOFF[min(self._failed_reads, len(FAILED_READ_BACKOFF)) - 1]
        return monotonic_time_coarse() - max(times) >= wait

    async def async_user_read(self) -> None:
        """A full read the user asked for: Updated last shows Just now after
        it, for JUST_NOW_FOR seconds. Errors go to the caller."""
        self._user_read = True
        try:
            await self.fan.async_refresh(user=True)
        finally:
            self._user_read = False

    @property
    def updated_last(self) -> str | None:
        """Updated last: how old the last full read is, in steps
        (UPDATED_LAST_STEPS); None before the first one."""
        if self.last_update is None:
            return None
        age = (dt_util.utcnow() - self.last_update).total_seconds()
        if self._just_read is self.last_update and age <= JUST_NOW_FOR:
            return UPDATED_LAST_JUST_NOW
        for limit, value in UPDATED_LAST_STEPS:
            if age <= limit:
                return value
        return UPDATED_LAST_OLDEST

    @callback
    def _check_updated_last(self) -> None:
        if (value := self.updated_last) != self._updated_last_shown:
            self._updated_last_shown = value
            self.async_update_listeners()

    @callback
    def _async_check(self, _now: datetime | None = None) -> None:
        raise NotImplementedError

    async def _background_read(self) -> None:
        """One background read, one at a time across all fans."""
        lock = self.hass.data.setdefault(_BACKGROUND_READS, asyncio.Lock())
        async with lock:
            if not self._is_due():
                return  # read meanwhile (Update status), or stopped
            self._read_when_heard = False  # one attempt; after that, the usual timing
            try:
                await self.fan.async_refresh()
            except Exception:  # noqa: BLE001 - logged by the device code
                self._failed_reads += 1
                wait = FAILED_READ_BACKOFF[min(self._failed_reads, len(FAILED_READ_BACKOFF)) - 1]
                _LOGGER.debug(
                    "%s: background read failed (%d in a row); next one in %g s",
                    self.fan.address, self._failed_reads, wait,
                )

    def async_update_listeners(self) -> None:
        raise NotImplementedError


class BluetoothFanCoordinator(AtombergFanCoordinator, ActiveBluetoothDataUpdateCoordinator[None]):
    """The Bluetooth route: Home Assistant's Bluetooth coordinator says
    whether the fan is heard."""

    def __init__(
        self, hass: HomeAssistant, entry: AtombergFanConfigEntry, fan: AtombergFan
    ) -> None:
        ActiveBluetoothDataUpdateCoordinator.__init__(
            self,
            hass,
            _LOGGER,
            address=fan.address,
            mode=bluetooth.BluetoothScanningMode.PASSIVE,
            needs_poll_method=self._needs_poll,
            poll_method=self._poll,
            connectable=True,
        )
        self._setup_common(entry, fan)

    @property
    def route_available(self) -> bool:
        return self._available

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Follow advertisements, the fan's own reports, and the read timer."""
        self._unsubs = [ActiveBluetoothDataUpdateCoordinator.async_start(self), *self._common_unsubs()]
        return self.async_stop_reads

    @callback
    def async_stop_reads(self) -> None:
        super().async_stop_reads()
        self._debounced_poll.async_cancel()

    def async_update_listeners(self) -> None:
        ActiveBluetoothDataUpdateCoordinator.async_update_listeners(self)

    @callback
    def _async_check(self, _now: datetime | None = None) -> None:
        """Update Updated last when its step has changed, then start a read if
        one is due, through the latest adapter or proxy."""
        self._check_updated_last()
        if not self._is_due():
            return
        info = bluetooth.async_last_service_info(self.hass, self.address, connectable=True)
        if info is None:
            return
        self.fan.set_ble_device(info.device)  # type: ignore[union-attr]
        self._last_service_info = info
        _LOGGER.debug("%s: a read is due", self.address)
        self._debounced_poll.async_schedule_call()

    @callback
    def _async_handle_bluetooth_event(
        self,
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        # Not the base class's: it writes every entity on every advertisement
        # (several a second). Entities follow the fan's state reports, and
        # being heard again after a gap.
        self.fan.set_ble_device(service_info.device)  # type: ignore[union-attr]
        self._last_service_info = service_info
        if not self._available:
            _LOGGER.info("%s is heard again; its entities are available", self.address)
            self._available = True
            self.async_update_listeners()
        if self.needs_poll(service_info):
            self._debounced_poll.async_schedule_call()

    @callback
    def _async_handle_unavailable(
        self, service_info: bluetooth.BluetoothServiceInfoBleak
    ) -> None:
        _LOGGER.info("%s is no longer heard; its entities are unavailable", self.address)
        self._read_when_heard = True
        ActiveBluetoothDataUpdateCoordinator._async_handle_unavailable(self, service_info)

    def _needs_poll(
        self,
        _service_info: bluetooth.BluetoothServiceInfoBleak,
        _seconds_since_last_poll: float | None,
    ) -> bool:
        return self._is_due()

    async def _poll(self, _service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
        await self._background_read()


class LocalFanCoordinator(AtombergFanCoordinator):
    """The Wi-Fi route (the fan's broadcasts say it's heard) and the
    Infrared route (the emitter's availability)."""

    def __init__(
        self, hass: HomeAssistant, entry: AtombergFanConfigEntry, fan: AtombergWifiFan
    ) -> None:
        self.hass = hass
        self._listeners: dict[CALLBACK_TYPE, tuple[CALLBACK_TYPE, Any]] = {}
        self._last_poll = None
        self._read_task: asyncio.Task[None] | None = None
        self._heard_shown = False  # Wi-Fi: heard, as entities last saw it
        self._setup_common(entry, fan)

    @property
    def address(self) -> str:
        return self.fan.address

    @property
    def available(self) -> bool:
        return self.route_available

    @property
    def route_available(self) -> bool:
        if self.route == ROUTE_WIFI:
            return self.fan.heard  # type: ignore[union-attr]
        if self.route == ROUTE_INFRARED:
            return self.ir.available
        return False

    @callback
    def async_add_listener(
        self, update_callback: CALLBACK_TYPE, context: Any = None
    ) -> Callable[[], None]:
        def remove() -> None:
            self._listeners.pop(remove)

        self._listeners[remove] = (update_callback, context)
        return remove

    @callback
    def async_update_listeners(self) -> None:
        for update_callback, _context in list(self._listeners.values()):
            update_callback()

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        self._unsubs = self._common_unsubs()
        if self.route == ROUTE_WIFI:
            fan: AtombergWifiFan = self.fan  # type: ignore[assignment]
            self._unsubs.append(fan.add_heard_callback(self._on_heard))
            fan.start()
            self._unsubs.append(fan.stop)
        self.async_update_listeners()  # the entities were added before the route was set
        return self.async_stop_reads

    @callback
    def async_stop_reads(self) -> None:
        super().async_stop_reads()
        if self._read_task is not None:
            self._read_task.cancel()
            self._read_task = None

    @callback
    def _on_heard(self) -> None:
        """Heard on the network after not being heard."""
        if not self._heard_shown:
            self._heard_shown = True
            _LOGGER.info("%s is heard again on the network; its entities are available",
                         self.fan.address)
            self.async_update_listeners()
        self._start_read_if_due()

    @callback
    def _async_check(self, _now: datetime | None = None) -> None:
        """Every CHECK_INTERVAL: Updated last, being heard, and a read if due."""
        self._check_updated_last()
        if self.route == ROUTE_WIFI:
            heard = self.route_available
            if heard != self._heard_shown:
                self._heard_shown = heard
                if not heard:
                    _LOGGER.info("%s is no longer heard on the network; its entities are "
                                 "unavailable", self.fan.address)
                    self._read_when_heard = True
                self.async_update_listeners()
        self._start_read_if_due()

    @callback
    def _start_read_if_due(self) -> None:
        if self._read_task is not None and not self._read_task.done():
            return
        if not self._is_due():
            return
        self._last_poll = monotonic_time_coarse()
        self._read_task = self.config_entry.async_create_background_task(
            self.hass, self._background_read(), "atomberg_fan background read"
        )

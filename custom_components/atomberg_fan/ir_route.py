"""The infrared route: an emitter to send the remote's codes, and a receiver
whose presses update the controls.

Infrared is one-way: a press is assumed to work, so the controls show it
straight away. The receiver hears the remote (and possibly our own presses,
which are ignored for ``IR_ECHO_WINDOW``). While the Bluetooth link is open
and the fan's reports arrive, those are used instead.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging

from infrared_protocols.commands.nec import NECCommand

from .aioatombergfan import AtombergFan, AtombergWifiFan, ir

from homeassistant.components.infrared import (
    InfraredReceivedSignal,
    async_send_command,
    async_subscribe_receiver,
)
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from .const import IR_ECHO_WINDOW, IR_PRESS_GAP

_LOGGER = logging.getLogger(__name__)


class IrUnavailable(HomeAssistantError):
    """Nothing was sent: no emitter, or it's unavailable."""


class IrRoute:
    """One fan's infrared emitter and receiver."""

    def __init__(
        self,
        hass: HomeAssistant,
        fan: AtombergFan | AtombergWifiFan,
        on_change: Callable[[], None],
    ) -> None:
        self.hass = hass
        self.fan = fan
        self._on_change = on_change  # emitter availability changed
        self.emitter: str | None = None  # entity id
        self.receiver: str | None = None  # entity id
        self._unsubs: list[CALLBACK_TYPE] = []
        self._receiving: CALLBACK_TYPE | None = None
        self._sent: list[tuple[str, float]] = []  # our presses, for echoes
        self._lock = asyncio.Lock()  # one change's presses at a time

    @callback
    def async_set(self, emitter_id: str | None, receiver_id: str | None) -> None:
        """Use these emitter and receiver (entity registry ids, or None)."""
        self.async_stop()
        registry = er.async_get(self.hass)
        self.emitter = _entity_id(registry, emitter_id)
        self.receiver = _entity_id(registry, receiver_id)
        tracked = [e for e in (self.emitter, self.receiver) if e]
        if tracked:
            self._unsubs.append(
                async_track_state_change_event(self.hass, tracked, self._on_state)
            )
        self._update_receiving()

    @callback
    def async_stop(self) -> None:
        unsubs, self._unsubs = self._unsubs, []
        for unsub in unsubs:
            unsub()
        self._stop_receiving()

    @property
    def available(self) -> bool:
        return _usable(self.hass, self.emitter)

    @callback
    def _on_state(self, _event: object) -> None:
        self._update_receiving()
        self._on_change()

    # ------------------------------------------------------------- sending
    async def async_press(self, buttons: list[str]) -> None:
        """Press these buttons, updating the controls after each. Raises
        IrUnavailable if nothing was sent."""
        if not self.available:
            raise IrUnavailable("no infrared emitter is available")
        async with self._lock:
            for index, button in enumerate(buttons):
                if index:
                    await asyncio.sleep(IR_PRESS_GAP)
                code = ir.CODES[button]
                if code is None:
                    raise HomeAssistantError(f"no infrared code for {button}")
                assert self.emitter is not None
                command = NECCommand(
                    address=ir.ADDRESS, command=code, modulation=ir.CARRIER_HZ
                )
                _LOGGER.debug("%s >> infrared %s", self.fan.address, button)
                try:
                    await async_send_command(self.hass, self.emitter, command)
                except HomeAssistantError as err:
                    if index == 0:
                        raise IrUnavailable(str(err)) from err
                    raise
                self._sent.append((button, self.hass.loop.time()))
                previous = buttons[index - 1] if index else None
                self.fan.apply_fields(ir.changes(button, self.fan.state, previous))

    # ----------------------------------------------------------- receiving
    @callback
    def _update_receiving(self) -> None:
        if _usable(self.hass, self.receiver):
            if self._receiving is None:
                assert self.receiver is not None
                try:
                    self._receiving = async_subscribe_receiver(
                        self.hass, self.receiver, self._on_signal
                    )
                except HomeAssistantError as err:
                    _LOGGER.debug("%s: receiver not ready: %s", self.fan.address, err)
        else:
            self._stop_receiving()

    @callback
    def _stop_receiving(self) -> None:
        if self._receiving is not None:
            self._receiving()
            self._receiving = None

    @callback
    def _on_signal(self, signal: InfraredReceivedSignal) -> None:
        command = NECCommand.from_raw_timings(list(signal.timings))
        if command is None:
            return
        button = ir.button_for(command.address, command.command)
        if button is None:
            return
        now = self.hass.loop.time()
        self._sent = [(b, t) for b, t in self._sent if now - t < IR_ECHO_WINDOW]
        for sent in self._sent:
            if sent[0] == button:
                self._sent.remove(sent)
                _LOGGER.debug("%s: heard our own infrared %s", self.fan.address, button)
                return
        if self.fan.reports_changes:
            return  # the fan reports the change itself
        _LOGGER.debug("%s: the remote pressed %s", self.fan.address, button)
        self.fan.apply_fields(ir.changes(button, self.fan.state))


def _entity_id(registry: er.EntityRegistry, entry_id: str | None) -> str | None:
    if not entry_id:
        return None
    entry = registry.async_get(entry_id)
    return entry.entity_id if entry is not None else None


def _usable(hass: HomeAssistant, entity_id: str | None) -> bool:
    if entity_id is None:
        return False
    state = hass.states.get(entity_id)
    return state is not None and state.state != STATE_UNAVAILABLE

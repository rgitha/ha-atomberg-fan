"""The fan's last known state, saved per fan so the Infrared route (which
can't read the fan) starts from it after a reload or a restart."""
from __future__ import annotations

from dataclasses import asdict, fields
from typing import Any

from .aioatombergfan import FanState

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

_STORES: HassKey[dict[str, SavedState]] = HassKey(f"{DOMAIN}_saved_state")
_FIELDS = {f.name for f in fields(FanState)}


class SavedState:
    """One fan's saved state. One instance per fan for the whole run, so a
    save still being written is what the next setup loads."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry_id}.state")
        self._saved: dict[str, Any] | None = None

    async def async_load(self) -> FanState | None:
        data = await self._store.async_load()
        if not data:
            return None
        self._saved = data
        try:
            return FanState(**{k: v for k, v in data.items() if k in _FIELDS})
        except TypeError:
            return None  # saved by a version with other fields

    @callback
    def async_save(self, state: FanState | None) -> None:
        """Save the state if it changed."""
        if state is None:
            return
        data = asdict(state)
        if data == self._saved:
            return
        self._saved = data
        self._hass.async_create_task(self._store.async_save(data), eager_start=True)

    async def async_remove(self) -> None:
        await self._store.async_remove()


def async_get(hass: HomeAssistant, entry_id: str) -> SavedState:
    stores = hass.data.setdefault(_STORES, {})
    if entry_id not in stores:
        stores[entry_id] = SavedState(hass, entry_id)
    return stores[entry_id]


async def async_remove(hass: HomeAssistant, entry_id: str) -> None:
    """The fan was deleted: delete its saved state."""
    saved = hass.data.setdefault(_STORES, {}).pop(entry_id, None) or SavedState(hass, entry_id)
    await saved.async_remove()

"""The shared Wi-Fi listener, and discovery of fans heard on the network.

One listener serves every fan: it runs only while at least one fan uses the
Wi-Fi route, or while setup scans for fans. While a fan uses the Wi-Fi route,
a fan heard on the network that isn't added yet starts a discovery flow (once
per Home Assistant run), so it shows under Discovered. Setup's own scans
don't, so the fans they hear stay in the Select fan list.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging

from .aioatombergfan import WifiListener, WifiMessage, wifi

from homeassistant.config_entries import SOURCE_INTEGRATION_DISCOVERY
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import discovery_flow
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


@dataclass
class _Shared:
    listener: WifiListener | None = None
    users: int = 0
    fans: int = 0  # users that are fans on the Wi-Fi route (not setup)
    offered: set[str] = field(default_factory=set)  # device_ids already offered this run


_SHARED: HassKey[_Shared] = HassKey(f"{DOMAIN}_wifi")


def _shared(hass: HomeAssistant) -> _Shared:
    return hass.data.setdefault(_SHARED, _Shared())


async def async_acquire(hass: HomeAssistant, *, fan: bool = False) -> WifiListener:
    """The running listener, started for the first user. ``fan``: a fan on
    the Wi-Fi route, which turns on discovery while it runs."""
    shared = _shared(hass)
    if shared.listener is None:
        listener = WifiListener()
        await listener.async_start()
        listener.add_any(lambda message: _async_offer(hass, message))
        shared.listener = listener
    shared.users += 1
    shared.fans += fan
    return shared.listener


@callback
def async_release(hass: HomeAssistant, *, fan: bool = False) -> None:
    """One user less; the listener stops with the last one."""
    shared = _shared(hass)
    shared.users = max(0, shared.users - 1)
    shared.fans = max(0, shared.fans - fan)
    if shared.users == 0 and shared.listener is not None:
        shared.listener.close()
        shared.listener = None


async def async_scan(hass: HomeAssistant, seconds: float) -> dict[str, WifiMessage]:
    """Fans heard on the network within ``seconds`` (device_id -> message).
    Empty if the port can't be opened."""
    try:
        listener = await async_acquire(hass)
    except OSError as err:
        _LOGGER.debug("Couldn't listen for fans on the network: %s", err)
        return {}
    try:
        return await wifi.async_scan(listener, seconds)
    finally:
        async_release(hass)


@callback
def _async_offer(hass: HomeAssistant, message: WifiMessage) -> None:
    """A fan heard on the network: offer it under Discovered if it isn't
    added yet (the flow skips added and ignored fans)."""
    shared = _shared(hass)
    if not shared.fans or message.device_id in shared.offered:
        return
    shared.offered.add(message.device_id)
    for entry in hass.config_entries.async_entries(DOMAIN, include_ignore=True):
        if entry.unique_id == message.device_id:
            return
    discovery_flow.async_create_flow(
        hass,
        DOMAIN,
        context={"source": SOURCE_INTEGRATION_DISCOVERY},
        data={"device_id": message.device_id, "ip": message.ip, "series": message.series},
    )

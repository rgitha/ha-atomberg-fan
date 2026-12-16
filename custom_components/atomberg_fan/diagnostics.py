"""Diagnostics download: what the integration knows about one fan."""
from __future__ import annotations

from dataclasses import asdict
from time import monotonic
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from . import AtombergFanConfigEntry
from .const import CONF_DEVICE_ID, ROUTE_BLUETOOTH, ROUTE_WIFI

TO_REDACT = {CONF_ADDRESS, CONF_DEVICE_ID, "title", "ip"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AtombergFanConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    fan = coordinator.fan
    bluetooth_route = coordinator.route == ROUTE_BLUETOOTH
    info = (
        bluetooth.async_last_service_info(hass, fan.address, connectable=True)
        if bluetooth_route
        else None
    )
    wifi = None
    if coordinator.route == ROUTE_WIFI:
        last_heard = getattr(fan, "last_heard", None)
        wifi = {
            "ip": getattr(fan, "ip", None),
            "last_heard_seconds_ago": None if last_heard is None else round(monotonic() - last_heard, 1),
        }
    return {
        "entry": async_redact_data(
            {"title": entry.title, "data": dict(entry.data), "options": dict(entry.options)},
            TO_REDACT,
        ),
        "series": fan.series,
        "state": None if fan.state is None else asdict(fan.state),
        "state_bytes": None if fan.state is None else fan.state.raw.to_bytes(4, "little").hex(),
        "state_number": None if fan.state is None else fan.state.raw,
        "state_string": None if fan.details is None else fan.details.raw,
        "extras_sent": dict(fan.extras),
        "persistent": fan.persistent,
        "connected": fan.connected,
        "route": coordinator.route,
        "heard": coordinator.route_available,
        "last_update": coordinator.last_update.isoformat() if coordinator.last_update else None,
        "advertisement": None if info is None else {
            "rssi": info.rssi,
            "source": info.source,
        },
        "wifi": None if wifi is None else async_redact_data(wifi, TO_REDACT),
    }

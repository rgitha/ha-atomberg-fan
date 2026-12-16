"""Local control of Atomberg fans over Bluetooth, Wi-Fi or infrared."""
from __future__ import annotations

from bluetooth_data_tools import monotonic_time_coarse

from .aioatombergfan import AtombergFan, AtombergWifiFan, parse_advert_name
from .aioatombergfan.wifi import normalize_device_id

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_DEVICE_ID,
    CONF_PERSISTENT,
    CONF_SERIES,
    DOMAIN,
    HEARD_RECENTLY,
    ROUTE_BLUETOOTH,
    ROUTE_INFRARED,
    ROUTE_WIFI,
    entry_route,
)
from .coordinator import AtombergFanCoordinator, BluetoothFanCoordinator, LocalFanCoordinator
from . import saved_state, wifi_route

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.FAN,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

type AtombergFanConfigEntry = ConfigEntry[AtombergFanCoordinator]


@callback
def async_bluetooth_info(
    hass: HomeAssistant, device_id: str | None, address: str | None
) -> bluetooth.BluetoothServiceInfoBleak | None:
    """The fan's latest advertisement: found by the device_id in its name,
    else by its saved Bluetooth address."""
    if device_id:
        for info in bluetooth.async_discovered_service_info(hass, connectable=True):
            parsed = parse_advert_name(info.name)
            if parsed and normalize_device_id(parsed[0]) == device_id:
                return info
    if address:
        return bluetooth.async_last_service_info(hass, address, connectable=True)
    return None


async def async_setup_entry(hass: HomeAssistant, entry: AtombergFanConfigEntry) -> bool:
    """Set up a fan by the route chosen in Configure."""
    device_id = _async_device_id(hass, entry)
    route = entry_route(entry.options, entry.data)
    series: str | None = entry.data.get(CONF_SERIES)
    coordinator: AtombergFanCoordinator

    if route == ROUTE_BLUETOOTH:
        info = async_bluetooth_info(hass, device_id, entry.data.get(CONF_ADDRESS))
        address = info.address if info is not None else entry.data.get(CONF_ADDRESS)
        ble_device = (
            bluetooth.async_ble_device_from_address(hass, address, connectable=True)
            if address
            else None
        )
        if ble_device is None or not address:
            raise ConfigEntryNotReady(
                translation_domain=DOMAIN,
                translation_key="not_found",
                translation_placeholders={"address": address or entry.title},
            )
        if address != entry.data.get(CONF_ADDRESS):
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_ADDRESS: address}
            )

        def heard_recently() -> str | None:
            """The adapter or proxy that heard the fan recently, if any: a failed
            connection attempt then counts towards the "can't connect" warning."""
            last = bluetooth.async_last_service_info(hass, address, connectable=True)
            if last is None or monotonic_time_coarse() - last.time > HEARD_RECENTLY:
                return None
            scanner = bluetooth.async_scanner_by_source(hass, last.source)
            return getattr(scanner, "name", None) or last.source

        fan = AtombergFan(
            ble_device,
            series,
            persistent=entry.options.get(CONF_PERSISTENT, False),
            heard_recently=heard_recently,
        )
        coordinator = BluetoothFanCoordinator(hass, entry, fan)
    else:
        listener = None
        if route == ROUTE_WIFI:
            try:
                listener = await wifi_route.async_acquire(hass, fan=True)
            except OSError as err:  # the port is taken: try again later
                raise ConfigEntryNotReady(f"couldn't listen on the network: {err}") from err
            entry.async_on_unload(lambda: wifi_route.async_release(hass, fan=True))
        wifi_fan = AtombergWifiFan(device_id or "", series, listener=listener)
        if route == ROUTE_INFRARED:  # can't read the fan: start from the last known state
            wifi_fan.state = await saved_state.async_get(hass, entry.entry_id).async_load()
        coordinator = LocalFanCoordinator(hass, entry, wifi_fan)
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    entry.async_on_unload(coordinator.async_start())
    return True


@callback
def _async_device_id(hass: HomeAssistant, entry: AtombergFanConfigEntry) -> str | None:
    """The fan's device_id (its Wi-Fi MAC address, also in its Bluetooth
    name). A fan added by its Bluetooth address switches its ID, and its
    entities', to the device_id; entity IDs stay as they are."""
    device_id = entry.data.get(CONF_DEVICE_ID)
    if not device_id:
        info = async_bluetooth_info(hass, None, entry.data.get(CONF_ADDRESS))
        parsed = parse_advert_name(info.name) if info is not None else None
        device_id = parsed[0] if parsed else None
    if not device_id:
        return None
    device_id = normalize_device_id(device_id)
    if entry.unique_id != device_id or entry.data.get(CONF_DEVICE_ID) != device_id:
        if address := entry.data.get(CONF_ADDRESS):
            old_prefix = f"{address}_"
            registry = er.async_get(hass)
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
                if entity.unique_id.startswith(old_prefix):
                    registry.async_update_entity(
                        entity.entity_id,
                        new_unique_id=f"{device_id}_{entity.unique_id[len(old_prefix):]}",
                    )
        hass.config_entries.async_update_entry(
            entry, unique_id=device_id, data={**entry.data, CONF_DEVICE_ID: device_id}
        )
    return device_id


async def async_unload_entry(hass: HomeAssistant, entry: AtombergFanConfigEntry) -> bool:
    """Unload a config entry and drop the link."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator = entry.runtime_data
        coordinator.async_stop_reads()  # no reconnect when the link drops
        await coordinator.fan.async_shutdown()
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the fan's saved state, and offer the fan again straight away."""
    await saved_state.async_remove(hass, entry.entry_id)
    if address := entry.data.get(CONF_ADDRESS):
        bluetooth.async_rediscover_address(hass, address)


async def _async_update_listener(hass: HomeAssistant, entry: AtombergFanConfigEntry) -> None:
    """Configure saved: reload the fan with its new route and settings."""
    await hass.config_entries.async_reload(entry.entry_id)

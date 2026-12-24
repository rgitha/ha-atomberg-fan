"""The Wi-Fi route, switching routes in Configure, and the switch to the
device_id for fans added by their Bluetooth address."""
from unittest.mock import patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.atomberg_fan.aioatombergfan import wifi
from custom_components.atomberg_fan.diagnostics import async_get_config_entry_diagnostics

from .conftest import ADDRESS, DEVICE_ID, WIFI_IP, FakeWifiFan, make_entry
from .test_entities import settle


@pytest.fixture
def wifi_clock():
    """The Wi-Fi fan's monotonic clock (heard, and broadcasts as reads)."""
    now = [5000.0]
    with patch.object(wifi, "monotonic", lambda: now[0]), patch(
        "custom_components.atomberg_fan.diagnostics.monotonic", lambda: now[0]
    ):
        yield now


async def setup_wifi(hass, network, options=None, series="R1"):
    entry = make_entry(hass, {"route": "wifi", **(options or {})}, series)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def hear(hass, network, ip=WIFI_IP):
    network.broadcast(ip)
    await hass.async_block_till_done()


async def test_wifi_route_waits_to_hear_the_fan(hass, network, client, wifi_clock):
    entry = await setup_wifi(hass, network)
    # Added after setup, so the listener's start sends no beacon from it: how
    # soon a beacon during setup is heard depends on timing.
    fan = network.add(FakeWifiFan())
    assert len(network.listeners) == 1  # the listener runs for this fan
    assert hass.states.get("fan.bedroom").state == "unavailable"
    assert hass.states.get("sensor.bedroom_connection_route").state == "wifi"  # the chosen route, though not heard yet
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "off"
    await hear(hass, network)
    assert hass.states.get("fan.bedroom").state == "off"
    assert hass.states.get("sensor.bedroom_connection_route").state == "wifi"
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "on"
    assert entry.runtime_data.fan.details.rpm == 240  # the details too
    assert entry.runtime_data.fan.ip == WIFI_IP
    assert client.connects == 0  # no Bluetooth link
    assert fan.received == []  # a broadcast counts as a read: nothing asked


async def test_bluetooth_diagnostics_are_unavailable_on_wifi(hass, network, client, wifi_clock):
    network.add(FakeWifiFan())
    await setup_wifi(hass, network)
    await hear(hass, network)
    assert hass.states.get("sensor.bedroom_signal_strength").state == "unavailable"
    registry = er.async_get(hass)
    for entity_id in ("binary_sensor.bedroom_connection_link", "sensor.bedroom_subscriptions"):
        assert registry.async_get(entity_id).disabled_by is not None  # off by default, as before


async def test_commands_over_wifi_are_confirmed_by_the_broadcast(hass, network, client, wifi_clock):
    fan = network.add(FakeWifiFan())
    await setup_wifi(hass, network)
    await hear(hass, network)
    await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    await hass.services.async_call(
        "fan", "set_percentage", {"entity_id": "fan.bedroom", "percentage": 40}, blocking=True
    )
    assert fan.received == [{"power": True}, {"speed": 2}]
    state = hass.states.get("fan.bedroom")
    assert state.state == "on" and state.attributes["percentage"] == 40


async def test_unconfirmed_command_over_wifi(hass, network, client, wifi_clock):
    fan = network.add(FakeWifiFan())
    await setup_wifi(hass, network)
    await hear(hass, network)
    fan.answers = False
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    assert err.value.translation_key == "command_not_confirmed"
    assert fan.received == [{"power": True}, {"read": 1}]  # sent once, then one read
    assert hass.states.get("fan.bedroom").state == "off"
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "off"


async def test_extras_over_wifi_are_confirmed_by_any_broadcast(hass, network, client, wifi_clock):
    fan = network.add(FakeWifiFan())
    entry = await setup_wifi(hass, network, series="O1")
    await hear(hass, network)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.bedroom_buzzer"}, blocking=True
    )
    assert fan.received == [{"buzzer_status": True}]
    assert entry.runtime_data.fan.extras["buzzer"] is True
    assert hass.states.get("switch.bedroom_buzzer").state == "on"


async def test_not_heard_for_12_seconds_is_unavailable(hass, network, client, wifi_clock):
    network.add(FakeWifiFan())
    entry = await setup_wifi(hass, network)
    await hear(hass, network)
    coordinator = entry.runtime_data
    wifi_clock[0] += 11
    coordinator._async_check()
    await hass.async_block_till_done()
    assert hass.states.get("fan.bedroom").state == "off"
    wifi_clock[0] += 2  # 13 s since the last broadcast
    coordinator._async_check()
    await hass.async_block_till_done()
    assert hass.states.get("fan.bedroom").state == "unavailable"
    assert hass.states.get("sensor.bedroom_connection_route").state == "wifi"
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "off"
    await hear(hass, network)
    assert hass.states.get("fan.bedroom").state == "off"


async def test_a_broadcast_counts_as_a_read_once_a_minute(hass, network, client, wifi_clock):
    network.add(FakeWifiFan())
    entry = await setup_wifi(hass, network)
    coordinator = entry.runtime_data
    await hear(hass, network)
    first = coordinator.last_update
    assert first is not None
    wifi_clock[0] += 30
    await hear(hass, network)
    assert coordinator.last_update is first
    wifi_clock[0] += 31
    await hear(hass, network)
    assert coordinator.last_update is not first


async def test_update_status_over_wifi(hass, network, client, wifi_clock):
    fan = network.add(FakeWifiFan())
    await setup_wifi(hass, network)
    await hear(hass, network)
    wifi_clock[0] += 1
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
    )
    assert fan.received == [{"read": 1}]
    assert hass.states.get("sensor.bedroom_updated_last").state == "just_now"


async def test_diagnostics_on_wifi(hass, network, client, wifi_clock):
    network.add(FakeWifiFan())
    entry = await setup_wifi(hass, network)
    await hear(hass, network)
    wifi_clock[0] += 3
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["route"] == "wifi" and "route_in_use" not in report
    assert report["wifi"] == {"ip": "**REDACTED**", "last_heard_seconds_ago": 3.0}
    assert report["advertisement"] is None
    assert report["entry"]["data"]["device_id"] == "**REDACTED**"


async def test_the_listener_stops_with_the_last_wifi_fan(hass, network, client, wifi_clock):
    network.add(FakeWifiFan())
    entry = await setup_wifi(hass, network)
    assert len(network.listeners) == 1
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert network.listeners == []


# --- switching routes in Configure -----------------------------------------

async def reconfigure(hass, entry, *steps):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    for data in steps:
        result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    await hass.async_block_till_done()
    await settle(hass)
    return result


async def test_switching_to_wifi_closes_the_bluetooth_link(
    hass, bluetooth, network, client, adverts, wifi_clock
):
    from .test_entities import heard, setup

    network.add(FakeWifiFan())
    entry = await setup(hass, bluetooth, options={"route": "bluetooth", "persistent": True})
    await heard(hass, adverts)
    await settle(hass)
    assert client.is_connected and network.listeners == []
    old = entry.runtime_data
    await reconfigure(hass, entry, {"route": "wifi"})
    assert entry.runtime_data is not old  # reloaded
    assert not client.is_connected
    assert len(network.listeners) == 1
    await hear(hass, network)
    assert hass.states.get("sensor.bedroom_connection_route").state == "wifi"
    connects = client.connects
    await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    assert client.connects == connects  # by Wi-Fi only

    await reconfigure(hass, entry, {"route": "bluetooth"}, {"persistent": False})
    assert network.listeners == []  # no fan uses Wi-Fi now
    assert entry.options == {"route": "bluetooth", "persistent": False}
    assert hass.states.get("sensor.bedroom_connection_route").state == "bluetooth"


async def test_switching_to_infrared_closes_the_bluetooth_link(
    hass, bluetooth, client, adverts
):
    from .test_entities import heard, setup

    emitter = er.async_get(hass).async_get_or_create(
        "infrared", "esphome", "em1", suggested_object_id="hall_emitter",
        original_device_class="emitter",
    )
    hass.states.async_set(emitter.entity_id, "unknown")
    entry = await setup(hass, bluetooth, options={"route": "bluetooth", "persistent": True})
    await heard(hass, adverts)
    await settle(hass)
    assert client.is_connected
    await reconfigure(hass, entry, {"route": "infrared"}, {"ir_emitter": emitter.entity_id})
    assert not client.is_connected
    assert hass.states.get("sensor.bedroom_connection_route").state == "infrared"


# --- fans added by their Bluetooth address ----------------------------------

async def test_a_fan_added_by_address_switches_to_its_device_id(hass, bluetooth, client, adverts):
    entry = make_entry(
        hass, unique_id=ADDRESS.lower(), data={"address": ADDRESS, "series": "R1"}
    )
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", "atomberg_fan", f"{ADDRESS}_motor_speed",
        config_entry=entry, suggested_object_id="bedroom_motor_speed",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.unique_id == DEVICE_ID and entry.data["device_id"] == DEVICE_ID
    moved = registry.async_get(old.entity_id)  # the entity ID stays
    assert moved.unique_id == f"{DEVICE_ID}_motor_speed"
    assert len([e for e in er.async_entries_for_config_entry(registry, entry.entry_id)
                if e.unique_id.endswith("_motor_speed")]) == 1  # not added twice
    assert hass.states.get("sensor.bedroom_connection_route").state == "bluetooth"  # no route saved

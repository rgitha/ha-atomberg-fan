"""Entry setup, reads and the entities."""
import asyncio

import pytest
from homeassistant.components.bluetooth import BluetoothChange
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from unittest.mock import patch

from custom_components.atomberg_fan.diagnostics import async_get_config_entry_diagnostics

from .conftest import make_entry, service_info


async def setup(hass, bluetooth, options=None, series="R1"):
    entry = make_entry(hass, options, series)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def heard(hass, adverts):
    adverts[-1](service_info(), BluetoothChange.ADVERTISEMENT)
    await hass.async_block_till_done()


async def settle(hass):
    await asyncio.sleep(0.01)  # confirmations and link closes
    await hass.async_block_till_done()


async def test_not_in_range_retries_setup(hass):
    entry = make_entry(hass)
    with patch("homeassistant.components.bluetooth.async_ble_device_from_address", return_value=None), patch(
        "homeassistant.components.bluetooth.async_discovered_service_info", return_value=[]
    ), patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_entities_show_unknown_until_read(hass, bluetooth, client, adverts):
    """Heard but not read yet: available, values unknown, controls usable."""
    await setup(hass, bluetooth)
    assert hass.states.get("fan.bedroom").state == "unknown"
    assert hass.states.get("button.bedroom_update_status").state != "unavailable"
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "on"

    await heard(hass, adverts)
    await settle(hass)
    fan = hass.states.get("fan.bedroom")
    assert fan.state == "off"
    assert fan.attributes["percentage"] == 0
    assert hass.states.get("light.bedroom_led").state == "off"
    assert hass.states.get("switch.bedroom_sleep_mode").state == "off"
    assert hass.states.get("select.bedroom_timer").state == "off"
    assert hass.states.get("sensor.bedroom_updated_last").state != "unknown"
    assert not client.is_connected  # connect-on-demand


async def test_heard_again_is_read_straight_away(hass, bluetooth, client, adverts, clock):
    entry = await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    assert client.state_reads == 1
    coordinator = entry.runtime_data
    coordinator._async_handle_unavailable(service_info())
    await hass.async_block_till_done()
    assert hass.states.get("fan.bedroom").state == "unavailable"
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "off"
    await heard(hass, adverts)  # well within a minute of the last read (clock unchanged)
    await tick(hass, 22)  # past the read cooldown
    assert client.state_reads == 2
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "on"
    await tick(hass, 22)
    assert client.state_reads == 2  # one read only, then the usual timing


async def test_failed_exchange_shows_unreachable(hass, bluetooth, client, adverts):
    entry = await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    entry.runtime_data.fan._set_exchange_ok(False)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "off"
    assert hass.states.get("fan.bedroom").state != "unavailable"  # still heard


async def test_reads_are_due_only_when_stale(hass, bluetooth, client, adverts):
    entry = await setup(hass, bluetooth)
    reads = []
    original = entry.runtime_data.fan.async_refresh

    async def counting(*args, **kwargs):
        reads.append(1)
        return await original(*args, **kwargs)

    with patch.object(entry.runtime_data.fan, "async_refresh", counting):
        await heard(hass, adverts)
        await settle(hass)
        await heard(hass, adverts)
        await settle(hass)
    assert len(reads) == 1


@pytest.mark.parametrize(
    ("service", "data", "write", "percentage", "preset"),
    [
        ("set_percentage", {"percentage": 40}, {"speed": 2}, 40, None),
        ("set_percentage", {"percentage": 100}, {"speed": 5}, 100, None),
        ("set_preset_mode", {"preset_mode": "boost"}, {"speed": 6}, 100, "boost"),
        ("turn_on", {}, {"power": True}, 80, None),
    ],
)
async def test_fan_controls(hass, bluetooth, client, adverts, service, data, write, percentage, preset):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)

    await hass.services.async_call(
        "fan", service, {"entity_id": "fan.bedroom", **data}, blocking=True
    )
    await settle(hass)
    assert client.writes == [write]
    state = hass.states.get("fan.bedroom")
    assert state.state == "on"
    assert state.attributes["percentage"] == percentage
    assert state.attributes["preset_mode"] == preset

    client.writes.clear()
    await hass.services.async_call("fan", "turn_off", {"entity_id": "fan.bedroom"}, blocking=True)
    await settle(hass)
    assert client.writes == [{"power": False}]
    assert hass.states.get("fan.bedroom").state == "off"


async def test_led_sleep_and_timer(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)

    await hass.services.async_call("light", "turn_on", {"entity_id": "light.bedroom_led"}, blocking=True)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.bedroom_sleep_mode"}, blocking=True
    )
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.bedroom_timer", "option": "6h"}, blocking=True
    )
    await settle(hass)
    assert client.writes == [{"led": True}, {"sleep": True}, {"timer": 4}]
    assert hass.states.get("light.bedroom_led").state == "on"
    assert hass.states.get("switch.bedroom_sleep_mode").state == "on"
    assert hass.states.get("select.bedroom_timer").state == "6h"


async def test_remote_changes_show_while_connected(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth, options={"persistent": True})
    await heard(hass, adverts)
    await settle(hass)
    assert client.is_connected  # stays connected

    client.flags = 0x13  # the remote: on, speed 3
    client.notify(None, client.state_bytes())
    await hass.async_block_till_done()
    assert hass.states.get("fan.bedroom").attributes["percentage"] == 60


async def test_unreachable_fan_shows_an_error(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)

    client.fail_connect = True
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    assert err.value.translation_key == "cannot_connect"


async def test_diagnostic_entities(hass, bluetooth, client, adverts):
    entry = await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    registry = er.async_get(hass)

    expected = {
        "sensor.bedroom_signal_strength": "-60",
        "binary_sensor.bedroom_wi_fi_configured": "on",
    }
    for entity_id, value in expected.items():
        entity = registry.async_get(entity_id)
        assert entity is not None and entity.disabled_by is None, entity_id
        assert entity.entity_category == "diagnostic", entity_id
        assert hass.states.get(entity_id).state == value, entity_id

    # Hidden by default: the fan's raw details.
    for name in ("motor_speed", "voltage", "current", "board_temperature", "restarts"):
        entity = registry.async_get(f"sensor.bedroom_{name}")
        assert entity is not None, name
        assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION, name
        assert entity.entity_category == "diagnostic", name
    details = entry.runtime_data.fan.details
    assert (details.rpm, details.voltage, details.current, details.board_temp, details.restarts) == (
        240, 158.8, 0.93, 24.0, 4
    )

    runtime = hass.states.get("sensor.bedroom_runtime")
    assert runtime.attributes["unit_of_measurement"] == "h"
    entity = registry.async_get("sensor.bedroom_runtime")
    assert entity.disabled_by is None and entity.entity_category is None  # with the sensors
    assert round(float(runtime.state)) == 3206  # 11541641 s
    assert registry.async_get("sensor.bedroom_signal_strength").unique_id == (
        f"{entry.unique_id}_signal_strength"
    )
    for entity_id in ("sensor.bedroom_updated_last", "button.bedroom_identify",
                      "button.bedroom_update_status"):
        assert registry.async_get(entity_id).entity_category == "diagnostic", entity_id


async def test_connection_link_is_disabled_by_default_and_follows_the_link(
    hass, bluetooth, client, adverts
):
    entry = make_entry(hass, {"persistent": True})
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "binary_sensor", "atomberg_fan", f"{entry.unique_id}_connection_link",
        config_entry=entry, suggested_object_id="bedroom_connection_link", disabled_by=None,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.bedroom_connection_link").state == "off"

    await heard(hass, adverts)
    await settle(hass)
    assert hass.states.get("binary_sensor.bedroom_connection_link").state == "on"
    await client.disconnect()
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.bedroom_connection_link").state == "off"


async def test_connection_link_default(hass, bluetooth):
    await setup(hass, bluetooth)
    entity = er.async_get(hass).async_get("binary_sensor.bedroom_connection_link")
    assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_update_status_reads_now(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    reads = client.state_reads
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
    )
    assert client.state_reads == reads + 1
    assert client.writes == []

    client.fail_connect = True
    await settle(hass)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
        )
    assert err.value.translation_key == "cannot_connect"


async def tick(hass, seconds):
    """Let the read timer run, as if `seconds` had passed."""
    from datetime import timedelta
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await settle(hass)


async def test_reads_once_a_minute_without_new_adverts(hass, bluetooth, client, adverts, clock):
    entry = await setup(hass, bluetooth)
    await heard(hass, adverts)  # the one advert Home Assistant passes on
    await settle(hass)
    assert client.state_reads == 1

    clock[0] += 30
    await tick(hass, 11)
    assert client.state_reads == 1  # not due yet

    clock[0] += 31
    await tick(hass, 22)
    assert client.state_reads == 2  # a minute on: read, with no new advert
    assert not client.is_connected

    entry.runtime_data._available = False  # no longer heard
    clock[0] += 120
    await tick(hass, 33)
    assert client.state_reads == 2


async def test_failed_reads_back_off(hass, bluetooth, client, adverts, clock):
    await setup(hass, bluetooth)
    client.fail_connect = True
    await heard(hass, adverts)
    await settle(hass)
    assert client.connects == 1

    seconds = 0
    for wait, connects in ((120, 2), (180, 3), (300, 4), (300, 5)):
        clock[0] += wait - 1
        seconds += 11
        await tick(hass, seconds)
        assert client.connects == connects - 1  # not yet
        clock[0] += 1
        seconds += 11
        await tick(hass, seconds)
        assert client.connects == connects

    client.fail_connect = False
    clock[0] += 300
    seconds += 11
    await tick(hass, seconds)
    assert client.state_reads == 1  # reached: back to once a minute
    clock[0] += 61
    seconds += 11
    await tick(hass, seconds)
    assert client.state_reads == 2


async def test_a_command_resets_the_back_off(hass, bluetooth, client, adverts, clock):
    await setup(hass, bluetooth)
    client.fail_connect = True
    await heard(hass, adverts)
    await settle(hass)
    clock[0] += 120
    await tick(hass, 11)
    assert client.connects == 2  # failed twice: next in 3 minutes

    client.fail_connect = False
    coordinator = hass.config_entries.async_entries("atomberg_fan")[0].runtime_data
    await coordinator.fan.set_power(True)  # never read, so no entity to press
    await settle(hass)
    connects = client.connects
    clock[0] += 61
    await tick(hass, 22)
    assert client.connects == connects + 1  # a minute on, not three


async def test_stay_connected_backs_off_too(hass, bluetooth, client, adverts, clock):
    await setup(hass, bluetooth, options={"persistent": True})
    client.fail_connect = True
    await heard(hass, adverts)
    await settle(hass)
    assert client.connects == 1
    for seconds in (11, 22, 33):
        clock[0] += 11
        await tick(hass, seconds)
    assert client.connects == 1  # no reconnect every check while it fails


async def test_stay_connected_reads_once_a_minute_and_reconnects(
    hass, bluetooth, client, adverts, clock
):
    await setup(hass, bluetooth, options={"persistent": True})
    await heard(hass, adverts)
    await settle(hass)
    assert client.is_connected and client.state_reads == 1

    clock[0] += 61
    await tick(hass, 11)
    assert client.state_reads == 2 and client.connects == 1  # same link

    await client.disconnect()  # the link drops
    await tick(hass, 22)  # past the read cooldown
    assert client.is_connected and client.connects == 2


async def test_no_reconnect_after_unload(hass, bluetooth, client, adverts, clock):
    entry = await setup(hass, bluetooth, options={"persistent": True})
    await heard(hass, adverts)
    await settle(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    clock[0] += 120
    await tick(hass, 30)
    assert not client.is_connected and client.connects == 1


async def test_diagnostics(hass, bluetooth, client, adverts):
    entry = await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["entry"]["data"]["address"] == "**REDACTED**"
    assert report["state"]["speed"] == 4 and report["state_bytes"] == "04000000" and report["series"] == "R1"
    assert report["advertisement"]["rssi"] == -60


async def test_unload_disconnects(hass, bluetooth, client, adverts):
    entry = await setup(hass, bluetooth, options={"persistent": True})
    await heard(hass, adverts)
    await settle(hass)
    assert client.is_connected
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not client.is_connected


async def test_identify_button_blinks_the_leds(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_identify"}, blocking=True
    )
    assert client.writes == [{"led": True}, {"led": False}] * 3
    assert er.async_get(hass).async_get("button.bedroom_identify").entity_category == "diagnostic"


async def test_heard_recently_names_the_proxy(hass, bluetooth, client, adverts):
    import time
    from types import SimpleNamespace

    entry = await setup(hass, bluetooth)
    heard = entry.runtime_data.fan._heard_recently
    assert heard() == "esp32-proxy"
    stale = SimpleNamespace(**{**vars(bluetooth), "time": time.monotonic() - 60})
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=stale):
        assert heard() is None


async def test_connect_when_needed_is_confirmed_by_the_proxy_notification(
    hass, bluetooth, client, adverts
):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    reads = client.state_reads
    await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    await settle(hass)
    assert client.notify is not None  # forwarded by the proxy: nothing written to the fan
    assert client.state_reads == reads  # the notification confirmed it: no read-back
    assert hass.states.get("fan.bedroom").state == "on"
    assert not client.is_connected  # closed once confirmed


async def test_background_reads_run_one_at_a_time(hass, bluetooth, client, adverts):
    from custom_components.atomberg_fan.coordinator import _BACKGROUND_READS

    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    lock = hass.data[_BACKGROUND_READS]
    coordinator = hass.config_entries.async_entries("atomberg_fan")[0].runtime_data
    reads = client.state_reads
    coordinator.fan.last_read = None  # due again
    coordinator._last_poll = None
    async with lock:  # another fan's background read
        poll = hass.async_create_task(coordinator._poll(None))
        await asyncio.sleep(0.05)
        assert client.state_reads == reads  # waits its turn
    await poll
    assert client.state_reads == reads + 1


async def test_a_recent_read_pushes_back_the_background_read(hass, bluetooth, client, adverts, clock):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    assert client.state_reads == 1

    clock[0] += 50
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
    )
    assert client.state_reads == 2

    clock[0] += 20  # 70 s after the background read, 20 s after Update status
    await tick(hass, 11)
    assert client.state_reads == 2

    clock[0] += 41  # a minute after Update status
    await tick(hass, 22)
    assert client.state_reads == 3


async def test_a_failed_read_closes_the_link(hass, bluetooth, client, adverts):
    from custom_components.atomberg_fan.aioatombergfan.device import BleakError

    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)

    async def _stuck(uuid):
        raise BleakError("read timed out")

    real = client.read_gatt_char
    client.read_gatt_char = _stuck
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
        )
    assert not client.is_connected  # closed at once
    after_failure = client.connects

    client.read_gatt_char = real
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
    )
    assert client.connects == after_failure + 1  # a fresh link


async def test_route_sensor_without_infrared(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth)
    sensor = "sensor.bedroom_connection_route"
    entity = er.async_get(hass).async_get(sensor)
    assert entity.disabled_by is None and entity.entity_category == "diagnostic"
    assert hass.states.get(sensor).state == "bluetooth"  # in range (present at start)
    assert hass.states.get(sensor).attributes["options"] == ["bluetooth", "wifi", "infrared"]
    assert hass.states.get("select.bedroom_route") is None  # chosen in Configure


async def test_route_sensor_shows_bluetooth_while_not_heard(hass, bluetooth, client, adverts):
    entry = await setup(hass, bluetooth)
    entry.runtime_data._async_handle_unavailable(service_info())
    await hass.async_block_till_done()
    assert hass.states.get("fan.bedroom").state == "unavailable"
    assert hass.states.get("sensor.bedroom_connection_route").state == "bluetooth"  # the chosen route
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "off"


async def test_unconfirmed_command_shows_its_own_error(hass, bluetooth, client, adverts):
    from custom_components.atomberg_fan.aioatombergfan import device as devmod

    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)

    async def _no_response(_uuid, data, response=True):
        await asyncio.sleep(1)

    with patch.object(devmod, "ACK_TIMEOUT", 0.05), patch.object(client, "write_gatt_char", _no_response):
        with pytest.raises(HomeAssistantError) as err:
            await hass.services.async_call(
                "light", "turn_on", {"entity_id": "light.bedroom_led"}, blocking=True
            )
    assert err.value.translation_key == "command_not_confirmed"
    await settle(hass)
    assert hass.states.get("light.bedroom_led").state == "off"  # not applied; read back


async def test_update_entity_reads_the_fan_now(hass, bluetooth, client, adverts):
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "homeassistant", {})
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    reads = client.state_reads
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": "fan.bedroom"}, blocking=True
    )
    assert client.state_reads == reads + 1


async def test_a_command_does_not_change_updated_last(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    coordinator = hass.config_entries.async_entries("atomberg_fan")[0].runtime_data
    before = coordinator.last_update
    assert before is not None
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.bedroom_led"}, blocking=True
    )
    await settle(hass)  # confirmed by the proxy's notification
    assert hass.states.get("light.bedroom_led").state == "on"
    assert coordinator.last_update is before

    client._backend = None  # an adapter: confirmed by reading the controls back
    reads = client.state_reads
    await hass.services.async_call(
        "light", "turn_off", {"entity_id": "light.bedroom_led"}, blocking=True
    )
    await settle(hass)
    assert client.state_reads == reads + 1
    assert coordinator.last_update is before


async def test_a_full_read_changes_updated_last(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    coordinator = hass.config_entries.async_entries("atomberg_fan")[0].runtime_data
    before = coordinator.last_update
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
    )
    assert coordinator.last_update is not None and coordinator.last_update is not before


def entity_ids(hass):
    return set(hass.states.async_entity_ids())


EXTRA_IDS = {
    "select.bedroom_breeze_mode", "number.bedroom_speed_trim", "number.bedroom_custom_timer",
    "switch.bedroom_motor_lock", "button.bedroom_sweep", "button.bedroom_mop",
}


@pytest.mark.parametrize("series,modes,extras,buzzer,direction", [
    ("R1", ["onoff"], False, False, False),
    ("K1", ["onoff"], False, False, False),
    ("X9", ["onoff"], False, False, False),  # unknown: basic controls
    ("M1", ["brightness"], False, False, False),
    ("I1", ["color_temp"], False, False, False),
    ("R2", ["onoff"], True, False, True),
    ("O1", ["color_temp"], True, True, True),
])
async def test_entities_follow_the_series(hass, bluetooth, client, adverts, series, modes, extras, buzzer, direction):
    await setup(hass, bluetooth, series=series)
    await heard(hass, adverts)
    await settle(hass)
    ids = entity_ids(hass)
    assert hass.states.get("light.bedroom_led").attributes["supported_color_modes"] == modes
    assert (EXTRA_IDS <= ids) if extras else not (EXTRA_IDS & ids)
    assert ("switch.bedroom_buzzer" in ids) is buzzer
    features = hass.states.get("fan.bedroom").attributes["supported_features"]
    assert bool(features & 4) is direction  # FanEntityFeature.DIRECTION


async def test_light_brightness_and_colour(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth, series="I1")
    await heard(hass, adverts)
    await settle(hass)
    await hass.services.async_call(
        "light", "turn_on",
        {"entity_id": "light.bedroom_led", "brightness": 128, "color_temp_kelvin": 4500},
        blocking=True,
    )
    await settle(hass)
    assert client.writes[-3:] == [{"led": True}, {"brightness": 50}, {"light_mode": "daylight"}]
    light = hass.states.get("light.bedroom_led")
    assert light.state == "on" and light.attributes["brightness"] == 128
    assert light.attributes["color_temp_kelvin"] == 4000


@pytest.mark.parametrize("kelvin,mode", [
    (3000, "warm"), (3499, "warm"), (3500, "daylight"), (5250, "daylight"), (5251, "cool"), (6500, "cool"),
])
def test_slider_snaps(kelvin, mode):
    from custom_components.atomberg_fan.light import snap_kelvin

    assert snap_kelvin(kelvin) == mode


def test_brightness_mapping():
    from custom_components.atomberg_fan.light import to_percent

    assert (to_percent(1), to_percent(128), to_percent(255)) == (10, 50, 100)


async def test_extras_show_what_was_sent(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth, series="O1")
    await heard(hass, adverts)
    await settle(hass)
    assert hass.states.get("select.bedroom_breeze_mode").state == "unknown"
    calls = [
        ("fan", "set_direction", {"entity_id": "fan.bedroom", "direction": "reverse"}),
        ("select", "select_option", {"entity_id": "select.bedroom_breeze_mode", "option": "breeze_2"}),
        ("number", "set_value", {"entity_id": "number.bedroom_speed_trim", "value": 60}),
        ("number", "set_value", {"entity_id": "number.bedroom_custom_timer", "value": 90}),
        ("switch", "turn_on", {"entity_id": "switch.bedroom_motor_lock"}),
        ("switch", "turn_on", {"entity_id": "switch.bedroom_buzzer"}),
        ("button", "press", {"entity_id": "button.bedroom_sweep"}),
        ("button", "press", {"entity_id": "button.bedroom_mop"}),
    ]
    for domain, service, data in calls:
        await hass.services.async_call(domain, service, data, blocking=True)
        await settle(hass)
    assert client.writes[-8:] == [
        {"rev_mode": True}, {"breeze_mode": 2}, {"rpm_value": 60}, {"custom_timer": 90},
        {"motor_lock": True}, {"buzzer_status": True}, {"sweep": True}, {"mop": True},
    ]
    assert hass.states.get("fan.bedroom").attributes["direction"] == "reverse"
    assert hass.states.get("select.bedroom_breeze_mode").state == "breeze_2"
    assert hass.states.get("number.bedroom_speed_trim").state == "60.0"
    assert hass.states.get("number.bedroom_custom_timer").state == "90.0"
    assert hass.states.get("switch.bedroom_motor_lock").state == "on"
    assert hass.states.get("switch.bedroom_buzzer").state == "on"


async def test_subscriptions_follow_each_reading(hass, bluetooth, client, adverts):
    """Each Service Changed reading at the start of a link updates the
    Subscriptions sensor straight away, so every reading reaches history."""
    entry = make_entry(hass, {})
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor", "atomberg_fan", f"{entry.unique_id}_subscriptions",
        config_entry=entry, suggested_object_id="bedroom_subscriptions", disabled_by=None,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    fan = entry.runtime_data.fan
    fan._set_subscriptions(["Service Changed (ind)"])
    assert hass.states.get("sensor.bedroom_subscriptions").state == "Service Changed (ind)"
    fan._set_subscriptions([])
    assert hass.states.get("sensor.bedroom_subscriptions").state == "None"


async def test_updated_last_steps(hass, bluetooth, client, adverts):
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    await setup(hass, bluetooth)
    coordinator = hass.config_entries.async_entries("atomberg_fan")[0].runtime_data
    assert coordinator.updated_last is None  # not read yet
    for age, value in ((60, "within_minute"), (89, "within_minute"), (91, "over_minute"),
                       (599, "over_minute"), (601, "over_10_minutes"), (3601, "over_hour")):
        coordinator.last_update = dt_util.utcnow() - timedelta(seconds=age)
        assert coordinator.updated_last == value, age


async def test_updated_last_follows_the_check_and_reads(hass, bluetooth, client, adverts):
    from datetime import timedelta

    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    state = hass.states.get("sensor.bedroom_updated_last")
    coordinator = hass.config_entries.async_entries("atomberg_fan")[0].runtime_data
    assert state.state == "within_minute"
    assert state.attributes["fan_status_updated"] == coordinator.last_update.isoformat()

    coordinator.last_update -= timedelta(minutes=5)  # no read since: older
    coordinator._async_check()  # the check every 10 s, with no read due
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bedroom_updated_last").state == "over_minute"

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
    )
    await hass.async_block_till_done()
    state = hass.states.get("sensor.bedroom_updated_last")
    assert state.state == "just_now"  # a read the user asked for
    assert state.attributes["fan_status_updated"] == coordinator.last_update.isoformat()


async def test_update_status_shows_just_now(hass, bluetooth, client, adverts):
    from datetime import timedelta

    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)  # a background read
    coordinator = hass.config_entries.async_entries("atomberg_fan")[0].runtime_data
    assert hass.states.get("sensor.bedroom_updated_last").state == "within_minute"

    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bedroom_updated_last").state == "just_now"

    coordinator.last_update -= timedelta(seconds=31)  # the same read, 31 s on
    coordinator._just_read = coordinator.last_update
    coordinator._async_check()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bedroom_updated_last").state == "within_minute"


async def test_failed_update_status_leaves_updated_last(hass, bluetooth, client, adverts):
    from homeassistant.exceptions import HomeAssistantError

    await setup(hass, bluetooth)
    await heard(hass, adverts)
    await settle(hass)
    client.fail_connect = True
    await client.disconnect()
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button", "press", {"entity_id": "button.bedroom_update_status"}, blocking=True
        )
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bedroom_updated_last").state == "within_minute"

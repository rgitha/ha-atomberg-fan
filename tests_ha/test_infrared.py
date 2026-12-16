"""The infrared route: its settings from Configure, sending and the receiver."""
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from infrared_protocols.commands.nec import NECCommand

from custom_components.atomberg_fan import ir_route
from custom_components.atomberg_fan.aioatombergfan import ir

from custom_components.atomberg_fan.aioatombergfan.state import decode_state_string

from .conftest import FakeClient, make_entry
from .test_entities import settle, setup

SEND = "custom_components.atomberg_fan.ir_route.async_send_command"
SUBSCRIBE = "custom_components.atomberg_fan.ir_route.async_subscribe_receiver"


@pytest.fixture
def infrared(hass, monkeypatch):
    """An emitter and a receiver, as Home Assistant's infrared platform has them."""
    registry = er.async_get(hass)
    emitter = registry.async_get_or_create(
        "infrared", "esphome", "em1", suggested_object_id="hall_emitter",
        original_device_class="emitter",
    )
    receiver = registry.async_get_or_create(
        "infrared", "esphome", "rx1", suggested_object_id="hall_receiver",
        original_device_class="receiver",
    )
    hass.states.async_set(emitter.entity_id, "unknown", {"friendly_name": "Hall emitter"})
    hass.states.async_set(receiver.entity_id, "unknown", {"friendly_name": "Hall receiver"})
    monkeypatch.setattr(ir_route, "IR_PRESS_GAP", 0.0)
    sent: list[int] = []
    heard_cb: list = []

    async def _send(_hass, _entity, command, context=None):
        sent.append(command.command)

    def _subscribe(_hass, _entity, cb):
        heard_cb.append(cb)
        return lambda: heard_cb.remove(cb)

    with patch(SEND, _send), patch(SUBSCRIBE, _subscribe):
        yield sent, heard_cb, emitter, receiver


async def choose(hass, entity_id, option):
    await hass.services.async_call(
        "select", "select_option", {"entity_id": entity_id, "option": option}, blocking=True
    )
    await hass.async_block_till_done()


async def setup_ir(hass, bluetooth, infrared, route="infrared", known=True):
    """A fan with the emitter and receiver chosen in Configure. Infrared
    can't read the fan: ``known`` gives it a state to start from (off,
    speed 4, LEDs off), as if it had been read."""
    _sent, _heard, emitter, receiver = infrared
    entry = await setup(
        hass, bluetooth, {"route": route, "ir_emitter": emitter.id, "ir_receiver": receiver.id}
    )
    if known and route == "infrared":
        entry.runtime_data.fan._emit(decode_state_string(FakeClient().state_string()))
        await hass.async_block_till_done()
    return entry


async def test_settings_come_from_configure(hass, bluetooth, client, adverts, infrared):
    _sent, heard_cb, emitter, _receiver = infrared
    entry = await setup_ir(hass, bluetooth, infrared)
    assert entry.runtime_data.ir.emitter == emitter.entity_id
    assert len(heard_cb) == 1
    for entity_id in ("select.bedroom_infrared_emitter", "select.bedroom_infrared_receiver",
                      "select.bedroom_route"):
        assert hass.states.get(entity_id) is None  # moved to Configure


async def test_infrared_sends_by_infrared(hass, bluetooth, client, adverts, infrared):
    sent, *_ = infrared
    await setup_ir(hass, bluetooth, infrared)
    await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    await hass.services.async_call(
        "fan", "set_percentage", {"entity_id": "fan.bedroom", "percentage": 40}, blocking=True
    )
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.bedroom_led"}, blocking=True
    )
    await hass.services.async_call(  # on now: nothing to press
        "light", "turn_on", {"entity_id": "light.bedroom_led"}, blocking=True
    )
    assert sent == [0x91, 0x90, 0x97]  # power (known off), speed 2, LED
    assert client.writes == [] and client.connects == 0  # nothing by Bluetooth
    fan = hass.states.get("fan.bedroom")
    assert fan.state == "on" and fan.attributes["percentage"] == 40
    assert hass.states.get("light.bedroom_led").state == "on"


async def test_boost_by_infrared(hass, bluetooth, client, adverts, infrared):
    sent, *_ = infrared
    await setup_ir(hass, bluetooth, infrared)
    await hass.services.async_call(
        "fan", "set_preset_mode", {"entity_id": "fan.bedroom", "preset_mode": "boost"}, blocking=True
    )
    assert sent == [0x8F]
    assert hass.states.get("fan.bedroom").attributes["preset_mode"] == "boost"


async def test_timer_by_infrared(hass, bluetooth, client, adverts, infrared):
    sent, *_ = infrared
    await setup_ir(hass, bluetooth, infrared)
    await choose(hass, "select.bedroom_timer", "3h")
    assert sent == [0x92]
    await choose(hass, "select.bedroom_timer", "off")
    assert sent == [0x92, 0x8C, 0x96]  # off: 6 h, then the timer button once
    assert hass.states.get("select.bedroom_timer").state == "off"


async def test_receiver_updates_and_ignores_our_own(hass, bluetooth, client, adverts, infrared):
    sent, heard_cb, *_ = infrared
    await setup_ir(hass, bluetooth, infrared)
    assert len(heard_cb) == 1

    def press(button):
        timings = NECCommand(address=0xF300, command=ir.CODES[button], modulation=38000).get_raw_timings()
        heard_cb[0](ir_route.InfraredReceivedSignal(timings=timings))

    press(ir.SPEED_3)
    await hass.async_block_till_done()
    fan = hass.states.get("fan.bedroom")
    assert fan.state == "on" and fan.attributes["percentage"] == 60
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": "switch.bedroom_sleep_mode"}, blocking=True
    )
    press(ir.SLEEP)  # our own press, heard back
    await hass.async_block_till_done()
    assert hass.states.get("switch.bedroom_sleep_mode").state == "on"


async def test_available_by_infrared_when_not_heard(hass, bluetooth, client, adverts, infrared):
    sent, *_ = infrared
    await setup_ir(hass, bluetooth, infrared, known=False)
    assert hass.states.get("fan.bedroom").state == "unknown"  # available, state unknown
    assert hass.states.get("number.bedroom_speed_trim") is None
    await hass.services.async_call("fan", "turn_off", {"entity_id": "fan.bedroom"}, blocking=True)
    assert sent == [0x91]  # state unknown: the toggle is sent
    assert hass.states.get("fan.bedroom").state == "unknown"  # and nothing reads it


async def test_route_sensor(hass, bluetooth, client, adverts, infrared):
    _sent, _heard, emitter, _receiver = infrared
    await setup_ir(hass, bluetooth, infrared)
    sensor = "sensor.bedroom_connection_route"
    assert hass.states.get(sensor).state == "infrared"
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "on"
    hass.states.async_set(emitter.entity_id, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "infrared"  # the chosen route, though the emitter is gone
    assert hass.states.get("binary_sensor.bedroom_connection_status").state == "off"
    assert hass.states.get("fan.bedroom").state == "unavailable"


async def test_infrared_failure_shows_an_error(hass, bluetooth, client, adverts, infrared):
    from homeassistant.exceptions import HomeAssistantError

    await setup_ir(hass, bluetooth, infrared)
    with patch(SEND, side_effect=HomeAssistantError("blaster offline")):
        with pytest.raises(HomeAssistantError):  # no fallback to Bluetooth
            await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    assert hass.states.get("fan.bedroom").state == "off"
    assert client.connects == 0


async def test_infrared_leaves_bluetooth_alone(hass, bluetooth, client, adverts, infrared):
    await setup_ir(hass, bluetooth, infrared)
    await settle(hass)
    assert adverts == []  # Bluetooth isn't followed
    assert client.connects == 0
    for entity_id in ("button.bedroom_update_status", "button.bedroom_identify",
                      "sensor.bedroom_signal_strength", "number.bedroom_speed_trim"):
        state = hass.states.get(entity_id)
        assert state is None or state.state == "unavailable", entity_id
    assert hass.states.get("fan.bedroom").state != "unavailable"


async def test_bluetooth_leaves_infrared_alone(hass, bluetooth, client, adverts, infrared):
    from homeassistant.exceptions import HomeAssistantError

    sent, heard_cb, *_ = infrared
    await setup_ir(hass, bluetooth, infrared, route="bluetooth")
    assert heard_cb == []  # the receiver isn't used
    client.fail_connect = True
    with pytest.raises(HomeAssistantError):  # no fallback to infrared
        await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    assert sent == []


# --- the last known state, kept across reloads and restarts -----------------

def saved(hass_storage, entry):
    return hass_storage[f"atomberg_fan.{entry.entry_id}.state"]["data"]


async def test_presses_are_saved_and_restored_after_a_reload(
    hass, bluetooth, client, adverts, infrared, hass_storage
):
    entry = await setup_ir(hass, bluetooth, infrared)
    await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.bedroom_led"}, blocking=True
    )
    await hass.async_block_till_done()
    assert saved(hass_storage, entry)["power"] is True and saved(hass_storage, entry)["led"] is True
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("fan.bedroom").state == "on"
    assert hass.states.get("light.bedroom_led").state == "on"
    assert hass.states.get("fan.bedroom").attributes.get("assumed_state") is None


async def test_remote_presses_heard_are_saved(hass, bluetooth, client, adverts, infrared, hass_storage):
    _sent, heard_cb, *_ = infrared
    entry = await setup_ir(hass, bluetooth, infrared)
    timings = NECCommand(address=0xF300, command=ir.CODES[ir.SPEED_3], modulation=38000).get_raw_timings()
    heard_cb[0](ir_route.InfraredReceivedSignal(timings=timings))
    await hass.async_block_till_done()
    assert saved(hass_storage, entry)["speed"] == 3 and saved(hass_storage, entry)["power"] is True


async def test_the_state_is_restored_after_a_restart(hass, bluetooth, client, adverts, infrared, hass_storage):
    """Saved by an earlier run: the stored state is what the fan starts from."""
    from dataclasses import asdict

    _sent, _heard, emitter, receiver = infrared
    entry = make_entry(hass, {"route": "infrared", "ir_emitter": emitter.id, "ir_receiver": receiver.id})
    state = decode_state_string(FakeClient().state_string())
    state.power, state.speed, state.sleep = True, 5, True
    hass_storage[f"atomberg_fan.{entry.entry_id}.state"] = {
        "version": 1, "minor_version": 1, "key": f"atomberg_fan.{entry.entry_id}.state",
        "data": asdict(state),
    }
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    fan = hass.states.get("fan.bedroom")
    assert fan.state == "on" and fan.attributes["percentage"] == 100
    assert hass.states.get("switch.bedroom_sleep_mode").state == "on"


async def test_deleting_the_fan_deletes_its_saved_state(
    hass, bluetooth, client, adverts, infrared, hass_storage
):
    entry = await setup_ir(hass, bluetooth, infrared)
    await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    await hass.async_block_till_done()
    assert f"atomberg_fan.{entry.entry_id}.state" in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert f"atomberg_fan.{entry.entry_id}.state" not in hass_storage

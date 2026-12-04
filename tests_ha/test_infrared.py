"""The infrared route: settings, the Route setting, fallback and the receiver."""
import asyncio
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er
from infrared_protocols.commands.nec import NECCommand

from custom_components.atomberg_fan import ir_route
from custom_components.atomberg_fan.aioatombergfan import ir
from custom_components.atomberg_fan.aioatombergfan import device as devmod

from .conftest import make_entry, service_info
from .test_entities import heard, settle, setup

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


async def setup_ir(hass, bluetooth, client, adverts, route="infrared", read=True):
    entry = await setup(hass, bluetooth)
    if read:
        await heard(hass, adverts)
        await settle(hass)
    await choose(hass, "select.bedroom_infrared_emitter", "Hall emitter")
    await choose(hass, "select.bedroom_infrared_receiver", "Hall receiver")
    await choose(hass, "select.bedroom_route", route)
    return entry


async def test_settings_apply_without_reload(hass, bluetooth, client, adverts, infrared):
    _sent, _heard, emitter, receiver = infrared
    entry = await setup(hass, bluetooth)
    coordinator = entry.runtime_data
    select = hass.states.get("select.bedroom_infrared_emitter")
    assert select.state == "none" and select.attributes["options"] == ["none", "Hall emitter"]
    assert hass.states.get("select.bedroom_route").state == "automatic"
    await choose(hass, "select.bedroom_infrared_emitter", "Hall emitter")
    await choose(hass, "select.bedroom_infrared_receiver", "Hall receiver")
    assert entry.options["ir_emitter"] == emitter.id and entry.options["ir_receiver"] == receiver.id
    assert entry.runtime_data is coordinator  # not reloaded
    assert coordinator.ir.emitter == emitter.entity_id
    assert hass.states.get("select.bedroom_infrared_emitter").state == "Hall emitter"
    assert hass.states.get("select.bedroom_route").attributes["options"] == [
        "automatic", "bluetooth", "infrared"
    ]


async def test_settings_greyed_out_without_infrared_devices(hass, bluetooth, client, adverts):
    await setup(hass, bluetooth)
    for entity_id in ("select.bedroom_infrared_emitter", "select.bedroom_infrared_receiver"):
        assert hass.states.get(entity_id).state == "unavailable"
    assert hass.states.get("select.bedroom_route").state == "automatic"  # never greyed out


async def test_infrared_route_needs_an_emitter(hass, bluetooth, client, adverts, infrared):
    from homeassistant.exceptions import HomeAssistantError

    entry = await setup(hass, bluetooth)
    with pytest.raises(HomeAssistantError) as err:
        await choose(hass, "select.bedroom_route", "infrared")
    assert err.value.translation_key == "no_infrared_emitter"
    assert hass.states.get("select.bedroom_route").state == "automatic"
    assert "route" not in entry.options


async def test_fixed_infrared_sends_by_infrared(hass, bluetooth, client, adverts, infrared):
    sent, *_ = infrared
    await setup_ir(hass, bluetooth, client, adverts)
    writes = len(client.writes)
    await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    await hass.services.async_call(
        "fan", "set_percentage", {"entity_id": "fan.bedroom", "percentage": 40}, blocking=True
    )
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": "light.bedroom_led"}, blocking=True
    )
    await hass.services.async_call(  # already on: nothing to press
        "light", "turn_on", {"entity_id": "light.bedroom_led"}, blocking=True
    )
    assert sent == [0x91, 0x90, 0x97]  # power (known off), speed 2, LED
    assert len(client.writes) == writes  # nothing by Bluetooth
    fan = hass.states.get("fan.bedroom")
    assert fan.state == "on" and fan.attributes["percentage"] == 40
    assert hass.states.get("light.bedroom_led").state == "on"


async def test_automatic_falls_back_when_nothing_sent(hass, bluetooth, client, adverts, infrared):
    sent, *_ = infrared
    await setup_ir(hass, bluetooth, client, adverts, route="automatic")
    client.fail_connect = True
    await hass.services.async_call(
        "fan", "set_preset_mode", {"entity_id": "fan.bedroom", "preset_mode": "boost"}, blocking=True
    )
    assert sent == [0x8F]
    assert hass.states.get("fan.bedroom").attributes["preset_mode"] == "boost"


async def test_no_fallback_once_sent(hass, bluetooth, client, adverts, infrared, monkeypatch):
    from homeassistant.exceptions import HomeAssistantError

    sent, *_ = infrared
    await setup_ir(hass, bluetooth, client, adverts, route="automatic")
    monkeypatch.setattr(devmod, "ACK_TIMEOUT", 0.01)

    async def _no_ack(*_args, **_kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(client, "write_gatt_char", _no_ack)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.bedroom_sleep_mode"}, blocking=True
        )
    assert sent == []


async def test_bluetooth_only_commands_ignore_infrared(hass, bluetooth, client, adverts, infrared):
    sent, *_ = infrared
    await setup_ir(hass, bluetooth, client, adverts, route="automatic")
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.bedroom_identify"}, blocking=True
    )
    await settle(hass)
    assert sent == []


async def test_timer_by_infrared(hass, bluetooth, client, adverts, infrared):
    sent, *_ = infrared
    await setup_ir(hass, bluetooth, client, adverts)
    await choose(hass, "select.bedroom_timer", "3h")
    assert sent == [0x92]
    await choose(hass, "select.bedroom_timer", "off")
    assert sent == [0x92, 0x8C, 0x96]  # off: 6 h, then the timer button once
    assert hass.states.get("select.bedroom_timer").state == "off"


async def test_receiver_updates_and_ignores_our_own(hass, bluetooth, client, adverts, infrared):
    sent, heard_cb, *_ = infrared
    await setup_ir(hass, bluetooth, client, adverts)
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
    await setup_ir(hass, bluetooth, client, adverts, read=False)
    assert hass.states.get("fan.bedroom").state == "unknown"  # available, state unknown
    assert hass.states.get("number.bedroom_speed_trim") is None
    await hass.services.async_call("fan", "turn_off", {"entity_id": "fan.bedroom"}, blocking=True)
    assert sent == [0x91]  # state unknown: the toggle is sent


async def test_route_sensor(hass, bluetooth, client, adverts, infrared):
    _sent, _heard, emitter, _receiver = infrared
    await setup_ir(hass, bluetooth, client, adverts, route="automatic")
    sensor = "sensor.bedroom_route"
    assert hass.states.get(sensor).state == "bluetooth"
    await choose(hass, "select.bedroom_route", "infrared")
    assert hass.states.get(sensor).state == "infrared"
    hass.states.async_set(emitter.entity_id, "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "none"


async def test_infrared_route_fails_and_recovers(hass, bluetooth, client, adverts, infrared):
    from homeassistant.exceptions import HomeAssistantError

    sent, *_ = infrared
    await setup_ir(hass, bluetooth, client, adverts, route="automatic")
    client.fail_connect = True
    await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    await hass.async_block_till_done()
    assert sent == [0x91]
    assert hass.states.get("sensor.bedroom_route").state == "infrared"  # fell back
    client.fail_connect = False
    await hass.services.async_call("fan", "turn_off", {"entity_id": "fan.bedroom"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bedroom_route").state == "bluetooth"
    with patch(SEND, side_effect=HomeAssistantError("blaster offline")):
        await choose(hass, "select.bedroom_route", "infrared")
        with pytest.raises(HomeAssistantError):  # fixed: no fallback
            await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    assert hass.states.get("fan.bedroom").state == "off"


async def test_fixed_infrared_leaves_bluetooth_alone(hass, bluetooth, client, adverts, infrared):
    await setup_ir(hass, bluetooth, client, adverts)
    await settle(hass)
    assert not client.is_connected
    connects = client.connects
    assert hass.states.get("button.bedroom_update_status").state == "unavailable"
    assert hass.states.get("button.bedroom_identify").state == "unavailable"
    assert hass.states.get("fan.bedroom").state != "unavailable"
    await heard(hass, adverts)
    await settle(hass)
    assert client.connects == connects  # not read over Bluetooth


async def test_fixed_bluetooth_leaves_infrared_alone(hass, bluetooth, client, adverts, infrared):
    from homeassistant.exceptions import HomeAssistantError

    sent, heard_cb, *_ = infrared
    await setup_ir(hass, bluetooth, client, adverts, route="bluetooth")
    assert heard_cb == []  # the receiver isn't used
    client.fail_connect = True
    with pytest.raises(HomeAssistantError):  # no fallback to infrared
        await hass.services.async_call("fan", "turn_on", {"entity_id": "fan.bedroom"}, blocking=True)
    assert sent == []

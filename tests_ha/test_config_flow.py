"""Config and options flows: finding the fan, the route, its settings."""
import json
from pathlib import Path
import re
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest
import voluptuous as vol

from custom_components.atomberg_fan.const import DOMAIN

from .conftest import ADDRESS, DEVICE_ID, WIFI_IP, FakeWifiFan, make_entry, service_info

CF = "custom_components.atomberg_fan.config_flow"
LABEL = f"Renesa / Renesa+ / Studio+ ({ADDRESS})"
WIFI_LABEL = "Renesa / Renesa+ / Studio+ (34:CD:B0:00:00:01)"  # the device_id, formatted
OTHER_FAN = service_info(address="34:CD:B0:00:00:02", name="Atomberg_R1_34cdb0000002")
WIFI_ONLY_ID = "a1b2c3d4e5f6"
STRINGS = json.loads(
    (Path(__file__).parents[1] / "custom_components/atomberg_fan/strings.json").read_text()
)


def no_setup():
    return patch("custom_components.atomberg_fan.async_setup_entry", return_value=True)


def heard(*infos):
    return patch(f"{CF}.async_discovered_service_info", return_value=list(infos))


def options(result, field):
    for key, selector in result["data_schema"].schema.items():
        if str(key) == field:
            return [o["value"] if isinstance(o, dict) else o for o in selector.config["options"]]
    return None


def labels(result, field):
    for key, selector in result["data_schema"].schema.items():
        if str(key) == field:
            return [o["label"] for o in selector.config["options"]]
    return None


def defaults(result):
    return {
        str(k): k.default() for k in result["data_schema"].schema if k.default is not vol.UNDEFINED
    }


def fields(result):
    return [str(k) for k in result["data_schema"].schema]


def assert_placeholders(result, section="config"):
    """Every value the form's title and text use is given."""
    step = STRINGS[section]["step"][result["step_id"]]
    needed = set(re.findall(r"{(\w+)}", step.get("title", "") + step.get("description", "")))
    assert needed == set(result["description_placeholders"] or {})


async def submit(hass, result, data):
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def finish_progress(hass, result):
    while result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    return result


async def discover(hass, info=None):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=info or service_info()
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "route"
    assert_placeholders(result)
    return result


async def select_form(hass, *infos):
    with heard(*infos):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    assert_placeholders(result)
    return result


@pytest.fixture
def emitter(hass):
    """An infrared emitter, as Home Assistant's infrared platform has it."""
    return er.async_get(hass).async_get_or_create(
        "infrared", "esphome", "em1", suggested_object_id="hall_emitter",
        original_device_class="emitter",
    )


# --- Discovered over Bluetooth ----------------------------------------------

async def test_discovered_fan_opens_the_route_step(hass):
    result = await discover(hass)
    assert result["description_placeholders"] == {"device": LABEL}
    assert fields(result) == ["route", "action"]
    assert options(result, "route") == ["bluetooth", "wifi"]  # no emitter: no Infrared
    assert options(result, "action") == ["set_up", "identify"]
    assert defaults(result) == {"route": "bluetooth"}
    flow = hass.config_entries.flow.async_get(result["flow_id"])
    assert flow["context"]["title_placeholders"] == {"name": LABEL}
    assert flow["context"]["unique_id"] == DEVICE_ID


async def test_infrared_is_offered_with_an_emitter(hass, emitter):
    result = await discover(hass)
    assert options(result, "route") == ["bluetooth", "wifi", "infrared"]


@pytest.mark.parametrize("persistent", [False, True])
async def test_bluetooth_route_and_stay_connected(hass, client, persistent):
    result = await discover(hass)
    result = await submit(hass, result, {"route": "bluetooth", "action": "set_up"})
    assert result["step_id"] == "bluetooth_settings" and fields(result) == ["persistent"]
    with no_setup():
        result = await submit(hass, result, {"persistent": persistent})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Renesa / Renesa+ / Studio+"
    assert result["data"] == {"address": ADDRESS, "series": "R1", "device_id": DEVICE_ID}
    assert result["options"] == {"route": "bluetooth", "persistent": persistent}
    assert result["result"].unique_id == DEVICE_ID
    assert not client.is_connected  # link dropped after the check


async def test_setup_errors_show_on_the_route_step(hass, client):
    client.fail_connect = True
    result = await discover(hass)
    result = await submit(hass, result, {"route": "bluetooth", "action": "set_up"})
    result = await submit(hass, result, {"persistent": False})
    assert result["step_id"] == "route"
    assert result["errors"] == {"base": "cannot_connect"}
    assert_placeholders(result)
    client.fail_connect = False
    result = await submit(hass, result, {"route": "bluetooth", "action": "set_up"})
    with no_setup():
        result = await submit(hass, result, {"persistent": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_blink_over_bluetooth_returns_to_the_route_step(hass, client):
    result = await discover(hass)
    result = await submit(hass, result, {"route": "bluetooth", "action": "identify"})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["progress_action"] == "identifying"
    result = await finish_progress(hass, result)
    assert result["step_id"] == "route" and result["errors"] == {}
    assert_placeholders(result)
    assert defaults(result) == {"route": "bluetooth"}
    assert client.writes == [{"led": True}, {"led": False}] * 3
    assert not client.flags & 0x20  # LEDs left as they were


async def test_failed_blink_shows_an_error(hass, client):
    client.fail_connect = True
    result = await discover(hass)
    result = await submit(hass, result, {"route": "bluetooth", "action": "identify"})
    result = await finish_progress(hass, result)
    assert result["step_id"] == "route"
    assert result["errors"] == {"base": "identify_failed"}


async def test_infrared_can_not_blink(hass, emitter):
    result = await discover(hass)
    result = await submit(hass, result, {"route": "infrared", "action": "identify"})
    assert result["step_id"] == "route" and result["errors"] == {"base": "identify_route"}


async def test_infrared_route_and_its_devices(hass, emitter):
    result = await discover(hass)
    result = await submit(hass, result, {"route": "infrared", "action": "set_up"})
    assert result["step_id"] == "infrared_settings"
    assert fields(result) == ["ir_emitter", "ir_receiver"]
    with no_setup():
        result = await submit(hass, result, {"ir_emitter": emitter.entity_id})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {"route": "infrared", "ir_emitter": emitter.id}
    assert result["data"]["address"] == ADDRESS  # not read: infrared can't read the fan


async def test_discovery_of_a_configured_fan_aborts(hass):
    make_entry(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_discovery_of_a_fan_added_by_address_aborts(hass):
    """Added before the switch to the device_id, not set up since."""
    make_entry(hass, unique_id=ADDRESS.lower())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_discovery_of_an_ignored_fan_aborts(hass):
    MockConfigEntry(
        domain=DOMAIN, source=config_entries.SOURCE_IGNORE, unique_id=DEVICE_ID
    ).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_discovery_of_another_device_aborts(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_BLUETOOTH},
        data=service_info(name="Atomberg"),
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "not_supported"


# --- Discovered on the network ----------------------------------------------

def dhcp(mac="34:cd:b0:00:00:01"):
    return DhcpServiceInfo(ip=WIFI_IP, hostname="atomberg", macaddress=mac.replace(":", ""))


async def test_dhcp_offers_a_fan_it_hears(hass, network):
    network.add(FakeWifiFan())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp()
    )
    assert result["step_id"] == "route"
    assert defaults(result) == {"route": "wifi"}  # found on the network
    assert result["description_placeholders"] == {"device": WIFI_LABEL}
    assert network.listeners == []  # the scan's listener is closed


async def test_dhcp_without_broadcasts_is_not_offered(hass, network):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp()
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "not_heard"


async def test_dhcp_of_an_added_fan_aborts_without_a_scan(hass, network):
    make_entry(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp()
    )
    assert result["reason"] == "already_configured" and network.starts == 0


async def test_wifi_route_reads_the_fan_and_adds_it(hass, network):
    fan = network.add(FakeWifiFan(WIFI_ONLY_ID))
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp("a1:b2:c3:d4:e5:f6")
    )
    with no_setup(), heard():
        result = await submit(hass, result, {"route": "wifi", "action": "set_up"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"series": "R1", "device_id": WIFI_ONLY_ID}  # no Bluetooth address
    assert result["options"] == {"route": "wifi"}
    assert result["result"].unique_id == WIFI_ONLY_ID
    assert fan.received == [{"read": 1}]


async def test_wifi_route_without_an_answer(hass, network):
    fan = network.add(FakeWifiFan(WIFI_ONLY_ID))
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp("a1:b2:c3:d4:e5:f6")
    )
    fan.answers = False
    result = await submit(hass, result, {"route": "wifi", "action": "set_up"})
    assert result["step_id"] == "route" and result["errors"] == {"base": "wifi_no_reply"}


async def test_blink_over_wifi(hass, network):
    fan = network.add(FakeWifiFan(WIFI_ONLY_ID))
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp("a1:b2:c3:d4:e5:f6")
    )
    result = await submit(hass, result, {"route": "wifi", "action": "identify"})
    result = await finish_progress(hass, result)
    assert result["step_id"] == "route" and result["errors"] == {}
    assert fan.received[0] == {"read": 1}
    assert [c for c in fan.received[1:] if "led" in c] == [{"led": True}, {"led": False}] * 3 + [
        {"led": False}
    ]  # put back as it was


async def test_bluetooth_route_for_a_fan_found_on_the_network(hass, network, client):
    """Found by DHCP, set up over Bluetooth: the address comes from the
    advertisement with the device_id in its name."""
    network.add(FakeWifiFan())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp()
    )
    result = await submit(hass, result, {"route": "bluetooth", "action": "set_up"})
    with heard(OTHER_FAN, service_info()), no_setup():
        result = await submit(hass, result, {"persistent": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["address"] == ADDRESS


async def test_bluetooth_route_for_a_fan_not_heard_over_bluetooth(hass, network):
    network.add(FakeWifiFan(WIFI_ONLY_ID))
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp("a1:b2:c3:d4:e5:f6")
    )
    result = await submit(hass, result, {"route": "bluetooth", "action": "set_up"})
    with heard():
        result = await submit(hass, result, {"persistent": False})
    assert result["step_id"] == "route" and result["errors"] == {"base": "not_found_bluetooth"}


async def test_heard_by_the_wifi_listener_shows_under_discovered(hass, network):
    """A fan on the Wi-Fi route keeps the listener running; another fan
    heard then is offered once, and an added one isn't."""
    from custom_components.atomberg_fan import wifi_route

    make_entry(hass)
    await wifi_route.async_acquire(hass, fan=True)
    network.add(FakeWifiFan())  # the added fan
    network.add(FakeWifiFan(WIFI_ONLY_ID), ip="192.0.2.11")
    network.broadcast()
    network.broadcast("192.0.2.11")
    network.broadcast("192.0.2.11")
    await hass.async_block_till_done(wait_background_tasks=True)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["unique_id"] for f in flows] == [WIFI_ONLY_ID]
    assert flows[0]["context"]["source"] == config_entries.SOURCE_INTEGRATION_DISCOVERY
    assert flows[0]["step_id"] == "route"
    wifi_route.async_release(hass, fan=True)


async def test_a_fan_found_both_ways_shows_once(hass, network):
    network.add(FakeWifiFan())
    await discover(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_DHCP}, data=dhcp()
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_in_progress"


# --- Select fan (Add integration) -------------------------------------------

async def test_select_fan_lists_fans_marked_by_where_they_were_heard(hass, network, client):
    network.add(FakeWifiFan())  # also heard over Bluetooth
    network.add(FakeWifiFan(WIFI_ONLY_ID), ip="192.0.2.11")
    other_device = service_info(address="AA:BB:CC:DD:EE:FF", name="Some lamp")
    result = await select_form(hass, service_info(), OTHER_FAN, other_device)
    assert fields(result) == ["device", "address"]
    assert options(result, "device") == [DEVICE_ID, "34cdb0000002", WIFI_ONLY_ID, "other"]
    assert labels(result, "device") == [
        f"{LABEL} · Bluetooth and Wi-Fi",
        "Renesa / Renesa+ / Studio+ (34:CD:B0:00:00:02) · Bluetooth",
        "Renesa / Renesa+ / Studio+ (A1:B2:C3:D4:E5:F6) · Wi-Fi",
        "Other (enter Bluetooth address below)",
    ]
    assert result["description_placeholders"] == {"ignored_note": ""}
    with heard(service_info(), OTHER_FAN):
        result = await submit(hass, result, {"device": DEVICE_ID})
    assert result["step_id"] == "route" and defaults(result) == {"route": "wifi"}
    result = await submit(hass, result, {"route": "bluetooth", "action": "set_up"})
    with no_setup():
        result = await submit(hass, result, {"persistent": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == DEVICE_ID


async def test_a_single_fan_is_preselected(hass, network):
    result = await select_form(hass, service_info())
    assert defaults(result) == {"device": DEVICE_ID}


async def test_without_fans_only_the_address_and_a_note(hass, network):
    result = await select_form(hass)
    assert fields(result) == ["address"]
    assert "No fans found" in result["description_placeholders"]["ignored_note"]


async def test_other_with_an_address(hass, network, client):
    result = await select_form(hass)
    with heard():
        result = await submit(hass, result, {"address": "not-an-address"})
    assert result["errors"] == {"address": "invalid_address"}
    with heard(), patch(f"{CF}.async_last_service_info", return_value=None):
        result = await submit(hass, result, {"address": "aa-bb-cc-dd-ee-ff"})
    assert result["errors"] == {"address": "not_found"}
    # What was entered stays in the field.
    suggested = {str(k): k.description for k in result["data_schema"].schema if str(k) == "address"}
    assert suggested["address"] == {"suggested_value": "aa-bb-cc-dd-ee-ff"}
    with patch(f"{CF}.async_last_service_info", return_value=service_info()) as lookup:
        result = await submit(hass, result, {"address": ADDRESS.lower().replace(":", "-")})
    lookup.assert_called_with(hass, ADDRESS, connectable=True)
    assert result["step_id"] == "route" and defaults(result) == {"route": "bluetooth"}
    result = await submit(hass, result, {"route": "bluetooth", "action": "set_up"})
    with no_setup():
        result = await submit(hass, result, {"persistent": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["address"] == ADDRESS


async def test_set_up_and_waiting_fans_are_not_listed(hass, network):
    make_entry(hass)  # ADDRESS is set up
    await discover(hass, OTHER_FAN)  # OTHER_FAN waits under Discovered
    result = await select_form(hass, service_info(), OTHER_FAN)
    assert fields(result) == ["address"]  # nothing left to list


async def test_a_fan_added_by_address_is_not_listed(hass, network):
    make_entry(hass, unique_id=ADDRESS.lower())
    result = await select_form(hass, service_info())
    assert fields(result) == ["address"]


async def test_ignored_fans_are_not_listed_but_noted(hass, network):
    MockConfigEntry(
        domain=DOMAIN, source=config_entries.SOURCE_IGNORE, unique_id=DEVICE_ID
    ).add_to_hass(hass)
    result = await select_form(hass, service_info(), OTHER_FAN)
    assert options(result, "device") == ["34cdb0000002", "other"]
    assert "set as ignored" in result["description_placeholders"]["ignored_note"]


async def test_an_ignored_fan_can_be_set_up_by_address(hass, network, client):
    ignored = MockConfigEntry(
        domain=DOMAIN, source=config_entries.SOURCE_IGNORE, unique_id=DEVICE_ID
    )
    ignored.add_to_hass(hass)
    result = await select_form(hass, service_info())
    with patch(f"{CF}.async_last_service_info", return_value=service_info()):
        result = await submit(hass, result, {"address": ADDRESS})
    result = await submit(hass, result, {"route": "bluetooth", "action": "set_up"})
    with no_setup():
        result = await submit(hass, result, {"persistent": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entries = hass.config_entries.async_entries(DOMAIN, include_ignore=True)
    assert [e.source for e in entries] == [config_entries.SOURCE_USER]  # replaced


async def test_a_set_up_fan_entered_by_address_stops(hass, network):
    make_entry(hass)
    result = await select_form(hass)
    with patch(f"{CF}.async_last_service_info", return_value=service_info()):
        result = await submit(hass, result, {"address": ADDRESS})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_the_select_scan_offers_nothing_under_discovered(hass, network):
    network.add(FakeWifiFan(WIFI_ONLY_ID))
    await select_form(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == [config_entries.SOURCE_USER]


# --- strings ------------------------------------------------------------------

def test_no_menu_or_progress_title_uses_a_value():
    """Home Assistant fills in values for form titles, but not for menu or
    progress titles: those steps (here only the blink's progress) have no
    title with a value."""
    source = (Path(__file__).parents[1] / "custom_components/atomberg_fan/config_flow.py").read_text()
    assert "async_show_menu" not in source  # no menus
    for step_id in ["identify"]:
        assert "{" not in STRINGS["config"]["step"].get(step_id, {}).get("title", "")


def test_translations_match_strings():
    root = Path(__file__).parents[1] / "custom_components/atomberg_fan"
    assert (root / "strings.json").read_text() == (root / "translations/en.json").read_text()


# --- Configure ----------------------------------------------------------------

async def configure(hass, entry, *steps):
    """Saved without setting the fan up (switching routes on a fan that is
    set up, and the reload, are in test_wifi)."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    for data in steps:
        result = await hass.config_entries.options.async_configure(result["flow_id"], data)
    return result


async def test_configure_opens_on_the_route_in_use(hass, emitter):
    entry = make_entry(hass, {"route": "wifi"})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert fields(result) == ["route"] and defaults(result) == {"route": "wifi"}
    assert options(result, "route") == ["bluetooth", "wifi", "infrared"]
    assert_placeholders(result, "options")


async def test_configure_without_a_route_saved(hass):
    """A fan added before routes were chosen: Bluetooth, as it was set up."""
    entry = make_entry(hass, {"persistent": True})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert defaults(result) == {"route": "bluetooth"}


async def test_configure_bluetooth_and_stay_connected(hass):
    entry = make_entry(hass, {"route": "wifi"})
    result = await configure(hass, entry, {"route": "bluetooth"}, {"persistent": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"route": "bluetooth", "persistent": True}


async def test_configure_stay_connected_shows_what_is_saved(hass):
    entry = make_entry(hass, {"route": "bluetooth", "persistent": True})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"route": "bluetooth"})
    assert result["step_id"] == "bluetooth" and defaults(result) == {"persistent": True}


async def test_configure_wifi_has_no_settings(hass):
    entry = make_entry(hass, {"route": "bluetooth", "persistent": True})
    result = await configure(hass, entry, {"route": "wifi"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"route": "wifi"}


async def test_configure_infrared_and_its_devices(hass, emitter):
    receiver = er.async_get(hass).async_get_or_create(
        "infrared", "esphome", "rx1", suggested_object_id="hall_receiver",
        original_device_class="receiver",
    )
    entry = make_entry(hass)
    await configure(
        hass, entry, {"route": "infrared"},
        {"ir_emitter": emitter.entity_id, "ir_receiver": receiver.entity_id},
    )
    assert entry.options == {"route": "infrared", "ir_emitter": emitter.id, "ir_receiver": receiver.id}
    # Opened again: the devices saved are filled in.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"route": "infrared"})
    assert result["step_id"] == "infrared"
    assert defaults(result) == {"ir_emitter": emitter.entity_id}
    suggested = {str(k): k.description for k in result["data_schema"].schema if str(k) == "ir_receiver"}
    assert suggested["ir_receiver"] == {"suggested_value": receiver.entity_id}

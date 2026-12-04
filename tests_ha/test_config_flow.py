"""Config and options flows: the Set up fan and Select fan forms."""
import json
from pathlib import Path
import re
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest

from custom_components.atomberg_fan.const import DOMAIN

from .conftest import ADDRESS, make_entry, service_info

CF = "custom_components.atomberg_fan.config_flow"
LABEL = f"Renesa / Renesa+ / Studio+ ({ADDRESS})"
OTHER_FAN = service_info(address="34:CD:B0:00:00:02", name="Atomberg_R1_34cdb0000000")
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


def _has_default(key):
    import voluptuous as vol

    return key.default is not vol.UNDEFINED


def fields(result):
    return [str(k) for k in result["data_schema"].schema]


def assert_placeholders(result):
    """Every value the form's title and text use is given."""
    step = STRINGS["config"]["step"][result["step_id"]]
    needed = set(re.findall(r"{(\w+)}", step.get("title", "") + step.get("description", "")))
    assert needed == set(result["description_placeholders"] or {})


async def discover(hass, info=None):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=info or service_info()
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "confirm"
    assert_placeholders(result)
    return result


async def submit(hass, result, data):
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def finish_progress(hass, result):
    while result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    return result


async def select_form(hass, *infos):
    with heard(*infos):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    assert_placeholders(result)
    return result


# --- Set up fan (discovered) ------------------------------------------------

async def test_set_up_fan_form(hass):
    result = await discover(hass)
    assert result["description_placeholders"] == {"device": LABEL}
    assert fields(result) == ["action"]
    assert options(result, "action") == ["setup_on_demand", "setup_persistent", "identify"]
    flow = hass.config_entries.flow.async_get(result["flow_id"])
    assert flow["context"]["title_placeholders"] == {"name": LABEL}
    assert flow["context"]["unique_id"] == ADDRESS.lower()


@pytest.mark.parametrize(
    ("action", "persistent"), [("setup_on_demand", False), ("setup_persistent", True)]
)
async def test_discovered_fan_is_added_as_chosen(hass, client, action, persistent):
    result = await discover(hass)
    with no_setup():
        result = await submit(hass, result, {"action": action})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Renesa / Renesa+ / Studio+"
    assert result["data"] == {"address": ADDRESS, "series": "R1", "device_id": "34cdb0c8cd24"}
    assert result["options"] == {"persistent": persistent}
    assert result["result"].unique_id == ADDRESS.lower()
    assert not client.is_connected  # link dropped after the check


async def test_setup_errors_show_on_the_form(hass, client):
    client.fail_connect = True
    result = await discover(hass)
    result = await submit(hass, result, {"action": "setup_on_demand"})
    assert result["step_id"] == "confirm"
    assert result["errors"] == {"base": "cannot_connect"}
    assert_placeholders(result)
    client.fail_connect = False
    with no_setup():
        result = await submit(hass, result, {"action": "setup_on_demand"})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_blink_returns_to_the_form_with_no_mode_chosen(hass, client):
    result = await discover(hass)
    result = await submit(hass, result, {"action": "identify"})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["progress_action"] == "identifying"
    result = await finish_progress(hass, result)
    assert result["step_id"] == "confirm" and result["errors"] == {}
    assert_placeholders(result)
    assert [str(k) for k in result["data_schema"].schema if _has_default(k)] == []
    assert client.writes == [{"led": True}, {"led": False}] * 3
    assert not client.flags & 0x20  # LEDs left as they were


async def test_failed_blink_shows_an_error(hass, client):
    client.fail_connect = True
    result = await discover(hass)
    result = await finish_progress(hass, await submit(hass, result, {"action": "identify"}))
    assert result["step_id"] == "confirm"
    assert result["errors"] == {"base": "identify_failed"}


async def test_discovery_of_a_configured_fan_aborts(hass):
    make_entry(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_discovery_of_an_ignored_fan_aborts(hass):
    MockConfigEntry(
        domain=DOMAIN, source=config_entries.SOURCE_IGNORE, unique_id=ADDRESS.lower()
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


# --- Select fan (Add integration) -------------------------------------------

async def test_select_fan_form_lists_fans_and_other(hass, client):
    other_device = service_info(address="AA:BB:CC:DD:EE:FF", name="Some lamp")
    result = await select_form(hass, service_info(), OTHER_FAN, other_device)
    assert fields(result) == ["device", "address", "action"]
    assert options(result, "device") == [ADDRESS, OTHER_FAN.address, "other"]
    assert result["description_placeholders"] == {"ignored_note": ""}
    with heard(service_info(), OTHER_FAN), no_setup():
        result = await submit(hass, result, {"device": ADDRESS, "action": "setup_persistent"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == {"persistent": True}
    assert result["result"].unique_id == ADDRESS.lower()


async def test_a_single_fan_is_preselected(hass):
    result = await select_form(hass, service_info())
    defaults = {str(k): k.default() for k in result["data_schema"].schema if str(k) == "device"}
    assert defaults == {"device": ADDRESS}


async def test_without_fans_only_the_address(hass):
    result = await select_form(hass)
    assert fields(result) == ["address", "action"]


async def test_other_with_an_address(hass, client):
    result = await select_form(hass)
    with heard():
        result = await submit(hass, result, {"address": "not-an-address", "action": "setup_on_demand"})
    assert result["errors"] == {"address": "invalid_address"}
    with heard(), patch(f"{CF}.async_last_service_info", return_value=None):
        result = await submit(hass, result, {"address": "aa-bb-cc-dd-ee-ff", "action": "setup_on_demand"})
    assert result["errors"] == {"address": "not_found"}
    # What was entered stays in the field.
    suggested = {str(k): k.description for k in result["data_schema"].schema if str(k) == "address"}
    assert suggested["address"] == {"suggested_value": "aa-bb-cc-dd-ee-ff"}
    with patch(f"{CF}.async_last_service_info", return_value=service_info()) as lookup, no_setup():
        result = await submit(hass, result, {"address": ADDRESS.lower().replace(":", "-"), "action": "setup_on_demand"})
    lookup.assert_called_with(hass, ADDRESS, connectable=True)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["address"] == ADDRESS


async def test_blink_from_the_select_form_keeps_the_fan_not_the_mode(hass, client):
    result = await select_form(hass, service_info(), OTHER_FAN)
    with heard(service_info(), OTHER_FAN):
        result = await submit(hass, result, {"device": ADDRESS, "action": "identify"})
        result = await finish_progress(hass, result)
    assert result["step_id"] == "user" and result["errors"] == {}
    defaults = {str(k): k.default() for k in result["data_schema"].schema if _has_default(k)}
    assert defaults == {"device": ADDRESS}
    assert client.writes == [{"led": True}, {"led": False}] * 3


async def test_set_up_and_waiting_fans_are_not_listed(hass):
    make_entry(hass)  # ADDRESS is set up
    await discover(hass, OTHER_FAN)  # OTHER_FAN waits under Discovered
    result = await select_form(hass, service_info(), OTHER_FAN)
    assert fields(result) == ["address", "action"]  # nothing left to list


async def test_ignored_fans_are_not_listed_but_noted(hass):
    MockConfigEntry(
        domain=DOMAIN, source=config_entries.SOURCE_IGNORE, unique_id=ADDRESS.lower()
    ).add_to_hass(hass)
    result = await select_form(hass, service_info(), OTHER_FAN)
    assert options(result, "device") == [OTHER_FAN.address, "other"]
    assert "set as ignored" in result["description_placeholders"]["ignored_note"]


async def test_an_ignored_fan_can_be_set_up_by_address(hass, client):
    ignored = MockConfigEntry(
        domain=DOMAIN, source=config_entries.SOURCE_IGNORE, unique_id=ADDRESS.lower()
    )
    ignored.add_to_hass(hass)
    result = await select_form(hass, service_info())
    with patch(f"{CF}.async_last_service_info", return_value=service_info()), no_setup():
        result = await submit(hass, result, {"address": ADDRESS, "action": "setup_on_demand"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entries = hass.config_entries.async_entries(DOMAIN, include_ignore=True)
    assert [e.source for e in entries] == [config_entries.SOURCE_USER]  # replaced


async def test_a_set_up_fan_entered_by_address_stops(hass):
    make_entry(hass)
    result = await select_form(hass)
    with patch(f"{CF}.async_last_service_info", return_value=service_info()):
        result = await submit(hass, result, {"address": ADDRESS, "action": "setup_on_demand"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


# --- strings ------------------------------------------------------------------

def test_no_menu_or_progress_title_uses_a_value():
    """Home Assistant fills in values for form titles, but not for menu or
    progress titles: those steps (here only the blink's progress) have no
    title with a value."""
    source = (Path(__file__).parents[1] / "custom_components/atomberg_fan/config_flow.py").read_text()
    assert "async_show_menu" not in source  # no menus
    progress_steps = ["identify"]
    for step_id in progress_steps:
        assert "{" not in STRINGS["config"]["step"].get(step_id, {}).get("title", "")


# --- Configure ----------------------------------------------------------------

async def test_configure_changes_stay_connected(hass):
    entry = make_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    with patch.object(hass.config_entries, "async_reload"):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"persistent": True}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {"persistent": True}

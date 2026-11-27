"""Config flow: add a fan found over Bluetooth, picked from a list, or by its address.

A discovered fan gets the Set up fan form; Add integration gets the Select fan
form. Both end in the same choice: set it up to connect when needed or to stay
connected, or blink the fan's LEDs first to find it.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from bleak.exc import BleakError
import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .aioatombergfan import AtombergError, AtombergFan, parse_advert_name
from .aioatombergfan.const import NAME_PREFIX
from .const import CONF_DEVICE_ID, CONF_PERSISTENT, CONF_SERIES, DOMAIN, model_name

_LOGGER = logging.getLogger(__name__)

# The Select fan form's fields: a heard fan, or Other and an address.
CONF_DEVICE = "device"
OTHER = "other"
# Both forms' choice: a connection mode, or blink the LEDs first.
CONF_ACTION = "action"
IDENTIFY = "identify"
SETUP_ON_DEMAND = "setup_on_demand"
SETUP_PERSISTENT = "setup_persistent"
ACTIONS = [SETUP_ON_DEMAND, SETUP_PERSISTENT, IDENTIFY]
# A line of its own in the Select fan form's text, when an ignored fan is heard.
_IGNORED_NOTE = "\n\nNote: some fans are set as ignored in the Devices & Services menu"
_MAC_RE = re.compile(r"([0-9a-f]{2}:){5}[0-9a-f]{2}")


def _label(info: BluetoothServiceInfoBleak) -> str:
    """"Renesa (34:CD:B0:C8:CD:26)": the model and the address."""
    parsed = parse_advert_name(info.name)
    return f"{model_name(parsed[1] if parsed else None)} ({info.address})"


def _action_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=ACTIONS, mode=SelectSelectorMode.LIST, translation_key=CONF_ACTION
        )
    )


class AtombergFanConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one fan per entry."""

    VERSION = 1

    def __init__(self) -> None:
        self._info: BluetoothServiceInfoBleak | None = None
        self._listed: dict[str, BluetoothServiceInfoBleak] = {}
        self._form_values: dict[str, Any] = {}
        self._origin = "user"  # the form an action was chosen on
        self._identify_task: asyncio.Task[str | None] | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> AtombergFanOptionsFlow:
        return AtombergFanOptionsFlow()

    # --- Discovered fan: the Set up fan form

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """A fan Home Assistant heard advertising (not one set up or ignored)."""
        if parse_advert_name(discovery_info.name) is None:
            return self.async_abort(reason="not_supported")
        await self.async_set_unique_id(format_mac(discovery_info.address))
        self._abort_if_unique_id_configured()
        self._info = discovery_info
        self.context["title_placeholders"] = {"name": _label(discovery_info)}
        self._set_confirm_only()
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Blink its LEDs, or set it up to connect when needed or stay connected."""
        if user_input is not None:
            self._form_values = dict(user_input)
            self._origin = "confirm"
            return await self._async_act(user_input[CONF_ACTION])
        return self._show_confirm_form()

    def _show_confirm_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        assert self._info is not None
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({self._action_key(): _action_selector()}),
            description_placeholders={"device": _label(self._info)},
            errors=errors or {},
        )

    # --- Add integration: the Select fan form

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """A fan in range, or Other and its address."""
        if user_input is not None:
            self._form_values = dict(user_input)
            self._origin = "user"
            choice = user_input.get(CONF_DEVICE, OTHER)
            if choice == OTHER:
                # format_mac returns anything it can't parse unchanged.
                address = format_mac(str(user_input.get(CONF_ADDRESS, "")).strip())
                if not _MAC_RE.fullmatch(address):
                    return self._show_user_form({CONF_ADDRESS: "invalid_address"})
                info = async_last_service_info(self.hass, address.upper(), connectable=True)
                if info is None:
                    return self._show_user_form({CONF_ADDRESS: "not_found"})
            elif (info := self._listed.get(choice)) is None:
                return self._show_user_form()  # no longer heard: show the list again
            self._info = info
            return await self._async_act(user_input[CONF_ACTION])
        return self._show_user_form()

    def _selectable(self) -> tuple[list[BluetoothServiceInfoBleak], bool]:
        """Fans heard that aren't set up, ignored or already waiting under
        Discovered; and whether any ignored one is heard (for the note)."""
        configured = self._async_current_ids(include_ignore=False)
        ignored = self._async_current_ids() - configured
        waiting = {
            flow["context"].get("unique_id")
            for flow in self._async_in_progress(include_uninitialized=True)
        }
        fans = []
        ignored_heard = False
        for info in async_discovered_service_info(self.hass, connectable=True):
            if not (info.name or "").startswith(NAME_PREFIX):
                continue
            unique_id = format_mac(info.address)
            if unique_id in ignored:
                ignored_heard = True
            elif unique_id not in configured and unique_id not in waiting:
                fans.append(info)
        return fans, ignored_heard

    def _show_user_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        """The list (when there are fans), the address and the choice, keeping
        what was picked or entered before a blink or an error."""
        fans, ignored_heard = self._selectable()
        self._listed = {info.address: info for info in fans}
        previous = self._form_values
        schema: dict[Any, Any] = {}
        if fans:
            options = [SelectOptionDict(value=info.address, label=_label(info)) for info in fans]
            options.append(SelectOptionDict(value=OTHER, label="Other (enter address below)"))
            default = previous.get(CONF_DEVICE)
            if default not in {option["value"] for option in options}:
                # Picked already when there's only one fan.
                default = fans[0].address if len(fans) == 1 else None
            key = vol.Required(CONF_DEVICE, default=default) if default else vol.Required(CONF_DEVICE)
            schema[key] = SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
            )
        schema[
            vol.Optional(CONF_ADDRESS, description={"suggested_value": previous.get(CONF_ADDRESS)})
        ] = TextSelector()
        schema[self._action_key()] = _action_selector()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(schema),
            description_placeholders={"ignored_note": _IGNORED_NOTE if ignored_heard else ""},
            errors=errors or {},
        )

    # --- shared

    def _action_key(self) -> vol.Required:
        """The choice; nothing picked at first, then what was picked last."""
        previous = self._form_values.get(CONF_ACTION)
        return vol.Required(CONF_ACTION, default=previous) if previous else vol.Required(CONF_ACTION)

    def _show_origin_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        if self._origin == "confirm":
            return self._show_confirm_form(errors)
        return self._show_user_form(errors)

    async def _async_act(self, action: str) -> ConfigFlowResult:
        assert self._info is not None
        if action == IDENTIFY:
            return await self.async_step_identify()
        # An ignored fan entered by address is set up: Home Assistant replaces
        # the ignored entry. A fan that is set up stops here.
        await self.async_set_unique_id(format_mac(self._info.address), raise_on_progress=False)
        self._abort_if_unique_id_configured()
        fan_or_error = await self._async_check(self._info)
        if isinstance(fan_or_error, str):
            return self._show_origin_form({"base": fan_or_error})
        parsed = parse_advert_name(self._info.name)
        return self.async_create_entry(
            title=model_name(fan_or_error.series),
            data={
                CONF_ADDRESS: self._info.address,
                CONF_SERIES: fan_or_error.series,
                CONF_DEVICE_ID: parsed[0] if parsed else None,
            },
            options={CONF_PERSISTENT: action == SETUP_PERSISTENT},
        )

    async def _async_check(self, info: BluetoothServiceInfoBleak) -> AtombergFan | str:
        """Read the fan once; return it, or an error key."""
        parsed = parse_advert_name(info.name)
        fan = AtombergFan(info.device, parsed[1] if parsed else None)
        try:
            state = await fan.async_refresh(user=True)
        except (AtombergError, BleakError, TimeoutError):
            _LOGGER.debug("Could not read %s", info.address, exc_info=True)
            return "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error reading %s", info.address)
            return "unknown"
        finally:
            await fan.async_disconnect()
        if state is None:
            return "no_reply"
        return fan

    # --- Blink its LEDs only

    async def async_step_identify(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._info is not None
        if self._identify_task is None:
            self._identify_task = self.hass.async_create_task(self._async_identify(self._info))
        if self._identify_task.done():
            return self.async_show_progress_done(next_step_id="identify_done")
        return self.async_show_progress(
            step_id="identify",
            progress_action="identifying",
            progress_task=self._identify_task,
        )

    async def async_step_identify_done(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Back to the form the blink was chosen on: the fan and address as
        they were, no connection mode chosen."""
        assert self._identify_task is not None
        error = self._identify_task.result()
        self._identify_task = None
        self._form_values.pop(CONF_ACTION, None)
        return self._show_origin_form({"base": error} if error else None)

    async def _async_identify(self, info: BluetoothServiceInfoBleak) -> str | None:
        parsed = parse_advert_name(info.name)
        fan = AtombergFan(info.device, parsed[1] if parsed else None)
        try:
            await fan.identify()
        except Exception as err:  # noqa: BLE001 - unreachable or no answer
            _LOGGER.debug("Couldn't blink %s: %s", info.address, err)
            return "identify_failed"
        finally:
            await fan.async_disconnect()
        return None

    @callback
    def async_remove(self) -> None:
        """Stop a blink if the dialog is closed while it runs."""
        if self._identify_task is not None:
            self._identify_task.cancel()


class AtombergFanOptionsFlow(OptionsFlow):
    """Stay connected, or connect when needed."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_PERSISTENT,
                        default=self.config_entry.options.get(CONF_PERSISTENT, False),
                    ): bool
                }
            ),
        )

"""Config flow: add a fan found over Bluetooth or on the network, picked from
a list, or entered by its Bluetooth address; and Configure, for its route.

Every way in ends in the same two steps: the route (Bluetooth, Wi-Fi, or
Infrared when Home Assistant has an infrared emitter), preselected to where
the fan was found, with Identify over that route; then that route's own
settings (Stay connected for Bluetooth; the emitter and receiver for
Infrared; none for Wi-Fi). Configure opens the same two steps.

A fan is identified by its device_id (its Wi-Fi MAC address, also part of its
Bluetooth name), whichever way it was found, so it shows once.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import re
from typing import Any

from bleak.exc import BleakError
import probatio as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
)
from homeassistant.components.infrared import DOMAIN as INFRARED_DOMAIN, InfraredDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

from .aioatombergfan import (
    AtombergError,
    AtombergFan,
    AtombergWifiFan,
    WifiMessage,
    parse_advert_name,
)
from .aioatombergfan.wifi import format_device_id, normalize_device_id
from .const import (
    CONF_DEVICE_ID,
    CONF_IR_EMITTER,
    CONF_IR_RECEIVER,
    CONF_PERSISTENT,
    CONF_ROUTE,
    CONF_SERIES,
    DOMAIN,
    ROUTE_BLUETOOTH,
    ROUTE_INFRARED,
    ROUTE_WIFI,
    WIFI_SCAN_SECONDS,
    entry_route,
    model_name,
)
from . import wifi_route

_LOGGER = logging.getLogger(__name__)

# The Select fan form's fields: a fan found, or Other and a Bluetooth address.
CONF_DEVICE = "device"
OTHER = "other"
# The route step's choice: set up, or blink the LEDs first.
CONF_ACTION = "action"
SET_UP = "set_up"
IDENTIFY = "identify"
ACTIONS = [SET_UP, IDENTIFY]
# Lines of their own in the Select fan form's text.
_IGNORED_NOTE = "\n\nNote: some fans are set as ignored in the Devices & Services menu"
_NO_FANS_NOTE = "\n\nNo fans found nearby or on your network: enter a Bluetooth address below."
_MAC_RE = re.compile(r"([0-9a-f]{2}:){5}[0-9a-f]{2}")


@dataclass
class _Found:
    """A fan found over Bluetooth, on the network, or both."""

    device_id: str | None
    series: str | None = None
    bluetooth: BluetoothServiceInfoBleak | None = None
    wifi: WifiMessage | None = None

    @property
    def label(self) -> str:
        """"Renesa (34:CD:B0:00:00:01)": the model and the Bluetooth address,
        or the Wi-Fi MAC address for a fan found only on the network."""
        if self.bluetooth is not None:
            address = self.bluetooth.address
        else:
            address = format_device_id(self.device_id or "")
        return f"{model_name(self.series)} ({address})"

    @property
    def marks(self) -> str:
        if self.bluetooth is not None and self.wifi is not None:
            return "Bluetooth and Wi-Fi"
        return "Bluetooth" if self.bluetooth is not None else "Wi-Fi"


def _from_bluetooth(info: BluetoothServiceInfoBleak) -> _Found:
    parsed = parse_advert_name(info.name)
    return _Found(
        device_id=normalize_device_id(parsed[0]) if parsed else None,
        series=parsed[1] if parsed else None,
        bluetooth=info,
    )


def _emitters(hass: HomeAssistant) -> bool:
    """Home Assistant has an infrared emitter."""
    return any(
        entry.domain == INFRARED_DOMAIN
        and (entry.device_class or entry.original_device_class) == InfraredDeviceClass.EMITTER
        for entry in er.async_get(hass).entities.values()
    )


def _routes(hass: HomeAssistant, current: str | None = None) -> list[str]:
    routes = [ROUTE_BLUETOOTH, ROUTE_WIFI]
    if _emitters(hass) or current == ROUTE_INFRARED:
        routes.append(ROUTE_INFRARED)
    return routes


def _route_selector(routes: list[str]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=routes, mode=SelectSelectorMode.LIST, translation_key=CONF_ROUTE)
    )


def _action_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(options=ACTIONS, mode=SelectSelectorMode.LIST, translation_key=CONF_ACTION)
    )


def _bluetooth_schema(persistent: bool) -> vol.Schema:
    return vol.Schema({vol.Required(CONF_PERSISTENT, default=persistent): bool})


def _entity_id(hass: HomeAssistant, registry_id: str | None) -> str | None:
    if not registry_id:
        return None
    entry = er.async_get(hass).async_get(registry_id)
    return entry.entity_id if entry is not None else None


def _registry_id(hass: HomeAssistant, entity_id: str | None) -> str | None:
    """Saved by entity registry id, so a rename keeps it."""
    if not entity_id:
        return None
    entry = er.async_get(hass).async_get(entity_id)
    return entry.id if entry is not None else None


def _infrared_schema(hass: HomeAssistant, emitter: str | None, receiver: str | None) -> vol.Schema:
    emitter_id = _entity_id(hass, emitter)
    receiver_id = _entity_id(hass, receiver)
    emitter_key = (
        vol.Required(CONF_IR_EMITTER, default=emitter_id) if emitter_id else vol.Required(CONF_IR_EMITTER)
    )
    receiver_key = vol.Optional(CONF_IR_RECEIVER, description={"suggested_value": receiver_id})
    return vol.Schema(
        {
            emitter_key: EntitySelector(
                EntitySelectorConfig(domain=INFRARED_DOMAIN, device_class=InfraredDeviceClass.EMITTER)
            ),
            receiver_key: EntitySelector(
                EntitySelectorConfig(domain=INFRARED_DOMAIN, device_class=InfraredDeviceClass.RECEIVER)
            ),
        }
    )


def _infrared_options(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, Any]:
    options: dict[str, Any] = {CONF_ROUTE: ROUTE_INFRARED}
    if emitter := _registry_id(hass, user_input.get(CONF_IR_EMITTER)):
        options[CONF_IR_EMITTER] = emitter
    if receiver := _registry_id(hass, user_input.get(CONF_IR_RECEIVER)):
        options[CONF_IR_RECEIVER] = receiver
    return options


class AtombergFanConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one fan per entry."""

    VERSION = 1

    def __init__(self) -> None:
        self._found: _Found | None = None
        self._listed: dict[str, _Found] = {}
        self._wifi_heard: dict[str, WifiMessage] | None = None  # the Select fan form's scan
        self._form_values: dict[str, Any] = {}
        self._route: str = ROUTE_BLUETOOTH
        self._identify_task: asyncio.Task[str | None] | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> AtombergFanOptionsFlow:
        return AtombergFanOptionsFlow()

    # --- Discovered fans

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """A fan Home Assistant heard advertising (not one set up or ignored)."""
        found = _from_bluetooth(discovery_info)
        if found.device_id is None:
            return self.async_abort(reason="not_supported")
        if format_mac(discovery_info.address) in self._async_current_ids():
            return self.async_abort(reason="already_configured")  # added by address, not yet moved
        return await self._async_discovered(found)

    async def async_step_dhcp(self, discovery_info: DhcpServiceInfo) -> ConfigFlowResult:
        """A device named atomberg joined the network: offered only once its
        broadcasts are heard (another product by the same maker isn't)."""
        device_id = normalize_device_id(discovery_info.macaddress)
        await self.async_set_unique_id(device_id)
        self._abort_if_unique_id_configured()
        heard = await wifi_route.async_scan(self.hass, WIFI_SCAN_SECONDS)
        if (message := heard.get(device_id)) is None:
            return self.async_abort(reason="not_heard")
        return await self._async_discovered(_Found(device_id, message.series, wifi=message))

    async def async_step_integration_discovery(
        self, discovery_info: dict[str, Any]
    ) -> ConfigFlowResult:
        """A fan heard on the network by the Wi-Fi listener."""
        message = WifiMessage(
            device_id=normalize_device_id(discovery_info["device_id"]),
            ip=discovery_info["ip"],
            series=discovery_info.get("series"),
        )
        return await self._async_discovered(_Found(message.device_id, message.series, wifi=message))

    async def _async_discovered(self, found: _Found) -> ConfigFlowResult:
        assert found.device_id is not None
        await self.async_set_unique_id(found.device_id)
        self._abort_if_unique_id_configured()
        self._found = found
        self.context["title_placeholders"] = {"name": found.label}
        self._route = ROUTE_WIFI if found.wifi is not None else ROUTE_BLUETOOTH
        return await self.async_step_route()

    # --- Add integration: the Select fan form

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """A fan found nearby or on the network, or Other and its address."""
        if user_input is not None:
            self._form_values = dict(user_input)
            choice = user_input.get(CONF_DEVICE, OTHER)
            found: _Found | None
            if choice == OTHER:
                # format_mac returns anything it can't parse unchanged.
                address = format_mac(str(user_input.get(CONF_ADDRESS, "")).strip())
                if not _MAC_RE.fullmatch(address):
                    return self._show_user_form({CONF_ADDRESS: "invalid_address"})
                info = async_last_service_info(self.hass, address.upper(), connectable=True)
                if info is None:
                    return self._show_user_form({CONF_ADDRESS: "not_found"})
                found = _from_bluetooth(info)
                if found.device_id is None:
                    return self._show_user_form({CONF_ADDRESS: "not_found"})
            elif (found := self._listed.get(choice)) is None:
                return self._show_user_form()  # no longer heard: show the list again
            assert found.device_id is not None
            # An ignored fan entered by address is set up: Home Assistant
            # replaces the ignored entry. A fan that is set up stops here.
            await self.async_set_unique_id(found.device_id, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._found = found
            self._form_values = {}
            self._route = ROUTE_WIFI if found.wifi is not None else ROUTE_BLUETOOTH
            return await self.async_step_route()
        if self._wifi_heard is None:
            self._wifi_heard = await wifi_route.async_scan(self.hass, WIFI_SCAN_SECONDS)
        return self._show_user_form()

    def _selectable(self) -> tuple[list[_Found], bool]:
        """Fans found that aren't set up, ignored or already waiting under
        Discovered; and whether any ignored one is found (for the note)."""
        configured = self._async_current_ids(include_ignore=False)
        ignored = self._async_current_ids() - configured
        waiting = {
            flow["context"].get("unique_id")
            for flow in self._async_in_progress(include_uninitialized=True)
        }
        by_id: dict[str, _Found] = {}
        ignored_heard = False
        found: _Found | None
        for info in async_discovered_service_info(self.hass, connectable=True):
            found = _from_bluetooth(info)
            if found.device_id is None:
                continue
            if format_mac(info.address) in configured:
                continue  # added by address, not yet moved to its device_id
            by_id[found.device_id] = found
        for device_id, message in (self._wifi_heard or {}).items():
            if (found := by_id.get(device_id)) is not None:
                found.wifi = message
            else:
                by_id[device_id] = _Found(device_id, message.series, wifi=message)
        fans = []
        for device_id, found in by_id.items():
            if device_id in ignored:
                ignored_heard = True
            elif device_id not in configured and device_id not in waiting:
                fans.append(found)
        return fans, ignored_heard

    def _show_user_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        """The list (when there are fans) and the address, keeping what was
        picked or entered before an error."""
        fans, ignored_heard = self._selectable()
        self._listed = {found.device_id: found for found in fans if found.device_id}
        previous = self._form_values
        schema: dict[Any, Any] = {}
        if fans:
            options = [
                SelectOptionDict(value=found.device_id or "", label=f"{found.label} · {found.marks}")
                for found in fans
            ]
            options.append(SelectOptionDict(value=OTHER, label="Other (enter Bluetooth address below)"))
            default = previous.get(CONF_DEVICE)
            if default not in {option["value"] for option in options}:
                # Picked already when there's only one fan.
                default = fans[0].device_id if len(fans) == 1 else None
            key = vol.Required(CONF_DEVICE, default=default) if default else vol.Required(CONF_DEVICE)
            schema[key] = SelectSelector(
                SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
            )
        schema[
            vol.Optional(CONF_ADDRESS, description={"suggested_value": previous.get(CONF_ADDRESS)})
        ] = TextSelector()
        notes = (_IGNORED_NOTE if ignored_heard else "") + ("" if fans else _NO_FANS_NOTE)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(schema),
            description_placeholders={"ignored_note": notes},
            errors=errors or {},
        )

    # --- Step 1: the route, and Identify

    async def async_step_route(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._route = user_input[CONF_ROUTE]
            if user_input[CONF_ACTION] == IDENTIFY:
                if self._route == ROUTE_INFRARED:
                    return self._show_route_form({"base": "identify_route"})
                return await self.async_step_identify()
            if self._route == ROUTE_BLUETOOTH:
                return await self.async_step_bluetooth_settings()
            if self._route == ROUTE_INFRARED:
                return await self.async_step_infrared_settings()
            return await self._async_finish({CONF_ROUTE: ROUTE_WIFI})
        return self._show_route_form()

    def _show_route_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        assert self._found is not None
        routes = _routes(self.hass)
        if self._route not in routes:
            self._route = ROUTE_BLUETOOTH
        return self.async_show_form(
            step_id="route",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ROUTE, default=self._route): _route_selector(routes),
                    vol.Required(CONF_ACTION): _action_selector(),
                }
            ),
            description_placeholders={"device": self._found.label},
            errors=errors or {},
        )

    # --- Step 2: the route's own settings

    async def async_step_bluetooth_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self._async_finish(
                {CONF_ROUTE: ROUTE_BLUETOOTH, CONF_PERSISTENT: user_input[CONF_PERSISTENT]}
            )
        return self.async_show_form(step_id="bluetooth_settings", data_schema=_bluetooth_schema(False))

    async def async_step_infrared_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return await self._async_finish(_infrared_options(self.hass, user_input))
        return self.async_show_form(
            step_id="infrared_settings", data_schema=_infrared_schema(self.hass, None, None)
        )

    # --- shared

    def _bluetooth_info(self) -> BluetoothServiceInfoBleak | None:
        """The fan's latest advertisement: as found, or by its device_id."""
        assert self._found is not None
        if self._found.bluetooth is not None:
            return self._found.bluetooth
        for info in async_discovered_service_info(self.hass, connectable=True):
            found = _from_bluetooth(info)
            if found.device_id is not None and found.device_id == self._found.device_id:
                self._found.bluetooth = info
                return info
        return None

    async def _async_finish(self, options: dict[str, Any]) -> ConfigFlowResult:
        """Read the fan once by its route (not Infrared), then add it."""
        found = self._found
        assert found is not None and found.device_id is not None
        series = found.series
        info: BluetoothServiceInfoBleak | None = None
        if options[CONF_ROUTE] == ROUTE_BLUETOOTH:
            info = self._bluetooth_info()
            if info is None:
                return self._show_route_form({"base": "not_found_bluetooth"})
            result = await self._async_check_bluetooth(info)
            if isinstance(result, str):
                return self._show_route_form({"base": result})
            series = result.series or series
        elif options[CONF_ROUTE] == ROUTE_WIFI:
            wifi_fan = await self._async_check_wifi()
            if wifi_fan is None:
                return self._show_route_form({"base": "wifi_no_reply"})
            series = wifi_fan.series or series
        else:
            info = self._bluetooth_info()
        data: dict[str, Any] = {CONF_SERIES: series, CONF_DEVICE_ID: found.device_id}
        if info is not None:
            data[CONF_ADDRESS] = info.address
        return self.async_create_entry(title=model_name(series), data=data, options=options)

    async def _async_check_bluetooth(self, info: BluetoothServiceInfoBleak) -> AtombergFan | str:
        """Read the fan once over Bluetooth; return it, or an error key."""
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

    async def _async_wifi_fan(self) -> AtombergWifiFan | None:
        """A Wi-Fi fan on the shared listener, primed with the message the fan
        was found by; None if the fan isn't heard on the network. Call
        _release_wifi_fan when done with it."""
        assert self._found is not None and self._found.device_id is not None
        message = self._found.wifi
        if message is None:
            heard = await wifi_route.async_scan(self.hass, WIFI_SCAN_SECONDS)
            if (message := heard.get(self._found.device_id)) is None:
                return None
            self._found.wifi = message
        try:
            listener = await wifi_route.async_acquire(self.hass)
        except OSError:
            return None
        fan = AtombergWifiFan(self._found.device_id, self._found.series, listener=listener)
        fan.handle_message(message)
        fan.start()
        return fan

    def _release_wifi_fan(self, fan: AtombergWifiFan) -> None:
        fan.stop()
        wifi_route.async_release(self.hass)

    async def _async_check_wifi(self) -> AtombergWifiFan | None:
        """Read the fan once over Wi-Fi; return it, or None if it didn't answer."""
        if (fan := await self._async_wifi_fan()) is None:
            return None
        try:
            state = await fan.async_refresh(user=True)
        except AtombergError:
            _LOGGER.debug("Could not read %s over Wi-Fi", fan.address, exc_info=True)
            return None
        finally:
            self._release_wifi_fan(fan)
        return fan if state is not None else None

    # --- Blink its LEDs only

    async def async_step_identify(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._identify_task is None:
            self._identify_task = self.hass.async_create_task(self._async_identify())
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
        """Back to the route step, with the route as it was."""
        assert self._identify_task is not None
        error = self._identify_task.result()
        self._identify_task = None
        return self._show_route_form({"base": error} if error else None)

    async def _async_identify(self) -> str | None:
        if self._route == ROUTE_WIFI:
            if (fan := await self._async_wifi_fan()) is None:
                return "wifi_no_reply"
            try:
                await fan.identify()
            except Exception as err:  # noqa: BLE001 - not heard or no answer
                _LOGGER.debug("Couldn't blink %s over Wi-Fi: %s", fan.address, err)
                return "identify_failed"
            finally:
                self._release_wifi_fan(fan)
            return None
        info = self._bluetooth_info()
        if info is None:
            return "not_found_bluetooth"
        parsed = parse_advert_name(info.name)
        bt_fan = AtombergFan(info.device, parsed[1] if parsed else None)
        try:
            await bt_fan.identify()
        except Exception as err:  # noqa: BLE001 - unreachable or no answer
            _LOGGER.debug("Couldn't blink %s: %s", info.address, err)
            return "identify_failed"
        finally:
            await bt_fan.async_disconnect()
        return None

    @callback
    def async_remove(self) -> None:
        """Stop a blink if the dialog is closed while it runs."""
        if self._identify_task is not None:
            self._identify_task.cancel()


class AtombergFanOptionsFlow(OptionsFlow):
    """Configure: the route, then the route's own settings. Saving reloads
    the fan."""

    def __init__(self) -> None:
        self._route: str | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        current = entry_route(self.config_entry.options, self.config_entry.data)
        if user_input is not None:
            self._route = user_input[CONF_ROUTE]
            if self._route == ROUTE_BLUETOOTH:
                return await self.async_step_bluetooth()
            if self._route == ROUTE_INFRARED:
                return await self.async_step_infrared()
            return self.async_create_entry(data={CONF_ROUTE: ROUTE_WIFI})
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {vol.Required(CONF_ROUTE, default=current): _route_selector(_routes(self.hass, current))}
            ),
        )

    async def async_step_bluetooth(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_ROUTE: ROUTE_BLUETOOTH, CONF_PERSISTENT: user_input[CONF_PERSISTENT]}
            )
        return self.async_show_form(
            step_id="bluetooth",
            data_schema=_bluetooth_schema(self.config_entry.options.get(CONF_PERSISTENT, False)),
        )

    async def async_step_infrared(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_infrared_options(self.hass, user_input))
        options = self.config_entry.options
        return self.async_show_form(
            step_id="infrared",
            data_schema=_infrared_schema(
                self.hass, options.get(CONF_IR_EMITTER), options.get(CONF_IR_RECEIVER)
            ),
        )

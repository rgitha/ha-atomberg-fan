"""Home Assistant test setup, and a fake fan that acts like the real one."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.atomberg_fan.aioatombergfan import device as devmod
from custom_components.atomberg_fan.aioatombergfan.const import CMD_CHAR

from custom_components.atomberg_fan.const import DOMAIN

ADDRESS = "34:CD:B0:00:00:01"
NAME = "Atomberg_R1_34cdb0000001"
TIMER_VALUE_TO_HOURS = {0: 0, 1: 1, 2: 2, 3: 3, 4: 6}
EXTRAS = {"rev_mode", "buzzer_status", "breeze_mode", "rpm_value", "motor_lock",
          "custom_timer", "sweep", "mop"}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def no_deps():
    # Skip setting up the bluetooth_adapters dependency in the test hass.
    with patch("homeassistant.setup.async_process_deps_reqs", AsyncMock()), patch(
        "homeassistant.config_entries.async_process_deps_reqs", AsyncMock(), create=True
    ):
        yield


class FakeProxyApi:
    """The ESPHome proxy calls the library makes: forwarding notifications."""

    def __init__(self, client: FakeClient) -> None:
        self._client = client

    async def bluetooth_gatt_start_notify(self, _address, handle, on_data, _timeout=10.0):
        self._client.notify = lambda _sender, data: on_data(handle, bytes(data))
        return lambda: None


class FakeClient:
    """Stands in for BleakClient through an ESPHome proxy: applies commands
    like the R1 does, and reports the new state as a notification."""

    def __init__(self) -> None:
        self.is_connected = False
        self.writes: list[dict] = []
        self.flags = 0x04  # off, speed 4
        self.timer = 0
        self.brightness = 0  # light brightness, percent (byte 1, with warm 0x80)
        self.warm = False  # cool is flags 0x08
        self.notify = None
        self.fail_connect = False
        self.on_disconnect = None
        self.string_reads = 0
        self.state_reads = 0  # 4-byte state reads: one per state read
        self.connects = 0
        # The bleak-esphome internals the library looks for, and the state
        # characteristic (no Service Changed: covered by the library's tests).
        self._backend = SimpleNamespace(
            _client=FakeProxyApi(self), _address_as_int=0x34CDB0000001, _notify_cancels={}
        )
        cmd_char = SimpleNamespace(handle=0x10)
        self.services = SimpleNamespace(
            get_characteristic=lambda uuid: cmd_char if uuid == CMD_CHAR else None
        )

    async def disconnect(self) -> None:
        self.is_connected = False
        if self.on_disconnect:
            self.on_disconnect(self)

    def state_bytes(self) -> bytearray:
        return bytearray([self.flags, self.brightness | (0x80 if self.warm else 0), self.timer, 0])

    async def write_gatt_char(self, _uuid, data, response=True) -> None:
        cmd = json.loads(bytes(data))
        self.writes.append(cmd)
        self.apply(cmd)
        if self.notify:
            self.notify(None, self.state_bytes())

    def apply(self, cmd: dict) -> None:
        assert len(cmd) == 1, "the fan ignores a command with two settings"
        ((key, value),) = cmd.items()
        if key == "speed":
            self.flags = (self.flags & ~0x47) | value | 0x10 | (0x40 if value == 6 else 0)
        elif key == "timer":
            self.timer = TIMER_VALUE_TO_HOURS[value]
        elif key == "brightness":
            self.brightness = value
        elif key == "light_mode":
            cool = value in ("cool", "daylight")
            self.flags = (self.flags | 0x08) if cool else (self.flags & ~0x08)
            self.warm = value in ("warm", "daylight")
        elif key in EXTRAS:
            pass  # not in the state the fan reports
        else:
            bit = {"power": 0x10, "led": 0x20, "sleep": 0x80}[key]
            self.flags = (self.flags | bit) if value else (self.flags & ~bit)

    def state_string(self) -> str:
        return (
            f"{self.flags},1,Z,10,158.80,159,240,R1,565,4,725,11541641,156802869,27979229,0,"
            "0.93,24.00,1,77142859,0,0,0,323,0,321,END"
        )

    async def read_gatt_char(self, uuid):
        if uuid == CMD_CHAR:
            self.state_reads += 1
            return self.state_bytes()
        self.string_reads += 1
        return self.state_string().encode()


@pytest.fixture
def client(monkeypatch) -> FakeClient:
    fake = FakeClient()

    async def _connect(_dev, on_disconnect):
        fake.connects += 1
        if fake.fail_connect:
            raise devmod.BleakError("out of range")
        fake.on_disconnect = on_disconnect
        fake.is_connected = True
        return fake

    monkeypatch.setattr(devmod, "_raw_connect", _connect)
    monkeypatch.setattr(devmod, "CONNECT_SETTLE", 0.0)
    monkeypatch.setattr(devmod, "IDENTIFY_INTERVAL", 0.0)
    monkeypatch.setattr(devmod, "RECONNECT_GAP", 0.0)  # the gap is tested in the library
    monkeypatch.setattr(devmod, "_LINK_DOWN_AT", {})
    return fake


def service_info(address: str = ADDRESS, name: str = NAME, rssi: int = -60):
    return SimpleNamespace(
        address=address,
        name=name,
        rssi=rssi,
        source="local",
        time=time.monotonic(),
        device=SimpleNamespace(address=address, name=name, details=None),
    )


DEVICE_ID = "34cdb0000001"


def make_entry(hass, options=None, series: str = "R1", *, data=None, unique_id=DEVICE_ID) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bedroom",
        unique_id=unique_id,
        data=data or {"address": ADDRESS, "series": series, "device_id": DEVICE_ID},
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


BT = "homeassistant.components.bluetooth"
BT_COORD = f"{BT}.update_coordinator"


@pytest.fixture
def adverts():
    """The coordinator's advertisement callbacks, per setup."""
    return []


@pytest.fixture
def bluetooth(adverts):
    info = service_info()
    patches = [
        patch(f"{BT}.async_ble_device_from_address", return_value=info.device),
        patch(f"{BT}.async_last_service_info", return_value=info),
        patch(f"{BT}.async_discovered_service_info", return_value=[info]),
        patch(f"{BT}.async_rediscover_address"),
        patch(f"{BT}.async_scanner_by_source", return_value=SimpleNamespace(name="esp32-proxy")),
        patch(f"{BT_COORD}.async_address_present", return_value=True),
        patch(
            f"{BT_COORD}.async_register_callback",
            side_effect=lambda hass, cb, matcher, mode, **_: adverts.append(cb) or (lambda: None),
        ),
        patch(f"{BT_COORD}.async_track_unavailable", return_value=lambda: None),
    ]
    for p in patches:
        p.start()
    yield info
    for p in patches:
        p.stop()


@pytest.fixture
def clock():
    """The monotonic clock the coordinator and its base class use."""
    now = [1000.0]
    with patch(
        "custom_components.atomberg_fan.coordinator.monotonic_time_coarse", lambda: now[0]
    ), patch(
        "homeassistant.components.bluetooth.active_update_coordinator.monotonic_time_coarse",
        lambda: now[0],
    ), patch(
        "custom_components.atomberg_fan.aioatombergfan.device.monotonic", lambda: now[0]
    ):
        yield now


# --- Wi-Fi: a fake network, so no socket is opened

WIFI_IP = "192.0.2.10"


class FakeWifiFan(FakeClient):
    """The fan on the network: applies commands sent to it and broadcasts
    its state (when ``answers``), like the real one."""

    def __init__(self, device_id: str = DEVICE_ID) -> None:
        super().__init__()
        self.device_id = device_id
        self.received: list[dict] = []
        self.answers = True  # broadcasts its state after a command or a read
        self.applies = True  # changes its state on a command


class FakeTransport:
    def __init__(self, network: FakeNetwork) -> None:
        self._network = network

    def sendto(self, data: bytes, addr) -> None:
        self._network.deliver(addr[0], data)

    def close(self) -> None:
        pass


class FakeNetwork:
    """Stands in for UDP: the listener's sends reach the fake fans, and
    their broadcasts reach every running listener."""

    def __init__(self) -> None:
        self.fans: dict[str, FakeWifiFan] = {}
        self.listeners: list = []
        self.starts = 0

    def add(self, fan: FakeWifiFan, ip: str = WIFI_IP) -> FakeWifiFan:
        self.fans[ip] = fan
        return fan

    def broadcast(self, ip: str = WIFI_IP) -> None:
        fan = self.fans[ip]
        payload = json.dumps({"device_id": fan.device_id, "state_string": fan.state_string()})
        self._send_all(payload.encode().hex().encode(), ip)

    def beacon(self, ip: str = WIFI_IP) -> None:
        self._send_all(f"{self.fans[ip].device_id}_R1".encode(), ip)

    def _send_all(self, data: bytes, ip: str) -> None:
        for listener in [l for l in self.listeners if l.running]:
            asyncio.get_running_loop().call_soon(listener.datagram_received, data, (ip, 5625))

    def deliver(self, ip: str, data: bytes) -> None:
        fan = self.fans.get(ip)
        if fan is None:
            return
        cmd = json.loads(data)
        fan.received.append(cmd)
        if "read" not in cmd and fan.applies:
            fan.apply(cmd)
        if fan.answers:
            self.broadcast(ip)


@pytest.fixture
def network(monkeypatch):
    """The fake network, with the Wi-Fi waits shortened. Each listener that
    starts hears a beacon from every fan, as a scan would."""
    from custom_components.atomberg_fan import config_flow, wifi_route
    from custom_components.atomberg_fan.aioatombergfan import wifi

    net = FakeNetwork()

    class FakeListener(wifi.WifiListener):
        async def async_start(self, host: str = "0.0.0.0") -> None:
            self._transport = FakeTransport(net)
            net.listeners.append(self)
            net.starts += 1
            for ip in net.fans:
                net.beacon(ip)

        def close(self) -> None:
            super().close()
            if self in net.listeners:
                net.listeners.remove(self)

    monkeypatch.setattr(wifi_route, "WifiListener", FakeListener)
    monkeypatch.setattr(config_flow, "WIFI_SCAN_SECONDS", 0.01)
    monkeypatch.setattr(wifi, "CONFIRM_TIMEOUT", 0.05)
    monkeypatch.setattr(wifi, "READ_BACK_TIMEOUT", 0.05)
    monkeypatch.setattr(wifi, "READ_TIMEOUT", 0.1)
    monkeypatch.setattr(wifi, "IDENTIFY_INTERVAL", 0.0)
    return net

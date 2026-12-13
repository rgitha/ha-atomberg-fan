"""Constants for the Atomberg Fan integration."""
from __future__ import annotations

from .aioatombergfan import model

DOMAIN = "atomberg_fan"

CONF_SERIES = "series"
CONF_DEVICE_ID = "device_id"
CONF_PERSISTENT = "persistent"
# Infrared, set from the device's configuration entities.
CONF_IR_EMITTER = "ir_emitter"  # entity registry id, or absent
CONF_IR_RECEIVER = "ir_receiver"  # entity registry id, or absent
CONF_ROUTE = "route"  # automatic, or a fixed route
ROUTE_AUTOMATIC = "automatic"
# Routes, best first: automatic uses the first available one.
ROUTE_BLUETOOTH = "bluetooth"
ROUTE_INFRARED = "infrared"
ROUTES = (ROUTE_BLUETOOTH, ROUTE_INFRARED)
ROUTE_NONE = "none"  # the Route sensor: no route available
# Between infrared presses that make one change (seconds).
IR_PRESS_GAP = 0.4
# A press the receiver hears within this long of sending the same one is
# taken as our own (seconds).
IR_ECHO_WINDOW = 1.0

# Read the fan when the last read is older than this (seconds).
STALE_AFTER = 60.0
# How often to check whether a read is due (seconds).
CHECK_INTERVAL = 10
# After background reads fail in a row, wait this long before the next one
# (seconds): the first failure, the second, then every later one. Any
# successful exchange with the fan resets it.
FAILED_READ_BACKOFF = (120.0, 180.0, 300.0)
# Updated last: the value for an age of the last full read up to each limit
# (seconds), else UPDATED_LAST_OLDEST. Within a minute allows for the read
# starting at the next check after STALE_AFTER, and Home Assistant holding
# back a poll for a few seconds.
UPDATED_LAST_STEPS = ((90.0, "within_minute"), (600.0, "over_minute"), (3600.0, "over_10_minutes"))
UPDATED_LAST_OLDEST = "over_hour"
# After a read the user asked for (Update status, update_entity), Updated last
# shows this for this many seconds, as feedback; background reads never do.
UPDATED_LAST_JUST_NOW = "just_now"
JUST_NOW_FOR = 30.0
# A failed connection attempt counts towards the "can't connect" warning only
# if the fan advertised within this many seconds: Home Assistant takes minutes
# to notice a fan that went quiet, and that isn't the proxy's fault.
HEARD_RECENTLY = 30



def model_name(series: str | None) -> str:
    """The model's name, or its series code when unknown."""
    return model(series).name

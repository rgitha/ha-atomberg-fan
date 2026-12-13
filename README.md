# Atomberg Fan

Local Bluetooth control of Atomberg smart ceiling fans in Home Assistant. No cloud account
and no Wi-Fi setup needed: the fan is controlled through a Bluetooth adapter on the Home
Assistant host or an ESPHome Bluetooth proxy.

## Supported fans

The Renesa (R1) is tested. The others follow the official developer documentation.

| Series | Model | LED | Brightness | Colour | Extras |
|---|---|---|---|---|---|
| R1 | Renesa / Renesa+ / Studio+ | ✓ | | | |
| I2 | Aris | ✓ | | | |
| K1 | Erica | ✓ | | | |
| R2, R3, R4, R6 | Renesa / Renesa+ / Studio+ | ✓ | | | ✓ |
| R5 | Renesa Fusion | ✓ | | | ✓ |
| I3, I4 | Aris Gladius | ✓ | | | ✓ |
| M1, M2 | Aris Contour | ✓ | ✓ | | |
| M3 | Aris Contour | ✓ | ✓ | | ✓ |
| S1, S2 | Renesa Elite / Studio Nexus | ✓ | ✓ | | |
| S3 | Renesa Elite / Studio Nexus | ✓ | ✓ | | ✓ |
| I1, I5 | Aris Starlight | ✓ | ✓ | ✓ | |
| O1 | Emperion Magna | ✓ | ✓ | ✓ | ✓ and Buzzer |

A fan with another series gets the basic controls. Its diagnostics download helps add it.

## What you get

| Entity | Does |
|---|---|
| Fan | On and off, speeds 1 to 5, and the **Boost** preset |
| LED | The fan's LEDs on or off; brightness and colour (warm, daylight, cool) on models that have them |
| Sleep mode | Sleep mode on or off |
| Timer | Off after 1, 2, 3 or 6 hours |

Extras, on models that have them:

| Entity | Does |
|---|---|
| Fan direction | Forward or reverse |
| Breeze mode | **Off**, **Breeze 1**, **Breeze 2** or **Breeze 3** |
| Speed trim | Fine-tunes the speed, 0 to 100% |
| Motor lock | Locks the motor for cleaning |
| Custom timer | Off after this many minutes |
| Sweep, Mop | Start the sweep or mop routine |
| Buzzer | The fan's beeps on or off |

The fan doesn't report its extras, so they show what was last set from Home Assistant:
unknown after a restart, and not updated when changed with the remote.

Diagnostic:

| Entity | Does |
|---|---|
| Identify | Blinks the speed LEDs, to find which fan this is |
| Update status | Reads the fan now |
| Route | The route in use: **Bluetooth** or **Infrared**, the one the last command went by; **None** when no route is available |
| Updated last | How recently the fan's full state, extra details included, was read: **Within a minute**, **Over a minute ago**, **Over 10 minutes ago** or **Over an hour ago**. **Just now** for about 30 seconds after Update status. The exact time is in its Fan status updated attribute |
| Signal strength | Signal strength of the fan's Bluetooth |
| Connection status | **OK** or **Unreachable**; Unreachable when the fan isn't heard or the last exchange failed |
| Connection link | Whether the Bluetooth link is open (**Active** or **Idle**). Disabled by default |
| Subscriptions | The fan's Bluetooth subscriptions that are on, for troubleshooting. Disabled by default |
| Motor speed, Voltage, Current, Board temperature, Runtime, Restarts, Wi-Fi configured | Extra details the fan reports. Their meanings are best guesses, not yet confirmed |

## Infrared

A fan can also be controlled through an infrared emitter that Home Assistant has, such as
an ESPHome or Broadlink IR blaster. Choose it on the fan's device page, under
**Configuration**:

- **Infrared emitter**: the emitter to send the remote's codes with.
- **Infrared receiver** (optional): lets presses on the fan's own remote update the controls.
- **Route**: **Automatic** (the default), **Bluetooth** or **Infrared**.

The emitter and receiver lists are greyed out until Home Assistant has one to choose.
**Infrared** can be chosen as the route once an emitter is set.

**Automatic** uses the best route available: Bluetooth, then infrared. A command goes by
infrared only if Bluetooth couldn't send it at all, for example the fan isn't in Bluetooth
range. A command the fan may have acted on is never sent again the other way.

**Bluetooth** or **Infrared** uses only that route, for testing or if the other misbehaves.
With **Infrared**, the fan isn't connected or read over Bluetooth: its state comes only
from the infrared receiver, and controls that need Bluetooth are unavailable. With
**Bluetooth**, the emitter and receiver aren't used.

By infrared you get on and off, speeds 1 to 5, **Boost**, the LED on or off, **Sleep mode**
and the **Timer**. Everything else goes by Bluetooth. The remote's power, LED and sleep
buttons toggle, so they're pressed only when the control isn't already as asked, or when
its state isn't known yet. Infrared doesn't confirm a command, so the controls show it as
sent. Unless the route is **Infrared**, the fan is still read over Bluetooth about once a
minute.

With an emitter set, the fan's controls stay usable while it's out of Bluetooth range.

Needs Home Assistant 2026.4 or later.

## Installation

### HACS
1. In HACS, open the menu and choose **Custom repositories**.
2. Add `https://github.com/rgitha/ha-atomberg-fan` as an **Integration**.
3. Install **Atomberg Fan** and restart Home Assistant.

### Manual
Copy `custom_components/atomberg_fan` into your `config/custom_components` folder and
restart Home Assistant.

## Setup

Fans in range are found automatically and offered under **Settings → Devices & services**.
Choose **Add**, then on the **Set up fan** form choose a connection mode (you can change it
later under **Configure**):

- **Connect when needed**: the fan is polled periodically, so there's no persistent
  connection. Changes made with the remote show within about a minute.
- **Stay connected**: a persistent connection. Changes made with the remote show at once,
  but it uses one Bluetooth connection slot all the time (most proxies have three).
- **Identify**: just blink its LEDs first, to tell which fan this is. The form stays open.

To add a fan that wasn't found automatically, choose **Add integration → Atomberg Fan**. The
**Select fan** form lists fans in range that aren't set up yet; choose one, or **Other** and
enter its Bluetooth address, then choose the connection mode in the same way.

Fans you've set as ignored aren't listed, and a note says so. To set one up, remove it from
the ignored list under **Devices & services**, or enter its address under **Other**.

## Options

**Stay connected** can be changed any time under **Configure**.

## How updates work

**Reading the fan.** Each fan is read about once a minute while it's in range: all its
controls plus the extra details. Only one fan is read at a time, so fans that fall due
together take turns instead of all connecting through one proxy at once. **Update status**
reads a fan straight away and doesn't wait its turn.

If a fan can't be reached, it's tried again after 2 minutes, then 3, then every 5 minutes,
so it doesn't keep a proxy busy. It's back to once a minute as soon as anything gets
through to it, including a command or **Update status**.

**Commands.** A command gets 5 seconds to connect and 5 seconds for the fan to confirm it.
The control updates as soon as the fan confirms. The fan's actual state is then checked
before the link closes:

- Through an ESPHome Bluetooth proxy, the fan reports its new state by itself within a
  fraction of a second, and that report is used.
- With a Bluetooth adapter, or if no report comes within half a second, the fan's controls
  are read back.

If the fan doesn't confirm, you see "The fan didn't confirm the command." and its controls
are still read back, in case it acted anyway.

**Connect when needed.** Home Assistant connects for each command and each read, and closes
the link as soon as it's done, so a proxy's connection slots are free again quickly. Quick
changes in a row, such as dragging the speed slider, share one link. A change made with the
remote shows within about a minute.

**Stay connected.** The link stays open and is reopened when the fan is heard after it
drops. Through a proxy every change, the remote's included, shows at once. With an adapter
changes made with the remote show within about a minute.

## Known limitations

- No Wi-Fi control. It isn't possible without the vendor's cloud on the fans tested so far.
- No light brightness or colour by infrared: their codes aren't known yet.
- Due to a bug in the fan's firmware, phones and other devices that connect to it over
  Bluetooth can make it stop responding after a few connections, until it's power-cycled.
- Use an ESPHome Bluetooth proxy. With a Bluetooth adapter on the Home Assistant host the fan
  can stop responding after a few connections, until it's power-cycled. A fix is pending.
- Changes made with the remote show at once only through a proxy. With an adapter they show
  within about a minute, even when staying connected.

## Removal

Delete the fan under **Settings → Devices & services → Atomberg Fan**, then remove the
integration in HACS.

## Disclaimer

Not affiliated with or endorsed by Atomberg Technologies. Use at your own risk.

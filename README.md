# Atomberg Fan

Local control of Atomberg smart ceiling fans in Home Assistant, with no cloud account. Each fan
is controlled by one connection route of your choice:

- **Bluetooth**: through a Bluetooth adapter on the Home Assistant host or an ESPHome Bluetooth
  proxy. No Wi-Fi setup needed.
- **Wi-Fi**: over your home network, for fans already set up on Wi-Fi.
- **Infrared**: through an infrared emitter that Home Assistant has, such as an ESPHome or
  Broadlink IR blaster.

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

Sensors:

| Entity | Does |
|---|---|
| Runtime | How long the fan has been running. Its meaning is a best guess, not yet confirmed |

Diagnostic:

| Entity | Does |
|---|---|
| Identify | Blinks the speed LEDs, to find which fan this is |
| Update status | Reads the fan now |
| Connection route | The connection route chosen in Configure: **Bluetooth**, **Wi-Fi** or **Infrared** |
| Connection status | **OK** or **Unreachable**; Unreachable when the fan isn't heard or the last exchange failed |
| Updated last | How recently the fan's full state, extra details included, was read: **Within a minute**, **Over a minute ago**, **Over 10 minutes ago** or **Over an hour ago**. **Just now** for about 30 seconds after Update status. The exact time is in the Fan status updated attribute |
| Signal strength | Signal strength of the fan's Bluetooth. Available only on the Bluetooth route |
| Connection link | Whether the Bluetooth link is open (**Active** or **Idle**). Available only on the Bluetooth route. Hidden by default |
| Subscriptions | The fan's Bluetooth subscriptions that are on, for troubleshooting. Available only on the Bluetooth route. Hidden by default |
| Wi-Fi configured | Whether the fan has Wi-Fi set up |
| Motor speed, Voltage, Current, Board temperature, Restarts | Extra details the fan reports. Their meanings are best guesses, not yet confirmed. Hidden by default |

Hidden entities can be shown from the fan's device page.

## Connection routes

Each fan uses one connection route: **Bluetooth**, **Wi-Fi** or **Infrared**. The route is
chosen when the fan is set up and can be changed any time under **Configure**. There's no
automatic switching: if the chosen route can't reach the fan, **Connection status** shows
**Unreachable** until the route works again.

### Bluetooth

The fan is controlled through a Bluetooth adapter on the Home Assistant host or an ESPHome
Bluetooth proxy. Every control works, and the fan's state and extra details are read about once
a minute.

**Stay connected** keeps a Bluetooth link to the fan open all the time, so changes made with
the remote show at once, but the link uses one Bluetooth connection slot all the time. With
**Stay connected** off, Home Assistant connects only to send a command or check the fan, and
changes made with the remote show within about a minute.

Using several fans with **Stay connected**? The
[Bluetooth multi-proxy for ESPHome](https://github.com/rgitha/esphome-bluetooth-multi-proxy)
holds up to 9 connections per proxy.

### Wi-Fi

The fan is controlled over your home network. Every control works.

- The fan must already be set up on Wi-Fi.
- Home Assistant must be on the same network as the fan: the fan's broadcasts don't cross
  VLANs or subnets.
- UDP ports **5600** (commands to the fan) and **5625** (broadcasts from the fan) must not be
  blocked.

The fan broadcasts its state whenever the state changes, so changes made with the remote show
at once. A fan that joins the network is found automatically.

Wi-Fi control hasn't been tested on a real fan yet: the fans tested so far don't talk on the
local network without the vendor's cloud. Its diagnostics download helps if it doesn't work.

### Infrared

The fan is controlled through an infrared emitter that Home Assistant has, such as an ESPHome
or Broadlink IR blaster. After choosing **Infrared**, choose:

- **Infrared emitter**: sends the remote's buttons to the fan.
- **Infrared receiver** (optional): hears the fan's remote, so presses on the remote show in
  Home Assistant.

By infrared you get on and off, speeds 1 to 5, **Boost**, the LED on or off, **Sleep mode** and
the **Timer**. The other controls are unavailable.

Infrared can't read the fan, so the controls show the fan's last known state: the state saved
from any route, updated by commands sent from Home Assistant and by presses the receiver hears.
The last known state is kept across restarts. Infrared doesn't confirm a command, so the
controls show the command as sent. The remote's power, LED and sleep buttons toggle, so those
buttons are pressed only when the control isn't already as asked.

**Identify** needs Bluetooth or Wi-Fi, as infrared can't blink the fan's LEDs.

## Installation

### HACS
1. In HACS, open the menu and choose **Custom repositories**.
2. Add **https://github.com/rgitha/ha-atomberg-fan** as an **Integration**.
3. Install **Atomberg Fan** and restart Home Assistant.

### Manual
Copy **custom_components/atomberg_fan** into your **config/custom_components** folder and
restart Home Assistant.

## Setup

Needs Home Assistant 2026.9 or later.

Fans heard over Bluetooth or found on your network are offered under
**Settings → Devices & services**. Choose **Add**, then on the **Set up fan** form choose:

- **Connection route**: **Bluetooth**, **Wi-Fi** or **Infrared**. **Wi-Fi** is preselected when
  the fan was found on your network, otherwise **Bluetooth**.
- **Identify**: just blink the fan's LEDs first, to tell which fan this is. The form stays open.

The next form has the chosen route's settings: **Stay connected** for Bluetooth, or the
emitter and receiver for Infrared. Wi-Fi has no settings.

To add a fan that wasn't found automatically, choose **Add integration → Atomberg Fan**. The
**Select fan** form lists fans that aren't set up yet, marked **Bluetooth**, **Wi-Fi** or both;
choose one, or **Other** and enter the fan's Bluetooth address, then choose the connection
route in the same way.

Fans you've set as ignored aren't listed, and a note says so. To set one up, remove the fan
from the ignored list under **Devices & services**, or enter the fan's address under **Other**.

## Options

Under **Configure**, choose the connection route, then that route's settings. Saving reloads
the fan.

## How updates work

**Reading the fan.** On Bluetooth and Wi-Fi, each fan is read about once a minute while it's
heard: all its controls plus the extra details. Only one fan is read at a time, so fans that
fall due together take turns instead of all connecting through one proxy at once. **Update
status** reads a fan straight away and doesn't wait its turn. On Wi-Fi, the fan's broadcasts
count as a read, so a separate read is only sent when no broadcast came. On Infrared the fan
isn't read.

If a fan can't be reached, it's tried again after 2 minutes, then 3, then every 5 minutes,
so it doesn't keep a proxy busy. It's back to once a minute as soon as anything gets
through to it, including a command or **Update status**.

**Commands over Wi-Fi.** The control updates when the fan's broadcast shows the change. If no
broadcast comes within 2 seconds, the fan is asked for its state once and given 2 more
seconds. A command is never sent twice, so a lost reply can't apply it twice.

**Commands over Bluetooth.** A command gets 5 seconds to connect and 5 seconds for the fan
to confirm it. The control updates as soon as the fan confirms. The fan's actual state is then checked
before the link closes:

- Through an ESPHome Bluetooth proxy, the fan reports its new state by itself within a
  fraction of a second, and that report is used.
- With a Bluetooth adapter, or if no report comes within half a second, the fan's controls
  are read back.

If the fan doesn't confirm, you see "The fan didn't confirm the command." and its controls
are still read back, in case it acted anyway.

**Bluetooth with Stay connected off.** Home Assistant connects for each command and each
read, and closes the link as soon as it's done, so a proxy's connection slots are free again quickly. Quick
changes in a row, such as dragging the speed slider, share one link. A change made with the
remote shows within about a minute.

**Bluetooth with Stay connected.** The link stays open and is reopened when the fan is heard
after the link drops. Through a proxy every change, the remote's included, shows at once. With an adapter
changes made with the remote show within about a minute.

## Known limitations

- Wi-Fi control needs the fan already set up on Wi-Fi, and is untested on a real fan.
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

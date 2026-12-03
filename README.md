# Atomberg Fan

Local Bluetooth control of Atomberg smart ceiling fans in Home Assistant. No cloud account
and no Wi-Fi setup needed: the fan is controlled through a Bluetooth adapter on the Home
Assistant host or an ESPHome Bluetooth proxy.

## Supported fans

- **Renesa (R1)**: tested.
- Other fans that advertise as `Atomberg_<series>_<id>` may work but aren't tested. Their
  diagnostics download helps add them.

## What you get

| Entity | Does |
|---|---|
| Fan | On and off, speeds 1 to 5, and the **Boost** preset |
| LED | The fan's speed LEDs on or off |
| Sleep mode | Sleep mode on or off |
| Timer | Off after 1, 2, 3 or 6 hours |

Diagnostic:

| Entity | Does |
|---|---|
| Identify | Blinks the speed LEDs, to find which fan this is |
| Update status | Reads the fan now |
| Connection status | **OK** while the fan is heard and the last exchange with it succeeded; **Unreachable** after any failure, until the next success |
| Updated last | When the fan's full state, extra details included, was last read |
| Signal strength | Signal strength of the fan's Bluetooth |
| Connection link | Whether the Bluetooth link is open (**Active** or **Idle**). Disabled by default |
| Motor speed, Voltage, Current, Board temperature, Runtime, Restarts, Wi-Fi configured | Extra details the fan reports. Their meanings are best guesses, not yet confirmed |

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

- Bluetooth only. Wi-Fi control isn't possible without the vendor's cloud on the fans
  tested so far.
- No brightness or colour control on the Renesa: its LED is on or off.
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

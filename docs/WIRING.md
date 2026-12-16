# Connecting the debug probe

The vape's microcontroller is programmed over SWD, a two-wire debug interface.
The manufacturer routed those two wires to the **CC1 and CC2 pins of the USB-C
charging port**, so a USB-C breakout board gives you a debug connection with
three jumper wires and no soldering.

![USB-C male breakout board plugged into the vape, with jumper wires attached](img/usbc-breakout.jpg)

*A 24-pin USB-C male breakout plugged into the vape. This photo is from the
build bench and is not a wiring reference: follow the table below.*

## What you need

| Item | Note |
|---|---|
| ST-Link V2 clone | the cheap USB-stick kind |
| USB-C **male** breakout board | must break out CC1 and CC2 **separately**. Boards that only expose VBUS, GND and D+/D− will not work |
| 3 female-to-female jumper wires | usually included with the ST-Link |

## Wiring

| Breakout | ST-Link |
|---|---|
| CC1 | SWCLK |
| CC2 | SWDIO |
| GND | GND |

This is the order that worked on the test rig. The upstream Vaporware
documentation lists the opposite order, and **which one is right for you
depends on which way up the plug is inserted.** If it will not connect, flip
the plug 180° or swap the two signal jumpers. Trying both takes seconds.

**Leave every other ST-Link pin disconnected.**

- **Never connect the ST-Link's 3.3 V pin.** The vape runs from its own cell.
- Do not connect VBUS.

## Test the link

1. Plug the breakout into the vape's charging port and wire the three jumpers.
2. Plug the ST-Link into the computer.
3. Press the vape's button so it is awake.
4. Run:

```bash
tools/check_connection.sh
```

Success prints the first four words of flash. `unable to connect to the
target` means the chip never answered.

If OpenOCD reports a USB permission error, unplug and replug the ST-Link (the
`openocd` package installs the udev rules), or run the command with `sudo`.

## When it will not connect

| Symptom | Likely cause |
|---|---|
| `unable to connect to the target`, stock firmware | The factory firmware **sleeps**. Run `tools/check_connection.sh --fast` and tap the button while it retries. Note that `--fast` leaves the chip halted when it succeeds |
| `unable to connect`, after flashing `i2cslave` | That firmware never sleeps, so it really is wiring, plug orientation or ground |
| `Could not find MEM-AP` | Vape is off or the cell is flat, or CC1/CC2 are swapped |
| Errors or timeouts during flashing | Check that the ST-Link's 3.3 V pin is disconnected |
| A brand-new vape will not respond | Suspect the rig, not the vape. On the test bench, three boards including a factory-fresh one failed to answer because of one bad ground joint. Prove the rig against a known-good unit first |

Other options: `tools/check_connection.sh 200` connects at 200 kHz instead of
1 MHz, and `--loop` retries every 2 seconds.

Do not use OpenOCD's `reset halt` with this hookup. There is no reset wire, so
there is nothing for it to pull.

## Why the CC pins

A USB-C device normally has pull-down resistors on CC1 and CC2 so that chargers
recognise it. This board reuses those two pins as its debug port.

One side effect: a USB-C to USB-C charger may not switch on through the vape's
port. A USB-A to USB-C cable always works.

## References

- [ginbot86/ColorLCDVape-RE](https://github.com/ginbot86/ColorLCDVape-RE): original reverse engineering of this family, first to document SWD on the CC pins
- [xbenkozx/RAZ-RE](https://github.com/xbenkozx/RAZ-RE): Raz-specific work and tooling
- [Rip It Apart, Dispo Adventures Ep. 1](https://ripitapart.com/2024/04/20/dispo-adventures-episode-1-reverse-engineering-and-running-windows-95-on-a-disposable-vape-with-a-colour-lcd-screen/): write-up with photos of the debug cable

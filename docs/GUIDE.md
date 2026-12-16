# Build guide: a disposable vape as a Meshtastic display and keyboard

This walks through the whole build, from an unopened vape to a working
Meshtastic node with a colour screen and a one-button keyboard.

Everything here was done on one board revision (`GV2024 0714v1`, a Raz
DC25000) with Meshtastic 2.7.26. Other revisions may differ, most importantly
in which pin drives the coil. Where something is unverified, this guide says so.

**Contents**

1. [Safety](#1-safety)
2. [Parts and tools](#2-parts-and-tools)
3. [Set up the computer](#3-set-up-the-computer)
4. [Connect the debug probe](#4-connect-the-debug-probe)
5. [Back up the factory firmware and flash](#5-back-up-the-factory-firmware-and-flash)
6. [Open the vape and solder three wires](#6-open-the-vape-and-solder-three-wires)
7. [Set up the Meshtastic radio](#7-set-up-the-meshtastic-radio)
8. [First power-up](#8-first-power-up)
9. [Using it](#9-using-it)
10. [If the screen is upside down or mirrored](#10-if-the-screen-is-upside-down-or-mirrored)
11. [Known limitations](#11-known-limitations)

---

## 1. Safety

Read all of this section before touching hardware.

### The coil

A vape contains a heating element switched by a MOSFET. Driving that MOSFET's
gate HIGH turns the heater on, inside a plastic case, next to a lithium cell.

- **The gate pin varies by board revision.** PB0, PB8 and PA5 have all been seen.
- The firmware here parks **PB8 and PA5** LOW at boot and never drives any gate
  HIGH. It does **not** park PB0.
- The Meshtastic firmware idles **PC14 and PC15 HIGH** through pull-ups, because
  they are the I2C lines. On the tested board those pins are free pads. On a
  board where one of them is the coil gate, a pull-up would hold the coil on.

**So, on any board that is not `GV2024 0714v1`:** before flashing, use a
multimeter in continuity mode to check PC14 (chip pin 2), PC15 (chip pin 3)
and the gate candidates against the coil terminals and the MOSFET. If you
cannot establish which pin drives the coil, stop.

The safest build has **the coil and its wires removed entirely**. You are
repurposing the board, not vaping with it.

Never build or flash the `delay_hit` example from the upstream SDK. It fires
the coil on purpose, and it is not included here.

### The cell

- **Use a protected cell** (one with a built-in protection circuit). The
  Meshtastic firmware never sleeps and will run a cell flat. A lithium cell
  taken below about 2.5 V is damaged and is hazardous to recharge.
- **The firmware cannot protect the cell.** Its low-voltage cutoff never fires,
  because this board cannot measure its own battery
  ([HARDWARE.md](HARDWARE.md#battery-sensing-does-not-work)). A cell on the
  test rig was drained flat overnight with the cutoff doing nothing.
- Work on a hard, non-flammable surface. Do not puncture or short the cell
  when opening the case.

### The debug probe

- **Never puff on the vape with a probe attached.** Wake it with the button.
- **Never connect the ST-Link's 3.3 V pin.**
- **Never connect ground to the vape's 5 V pad.** An early wiring attempt on
  the test rig did exactly that and produced smoke.

---

## 2. Parts and tools

| Item | Notes |
|---|---|
| Raz DC25000 | tested on board `GV2024 0714v1`. Hold the button about 10 seconds on the stock firmware to see the board version on screen |
| Seeed XIAO nRF52840 + Wio-SX1262 kit | the Meshtastic kit. The Sense variant of the XIAO also works |
| ST-Link V2 clone | USB debug probe |
| USB-C **male** breakout board | must break out **both** CC pins separately |
| 3 female-to-female jumper wires | for the probe |
| 30 AWG wire, fine-tip soldering iron | three wires inside the vape |
| Multimeter | for the coil check and for finding BAT− |
| Protected lithium cell | see Safety |
| A Linux computer | everything here was run on Linux. The tools are plain Python and shell around OpenOCD |

---

## 3. Set up the computer

Install the toolchain:

```bash
sudo apt install git openocd gcc-arm-none-eabi python3
```

Install the Meshtastic command-line tool, used later to configure the radio:

```bash
pipx install "meshtastic[cli]"
```

Then get this repository and work from its top-level directory.

If a later build step fails with `cannot find -lnosys`, install
`libnewlib-arm-none-eabi` as well.

If you only want to flash the prebuilt image, you can skip
`gcc-arm-none-eabi`.

---

## 4. Connect the debug probe

Follow [WIRING.md](WIRING.md). In short: plug a USB-C breakout into the vape's
charging port and run three jumpers to the ST-Link.

| Breakout | ST-Link |
|---|---|
| CC1 | SWCLK |
| CC2 | SWDIO |
| GND | GND |

Press the vape's button to wake it, then check the link:

```bash
tools/check_connection.sh
```

If it fails, flip the USB-C plug over and try again. The stock firmware also
goes to sleep quickly, so `tools/check_connection.sh --fast` plus a tap on the
button catches it while awake.

No case opening is needed for this step, and it is worth doing first: it
proves your probe and breakout work before you take anything apart.

---

## 5. Back up the factory firmware and flash

One command does the backup, build, flash and verify:

```bash
tools/vape.py flash i2cslave
```

The first time it sees a vape, `vape.py`:

1. reads the chip's unique ID and the whole 64 KB of flash,
2. asks which board version it is (type what the stock firmware showed),
3. saves the factory image under `firmware/boards/<board>/`,
4. then builds and writes the new firmware and reads it back to verify.

`firmware/` is ignored by git. **Keep it that way**: the factory image is the
manufacturer's property, and `firmware/devices.json` holds your chips' unique
IDs. Copy the folder somewhere safe, because it is the only way back:

```bash
tools/vape.py factory-reset
```

To flash the prebuilt image instead of building:

```bash
tools/vape.py flash-file release/i2cslave.bin
```

See [`release/README.md`](../release/README.md) for the checksums and the
rotated variant.

When it finishes, the vape's screen turns **solid blue**. That means the
firmware is alive and waiting for a radio to talk to it.

> `tools/i2cslave_tool.py flash` also flashes this firmware, but it **skips
> the factory backup**. Do not use it on a vape that `vape.py` has not seen.

---

## 6. Open the vape and solder three wires

Open the case and expose the main board. Remove or disconnect the coil if you
can.

![The vape's main board with the case open](img/board-closeup.jpg)

*The main board of a Raz DC25000 (`GV2024 0714v1`). The square chip in the
middle is the N32G031 microcontroller; the display's flex cable comes in from
the right. Wire colours in these photos are not a reference.*

Three wires go from the vape to the XIAO:

| Vape | XIAO | Signal |
|---|---|---|
| PC14 (microcontroller pin 2) | NFC2 (P0.10) | SCL |
| PC15 (microcontroller pin 3) | NFC1 (P0.09) | SDA |
| battery − | BAT− | GND |

- **No pull-up resistors.** The vape's internal pull-ups hold the bus.
- On the XIAO, `BAT−` sits beside the NFC pads, so all three wires land on one
  face. **Check with a multimeter that you have BAT− and not BAT+.**
- Secure the two signal wires with a dab of hot glue. They are soldered to
  very small pads.

![The board with wires attached and the cell alongside](img/board-wired-overview.jpg)

### The ground wire is not optional

Without the ground wire, everything still works **while the ST-Link is plugged
in**, because ground finds a path from the vape through the probe, the
computer and USB to the radio. Unplug the probe and the button stops working.

Never judge the ground good with a debug probe attached. The giveaway is a
screen that **freezes with content on it** rather than going dark: the vape
still has power and is receiving nothing.

### Powering it

The verified setup is **two cells**: the vape on its own cell and the XIAO on
its own.

A single shared cell (cell + to XIAO BAT+, cell − to XIAO BAT− and vape
ground) was also run on the test rig. See
[HARDWARE.md](HARDWARE.md#charging-with-one-shared-cell) before trying it.

---

## 7. Set up the Meshtastic radio

Flash **stock** Meshtastic to the XIAO. No custom build is needed.

- Board/target: `seeed_xiao_nrf52840_kit`
- Version: **2.7.26** is the one verified here
  (`firmware-seeed_xiao_nrf52840_kit-2.7.26.54e0d8d.uf2`), from the
  [Meshtastic firmware releases](https://github.com/meshtastic/firmware/releases)
  or the [web flasher](https://flasher.meshtastic.org)

To flash a `.uf2` by hand, double-press the XIAO's reset button so it appears
as a USB drive, then copy the file onto it.

Then set **both** of these, with the XIAO on USB:

```bash
meshtastic --port /dev/ttyACM0 --set canned_message.allow_input_source _any
```

```bash
meshtastic --port /dev/ttyACM0 --set display.screen_on_secs 30
```

**`allow_input_source` defaults to empty, which accepts no input source at
all.** Meshtastic will poll the keyboard, receive every keycode, and discard
them. This is the single most likely reason a correctly wired build appears
not to work.

`screen_on_secs` sets the idle blanking time. The vape honours it by cutting
power to the panel, so a short value saves real battery.

Set your region and anything else as you would on any Meshtastic node.

---

## 8. First power-up

**Order matters.** Meshtastic scans for I2C devices once, at boot. The vape
must already be running when the radio starts.

1. Power the vape. Confirm the screen is blue.
2. Then power (or reset) the XIAO.
3. **Wait about 70 seconds.** The boot scan is slow, and nothing happening
   before then means nothing.

The blue screen is replaced by the Meshtastic UI.

If it stays blue, reboot the XIAO. If something else is wrong, go to
[TROUBLESHOOTING.md](TROUBLESHOOTING.md).

---

## 9. Using it

| Gesture | Keycode sent | Does |
|---|---|---|
| Tap | 183 (RIGHT) | next screen |
| Hold 600 ms or longer | 13 (Enter) | select |
| Double tap | 27 (Esc) | back out, sleep the screen |

A tap takes about 350 ms to register, because the firmware waits to see
whether a second tap follows.

When the radio blanks the screen, press the button to wake it.

---

## 10. If the screen is upside down or mirrored

Panels are mounted in different orientations between units, so the right
setting is per device. The orientation is a number from 0 to 3:

| Value | Effect |
|---|---|
| 0 | as sent (default) |
| 1 | mirror X |
| 2 | flip Y |
| 3 | rotate 180° |

**If you built from source**, try values live, without reflashing:

```bash
tools/orient.sh 3
```

That lasts until the vape loses power. Once you know your value, make it
permanent:

```bash
VAPE_CFLAGS=-DORIENT_DEFAULT=3 tools/vape.py flash i2cslave
```

**If you flashed the prebuilt image**, flash `release/i2cslave-rot180.bin`
instead. Values 1 and 2 need a build from source.

After reflashing the vape, reboot the XIAO so it finds the display again.

---

## 11. Known limitations

- **One board revision tested.** `GV2024 0714v1` only.
- **No battery protection in firmware.** Use a protected cell.
- **One pending keycode.** Two presses inside one 20 ms poll lose one.
- **Meshtastic scans I2C once at boot.** Anything that resets the vape makes
  it invisible until the radio restarts.
- **Meshtastic 2.7.15 is untested.** An upstream guide recommends it over
  2.7.26. Here 2.7.26 works. A 2.7.15 attempt appeared not to, but that test
  was spoiled by bad wiring, so it proves nothing either way.
- **The `DOWN` key (182) is deliberately not used.** In Meshtastic's UI it
  enters the canned-message picker, and a one-button device cannot get out.

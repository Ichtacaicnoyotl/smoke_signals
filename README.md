# meshtastic-vape-display

Turn a disposable vape into a **Meshtastic display and keyboard**, over three
wires, with **no changes to Meshtastic itself**.

![A Raz vape showing the Meshtastic welcome screen, wired to a XIAO nRF52840](docs/img/hero-welcome-to-meshtastic.jpg)

*An early build (2026-09-27) showing Meshtastic's welcome screen. The current
firmware draws green on black.*

The Raz DC25000 contains an ARM Cortex-M0 microcontroller (Nations N32G031), a
128×160 colour LCD, a button, and a debug port wired to the USB-C connector's
CC pins. This firmware makes the vape answer as **two** standard I2C
peripherals at once:

| I2C address | Pretends to be | Gives you |
|---|---|---|
| `0x3C` | SSD1306 128×64 OLED | the display |
| `0x5F` | M5Stack CardKB keyboard | the button |

Stock Meshtastic probes both addresses at boot and uses whatever answers. It
never learns it is talking to a vape.

**Status:** working untethered, with no computer attached. The display renders,
and the single button does next-frame, select and back through tap, hold and
double-tap. Tested on **one board revision only** (`GV2024 0714v1`) with
Meshtastic **2.7.26** on a Seeed XIAO nRF52840 + Wio-SX1262 kit.

**Start here: [docs/GUIDE.md](docs/GUIDE.md)**

---

## Read this first

This project involves a lithium cell and a heating element in a plastic case.

- **The coil can start a fire.** Driving the coil MOSFET gate HIGH energises
  the heating element. The gate pin **varies by board revision** (PB0, PB8 and
  PA5 have all been seen). Nothing in this repository drives a gate HIGH, and
  the firmware parks PB8 and PA5 LOW at boot, but **PB0 is not parked**. Check
  your own board before soldering to any pin: see the safety section of the guide.
- **Use a protected lithium cell.** The Meshtastic firmware here never sleeps,
  and its low-voltage cutoff **does not work**: the board cannot measure its
  own battery (see [docs/HARDWARE.md](docs/HARDWARE.md)). A cell on the test
  rig was drained flat overnight. Protection has to come from the cell.
- **Back up your factory firmware before flashing.** `tools/vape.py` does it
  automatically the first time it sees a device. The factory image belongs to
  the manufacturer, so it is not in this repository and must never be added.
- **Never puff on a vape with a debug probe attached**, and never connect the
  probe's 3.3 V pin.

No warranty. You are responsible for what you build.

---

## Quick start

```bash
sudo apt install git openocd gcc-arm-none-eabi python3
```

```bash
tools/vape.py flash i2cslave
```

That identifies the vape, backs up its factory firmware, builds, flashes and
verifies. No compiler? Flash the prebuilt image instead:

```bash
tools/vape.py flash-file release/i2cslave.bin
```

Then solder three wires to a XIAO nRF52840 running stock Meshtastic and set two
config options. The [guide](docs/GUIDE.md) covers every step.

---

## What's here

| Path | |
|---|---|
| `docs/GUIDE.md` | the step-by-step build |
| `docs/WIRING.md` | debug probe hookup through the USB-C port |
| `docs/TROUBLESHOOTING.md` | symptom table and live diagnostics |
| `docs/HOW_IT_WORKS.md` | how the display and keyboard emulation work |
| `docs/HARDWARE.md` | pin map, panel power, battery and charging findings |
| `docs/GAMES.md` | Flappy, Slots and the two-game launcher |
| `docs/SDK.md`, `docs/FINDINGS.md` | upstream SDK reference and reverse-engineering notes |
| `examples/i2cslave/` | the Meshtastic display + keyboard firmware |
| `examples/flappy/`, `examples/slots/`, `examples/launcher/` | games |
| `src/` | the Vaporware SDK: display, button, battery, NV storage, app framework |
| `tools/vape.py` | identify, back up, build, flash, factory-reset |
| `tools/i2cslave_tool.py` | read the firmware's live diagnostics over SWD |
| `tools/check_connection.sh` | debug-link test |
| `tools/orient.sh`, `tools/watch_button.sh`, `tools/battery.py` | orientation, button and ADC diagnostics |
| `release/` | prebuilt `i2cslave` images with checksums |

Everything was developed and run on Linux with OpenOCD 0.12.0,
arm-none-eabi-gcc 15.3.1 and the Meshtastic Python CLI 2.7.11.

---

## Credits

Built on the [Vaporware SDK](https://github.com/ImoverEngineering/Vaporware) by
ImoverEngineering (MIT). The SDK, Flappy and Slots are theirs; the Meshtastic
display and keyboard firmware, the launcher and the Linux tooling were added here.

The debug port on the USB-C CC pins was first documented by
[ginbot86](https://github.com/ginbot86/ColorLCDVape-RE) and
[xbenkozx](https://github.com/xbenkozx/RAZ-RE), and popularised by
[Rip It Apart](https://ripitapart.com/2024/04/20/dispo-adventures-episode-1-reverse-engineering-and-running-windows-95-on-a-disposable-vape-with-a-colour-lcd-screen/).

[Meshtastic](https://meshtastic.org) is a trademark of Meshtastic LLC. This
project is not affiliated with or endorsed by Meshtastic, Raz, or any vape
manufacturer.

MIT licensed. See [LICENSE](LICENSE).

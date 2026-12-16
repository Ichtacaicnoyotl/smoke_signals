# Hardware notes

What was measured on the Raz DC25000, board `GV2024 0714v1`. Other board
revisions may differ. For the upstream reverse-engineering notes (LCD and
external flash pins, firmware functions), see [FINDINGS.md](FINDINGS.md); for
the pin definitions the code uses, see
[`src/include/config.h`](../src/include/config.h).

![The main board with the cell alongside](img/board-with-cell.jpg)

## Parts on the board

| Part | What |
|---|---|
| Nations N32G031K8Q7-1 | Cortex-M0 microcontroller, 64 KB flash, 8 KB RAM |
| GC9107 | 128×160 colour LCD controller, on a flex cable in a ZIF connector |
| GT25Q80A | external SPI flash holding the stock firmware's graphics |
| LP4068 | lithium charger, fed from the USB-C port |

## Pins that matter for this project

| Pin | Use |
|---|---|
| PA13 / PA14 | SWD, routed to the USB-C CC pins |
| PC14 (chip pin 2) | I2C SCL to the radio |
| PC15 (chip pin 3) | I2C SDA to the radio |
| PA7 | the button |
| PA4 + PA6 | panel power. Both HIGH cuts power to the display |
| PA6 | also the battery sense input (ADC channel 6) |
| PB2 | charger status from the LP4068 (LOW while charging) |
| PB8, PA5 | coil gates on this board. **HIGH fires the coil.** Parked LOW at boot |
| PB0 | coil gate on some other revisions. Not driven by this code |
| PB4 | labelled "backlight" in `config.h`. Wired to nothing |

PC14 and PC15 are the microcontroller's low-speed crystal pins. That oscillator
must stay off for them to work as plain pins.

## The PB4 backlight trap

`config.h` calls PB4 the backlight enable. On this board it is connected to
nothing: driving it changes nothing, and `display_set_backlight()` does
nothing.

The real control is **PA4 and PA6 both HIGH, which cuts the display's supply**.

This matters more than it sounds. With PB4 believed to work, blanking the
screen appears to work while saving no power at all, and a cell runs flat
overnight with the panel lit the whole time.

## Battery sensing does not work

Battery sense is on **PA6, ADC channel 6**. That part is solid.

What is not solid is every voltage derived from it:

- The SDK's battery driver wrote the ADC sample time to the wrong register, so
  channel 6 was being sampled with no sample time set. On the N32G031 the
  sample-time registers are 4 bits per channel, with channels 0 to 7 in the
  register at offset `0x14` and channels 8 to 15 at offset `0x10`.
- The published divider ratio of 0.71 (formula `raw × 1.41 × 3.0 / 4096`) was
  measured with that bug in place. It is **disproven**.
- With the sample time applied correctly, channel 6 reads full scale (4095)
  against a supply measured at about 3.06 V. The ADC saturates across the
  cell's usable range.
- PA6 is also one of the two panel power pins, so sampling the battery
  disturbs the display.

The consequences:

- `bat_level()` always reports full.
- The low-voltage cutoff in the Meshtastic firmware never fires.
- Voltages printed by `tools/battery.py` are not trustworthy. The tool is kept
  for its diagnostic modes (`--dump`, `--sweep`, `--vdda`), which are how the
  above was established.

**Use a protected cell.** That is the only battery protection in this build.

## Charging with one shared cell

Observed on the test rig on 2026-10-20, with the vape and the XIAO wired to one
cell (cell + to XIAO BAT+, cell − to XIAO BAT− and vape ground). In that
arrangement two chargers share the cell: the vape's LP4068 and the XIAO's own.

- **The vape's USB-C port does charge the cell.** With 5 V on the vape's port,
  the LP4068's status line on PB2 read LOW (charging).
- **Nothing shows it.** Meshtastic reports "charging" only when the XIAO's own
  USB has power, and the vape firmware does not read PB2.
- Plug in **one port at a time**.
- A USB-C to USB-C charger may not switch on through the vape's port, because
  its CC pins are the debug port. A USB-A to USB-C cable works.
- **Never connect ground to the vape's 5 V pad.**

The two-cell arrangement (each board on its own cell) is the one that was run
untethered and verified first.

## Identifying what is on a vape

All `GV2024 0714v1` units examined carried the same factory image, with one
exception that had a second, different stock image. `tools/vape.py info`
reports whether a vape is running a known stock image, a build from this
repository, or something unrecognised.

`tools/vape.py` identifies each vape by the microcontroller's factory-set
unique ID, which survives reflashing.

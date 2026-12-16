# How it works

The firmware is one file: [`examples/i2cslave/src/main.c`](../examples/i2cslave/src/main.c).

## Two devices on one bus

Stock Meshtastic scans the I2C bus at boot and enables drivers for what it
finds. The vape answers at two addresses:

| Address | Device it imitates | Used for |
|---|---|---|
| `0x3C` | SSD1306 128×64 OLED | display |
| `0x5F` | M5Stack CardKB | keyboard |

The microcontroller's I2C lines are a software (bit-banged) I2C slave on PC14
(SCL) and PC15 (SDA), two otherwise unused pads on the tested board.

## Display

The firmware decodes the SSD1306 command and data stream into a 128×64
one-bit framebuffer, then draws it at twice the height on the vape's 128×160
colour panel, in green on black.

Rendering happens **inside the I2C transaction**, while the slave holds SCL
low (clock stretching). The radio simply waits, so no bytes are lost while the
panel is being written.

### Addressing mode

An SSD1306 can be written in page mode or horizontal mode, and Meshtastic's
partial updates set a column/page window first (commands `0x21` and `0x22`).
Windowed updates decoded in page mode come out garbled, so the decoder treats
a window command as implying horizontal mode.

### Orientation

The SSD1306 has its own flip commands, and the vape's panel is mounted
differently between units. `orient` is a two-bit setting applied on top:
bit 0 flips X, bit 1 flips Y. It can be changed live over the debug probe
(`tools/orient.sh`) or set at build time (`ORIENT_DEFAULT`).

## Keyboard

Meshtastic polls a CardKB for one byte about every 20 ms; `0x00` means no key.
The vape answers with a keycode when the button has produced one. That is the
whole protocol, which is why Meshtastic needs no changes.

| Gesture | Keycode |
|---|---|
| Tap | 183 (RIGHT) |
| Hold ≥ 600 ms | 13 (Enter) |
| Double tap | 27 (Esc) |

A tap is held back about 350 ms to see whether a second one follows.

## Panel power

When Meshtastic blanks the display it sends the SSD1306 "display off" command.
The firmware responds by cutting power to the panel (PA4 and PA6 HIGH), which
is what makes `display.screen_on_secs` save real power.

Cutting power means the panel controller loses its state, so waking needs a
full re-initialisation. That runs from the main loop, never inside the
"display on" handler, because the handler runs inside a transaction that is
holding the clock line.

## Recovering from awkward states

**The radio goes away (`mesh_gone`).** Only a "display on" command from the
radio re-powers the panel. If keyboard polling stops for 3 seconds, the
firmware concludes the radio is gone, and a button press then powers the panel
up locally. Without this the vape would sit dark indefinitely, alive but
unable to show it.

**The vape is reflashed while the radio keeps running (`FORCE_RENDER_BYTES`).**
The radio then sends only partial updates, so no full window ever completes,
and the bus is never quiet long enough for the idle-time render because the
keyboard is polled every 20 ms. Both render triggers fail together. So a full
frame's worth of received data forces a render.

## Diagnostics mailbox

The firmware keeps a block of counters at a fixed RAM address (`0x20001800`)
so a debug probe can read them while the core runs. `tools/i2cslave_tool.py`
decodes it. See [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

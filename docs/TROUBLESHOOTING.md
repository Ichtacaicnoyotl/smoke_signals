# Troubleshooting

For debug-probe connection problems, see [WIRING.md](WIRING.md#when-it-will-not-connect).

## Symptoms

| Symptom | Cause and fix |
|---|---|
| Screen stays blue | Meshtastic booted before the vape was ready, or it has not finished its boot scan. Wait 70 seconds, then reboot the XIAO |
| Display works, button does nothing | `canned_message.allow_input_source` is empty. Set it to `_any` |
| Button works only while the ST-Link is plugged in | Missing ground wire between vape and XIAO |
| Screen frozen with content on it, button dead | Same missing ground. Frozen means powered but receiving nothing |
| Screen black, vape seems dead | The radio stopped polling while the panel was off. Press the button: the firmware powers the panel back up by itself |
| Screen stuck magenta after reflashing the vape | The radio is sending partial updates only. Clears in about a second, or press the button |
| Display upside down or mirrored | Orientation is per device. See [the guide](GUIDE.md#10-if-the-screen-is-upside-down-or-mirrored) |
| Garbled display | See "Looking at the framebuffer" below |
| Vape's USB-C port "doesn't charge" on a single shared cell | It probably does; nothing shows it. See [HARDWARE.md](HARDWARE.md#charging-with-one-shared-cell) |

## Screen colours before the UI appears

Until the first frame is drawn, the firmware shows a solid colour as a
progress indicator:

| Colour | Meaning |
|---|---|
| Blue | waiting; nothing has addressed the vape |
| Yellow | something addressed the display at `0x3C` |
| Green | the display probe was answered |
| Magenta | the radio is writing display data |

## Reading the vape's own diagnostics

The firmware keeps live counters in RAM that can be read over the debug probe
while it runs:

```bash
python3 tools/i2cslave_tool.py read 3
```

| Field | Healthy |
|---|---|
| `magic` | `0x53433249`. Anything else means the sample is junk (see below) |
| `other_addr` | rises by about 110 per Meshtastic boot scan |
| `hits_w`, `wbytes` | climbing: the display is being addressed |
| `frames` | climbing: it is actually drawing |
| `kbd_polls` | climbing: the keyboard was found |
| `kbd_sent` | goes up by one per gesture |
| `last_addr` | `0x78` (display) or `0xbf` (keyboard) |
| `mesh_gone` | `0`: the radio is present |
| `timeouts`, `glitches` | near zero |

`last_addr = 0xff` with `glitches` climbing into the thousands means a
**floating bus**: a disconnected wire or a missing ground.

Two traps when reading these:

- **Attaching the probe resets the vape**, and the firmware takes about 800 ms
  to start. A read in that window returns uninitialised memory and looks
  exactly like dead firmware. The tool retries through it; if you read memory
  by hand, wait first.
- **Meshtastic's boot scan takes about 70 seconds to show up.** All-zero
  counters before then look exactly like broken wiring.

Other modes of the same tool:

| Command | Does |
|---|---|
| `python3 tools/i2cslave_tool.py observe 120` | log counter changes for 120 seconds |
| `python3 tools/i2cslave_tool.py loop` | reboot the XIAO over USB, wait for its boot scan, print what changed and a PASS/CHECK verdict |

`loop` needs the `meshtastic` CLI. Set `XIAO_PORT` if the radio is not on
`/dev/ttyACM0`.

## Is the button being seen?

```bash
tools/watch_button.sh
```

Prints the button and display counters once a second for 40 seconds. Press the
button while it runs.

- `btn_now` is 1 while held: the input sees the button.
- `keys` climbing: a full press and release produced a keycode.
- `keys` climbing with the screen still dark: the firmware is fine and the
  panel or its power path is at fault. One test unit had exactly this fault.

## Looking at the framebuffer

When the panel shows something wrong, read the firmware's framebuffer out of
RAM and look at it as an image, instead of guessing from the panel. That
separates a decoding bug (the buffer is wrong) from a panel or orientation
problem (the buffer is right). The buffer is the `fb` symbol in
`examples/i2cslave/build/i2cslave.elf`: 1024 bytes, 8 pages of 128 columns,
laid out like SSD1306 display RAM.

## Starting over

```bash
tools/vape.py factory-reset
```

restores the factory firmware saved when the vape was first seen.

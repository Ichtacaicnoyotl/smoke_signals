# Prebuilt firmware

Built from this repository with arm-none-eabi-gcc 15.3.1, for the Raz DC25000
board `GV2024 0714v1`.

| File | Orientation |
|---|---|
| `i2cslave.bin` | default (`ORIENT_DEFAULT=0`) |
| `i2cslave-rot180.bin` | rotated 180° (`ORIENT_DEFAULT=3`) |

Panels are mounted differently between units. Flash the default first; if the
Meshtastic UI is upside down, flash the other one.

Check the files against `SHA256SUMS`:

```bash
cd release && sha256sum -c SHA256SUMS
```

Flash through `tools/vape.py`, which backs up the vape's factory firmware the
first time it sees the device:

```bash
tools/vape.py flash-file release/i2cslave.bin
```

These are builds of the open-source firmware in `examples/i2cslave/`. They
contain no manufacturer code. Read the safety section of
[docs/GUIDE.md](../docs/GUIDE.md) before flashing: these images idle PC14 and
PC15 HIGH, which is only known to be safe on the tested board revision.

# Games

Flappy and Slots come from the upstream
[Vaporware SDK](https://github.com/ImoverEngineering/Vaporware). The launcher
that combines them was added here.

| Name | What |
|---|---|
| `flappy` | Flappy Bird on the 128×160 panel. Tap to flap |
| `slots` | slot machine. Spins and wins are saved across power cycles |
| `launcher` | both games in one image. **Hold the button 10 seconds to swap** |

```bash
tools/vape.py flash launcher
```

Or run `tools/vape.py` with no arguments for a menu. As with the Meshtastic
firmware, the factory image is backed up the first time a vape is seen, and
`tools/vape.py factory-reset` puts it back.

Flappy shows a "VAPE NOW" prompt as part of the game. It is text only: nothing
here drives the coil.

## How the launcher works

Both games were written as standalone apps, so each defines the same entry
points (`app_init`, `app_update` and so on). `flappy_wrap.c` and
`slots_wrap.c` include each game with those names redefined, so both link into
one image. The launcher stores which game is selected in flash (NV slot
`NV_KEY_APP_0`) and resets to switch.

One trap if you extend it: a wrapper that forwards to a name it also redefines
calls itself. On this chip, with 8 KB of RAM, unbounded recursion shows up as
a hang or a garbled screen, not a clean fault.

## Slots desktop simulator

The slot machine's game logic can be built for the desktop with SDL2, for
working on it without a device:

```bash
sudo apt install gcc libsdl2-dev
```

```bash
examples/slots/sim/build_sim.sh
```

## Writing your own

[SDK.md](SDK.md) is the upstream framework reference. Add your app under
`examples/<name>/` and add a row for it to the `GAMES` table in
`tools/vape.py`.

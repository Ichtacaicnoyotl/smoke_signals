#!/bin/bash
# build_sim.sh — compile and run the slot machine desktop simulator (needs gcc + SDL2).
#   sudo apt install gcc libsdl2-dev
set -e

HERE="$(cd "$(dirname "$0")" && pwd)"
SLOTS="$(dirname "$HERE")"
SDK="$(cd "$SLOTS/../../src" && pwd)"
OUT="$HERE/slots_sim"

echo "[Building slot machine sim...]"
gcc -O2 -Wall -Wextra \
    -I"$SDK/include" \
    -I"$SLOTS/include" \
    -I"$HERE" \
    "$SLOTS/src/slots.c" \
    "$HERE/display_stub.c" \
    "$HERE/system_stub.c" \
    "$HERE/vape_stub.c" \
    "$HERE/sim_main.c" \
    $(sdl2-config --cflags --libs) \
    -lm \
    -o "$OUT"

echo "[Build OK -> $OUT]"
echo "Running..."
"$OUT"

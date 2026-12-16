#!/bin/sh
# orient.sh N — set the i2cslave display orientation live over SWD and force a
# full redraw, to find the right value for YOUR panel without reflashing.
# N is a bitmask: bit0 = flip X, bit1 = flip Y.
#   0 = as-sent   1 = mirror X   2 = flip Y   3 = rotate 180 (X+Y)
#
# The change lasts until the vape loses power. To make it permanent, rebuild:
#   VAPE_CFLAGS=-DORIENT_DEFAULT=N python3 tools/vape.py flash i2cslave
#
# The variable addresses move whenever the firmware is rebuilt, so they are
# read from the ELF of the build that is on the vape. That means this script
# only works on firmware you built here (examples/i2cslave/build/), not on a
# prebuilt release/*.bin.
set -e
ROOT=$(dirname "$(dirname "$(readlink -f "$0")")")
ELF="$ROOT/examples/i2cslave/build/i2cslave.elf"

case "$1" in 0|1|2|3) ;; *) echo "usage: $0 <0|1|2|3>" >&2; exit 1;; esac
[ -f "$ELF" ] || { echo "no $ELF - build and flash i2cslave from source first" >&2; exit 1; }

addr() { arm-none-eabi-nm "$ELF" | awk -v s="$1" '$3 == s { print $1 }'; }
ORIENT=$(addr orient)
S=$(addr S)
[ -n "$ORIENT" ] && [ -n "$S" ] || { echo "could not find orient / S in $ELF" >&2; exit 1; }
DMIN=$(printf '0x%x' $((0x$S + 18)))    # offsetof(S, dmin); dmax is the next byte
DMAX=$(printf '0x%x' $((0x$S + 19)))

openocd -f "$ROOT/examples/flappy/n32g031.openocd.cfg" \
  -c "reset_config none" -c init \
  -c "mwb 0x$ORIENT $1" \
  -c "mwb $DMIN 0" -c "mwb $DMAX 7" \
  -c shutdown 2>&1 | grep -iE "error|fail" || true
echo "orient = $1 (bit0=flipX bit1=flipY); full redraw forced"

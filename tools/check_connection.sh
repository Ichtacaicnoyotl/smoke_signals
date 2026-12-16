#!/bin/bash
# check_connection.sh — test the ST-Link → N32G031 SWD link (Linux, no WSL)
#
# Usage:
#   tools/check_connection.sh            one attempt at 1 MHz
#   tools/check_connection.sh 200        one attempt at 200 kHz
#   tools/check_connection.sh --loop     retry every 2 s until it connects (Ctrl+C to stop)
#   tools/check_connection.sh --fast     retry every ~0.2 s to catch a brief SWD window
#                                        after a reboot; leaves the chip HALTED on success
#
# Success prints the first 4 words of flash. "unable to connect to the target"
# means the chip never answered: check wiring (docs/WIRING.md).

CFG="$(cd "$(dirname "$0")/.." && pwd)/examples/flappy/n32g031.openocd.cfg"
SPEED=1000
LOOP=0
FAST=0
DELAY=2
AFTER=resume

for arg in "$@"; do
    case "$arg" in
        --loop) LOOP=1 ;;
        --fast) LOOP=1; FAST=1; DELAY=0.2; AFTER="echo {left halted}" ;;
        [0-9]*) SPEED="$arg" ;;
        *) echo "unknown argument: $arg"; exit 2 ;;
    esac
done

attempt() {
    timeout 10 openocd -f "$CFG" \
        -c "adapter speed $SPEED" \
        -c "tcl_port disabled; telnet_port disabled; gdb_port disabled" \
        -c init \
        -c halt \
        -c "mdw 0x08000000 4" \
        -c "$AFTER" \
        -c exit 2>&1
}

n=0
while :; do
    n=$((n + 1))
    out="$(attempt)"
    if echo "$out" | grep -q "0x08000000:"; then
        [ "$FAST" -eq 1 ] && echo
        echo "CONNECTED (attempt $n, $SPEED kHz)"
        [ "$FAST" -eq 1 ] && echo "Chip is HALTED — screen frozen until next OpenOCD resume/reset."
        echo "$out" | grep -E "Target voltage|0x08000000:"
        exit 0
    fi
    if [ "$LOOP" -eq 0 ]; then
        echo "FAILED ($SPEED kHz)"
        echo "$out" | grep -E "Target voltage|Error"
        exit 1
    fi
    if [ "$FAST" -eq 1 ]; then
        printf '\rattempt %d failed (Ctrl+C to stop)' "$n"
    else
        echo "attempt $n failed: $(echo "$out" | grep -m1 Error)"
    fi
    sleep "$DELAY"
done

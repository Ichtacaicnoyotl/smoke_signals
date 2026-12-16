#!/bin/sh
# watch_button.sh — live view of the button and display counters while you
# press the button. Press it a few times during the 40 s window.
#
# IMPORTANT: attaching resets the vape, and main() spends ~800 ms in
# clock_boost_48mhz() + display_init() before it writes the mailbox magic.
# Reading inside that window returns uninitialised SRAM and looks exactly
# like dead firmware — see the snap() docstring in tools/i2cslave_tool.py.
# This script therefore waits 3 s before its first sample and prints magic on
# every line so a bad read is obvious rather than silently misleading.
#
# What to look for:
#   magic 53433249        — firmware is up. Anything else: the sample is junk.
#   btn_now 1 while held  — the PA7 input sees the button at all
#   keys climbing         — a full press+release produced a keycode
#   last_key 183/13/27    — tap / hold / double-tap
#   mesh_gone 1           — no radio, so emit_key() also requests a panel wake
#
# keys climbing with the screen still dark means the firmware is doing
# everything correctly and the panel itself is at fault.
set -e
ROOT=$(dirname "$(dirname "$(readlink -f "$0")")")

openocd -f "$ROOT/examples/flappy/n32g031.openocd.cfg" \
  -c init -c "sleep 3000" \
  -c 'echo "  magic     loops  keys  last_key  btn_now  mesh_gone  disp_on"' \
  -c 'for {set t 0} {$t < 40} {incr t} {
        set mg [lindex [split [string trim [capture {mdw 0x20001800 1}]]] 1]
        set lp [lindex [split [string trim [capture {mdw 0x20001804 1}]]] 1]
        set ky [lindex [split [string trim [capture {mdw 0x20001894 1}]]] 1]
        set lk [lindex [split [string trim [capture {mdw 0x20001898 1}]]] 1]
        set bn [lindex [split [string trim [capture {mdw 0x2000189c 1}]]] 1]
        set mgone [lindex [split [string trim [capture {mdw 0x200018ac 1}]]] 1]
        set dsp [lindex [split [string trim [capture {mdw 0x20001884 1}]]] 1]
        echo "  $mg  $lp  $ky  $lk  $bn  $mgone  $dsp"
        sleep 1000
      }' \
  -c shutdown 2>&1 | grep -viE '^info|^warn|^open on|^licensed|^for bug|^\s*http|^none'

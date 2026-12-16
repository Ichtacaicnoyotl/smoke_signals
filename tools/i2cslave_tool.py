#!/usr/bin/env python3
"""i2cslave_tool.py — build/flash/inspect examples/i2cslave and run the
Meshtastic test loop without a human (docs/MESHTASTIC_DISPLAY.md).

  python3 tools/i2cslave_tool.py build
  python3 tools/i2cslave_tool.py flash            # build + flash + readback verify
  python3 tools/i2cslave_tool.py read [N]         # N mailbox snapshots, 1 s apart
  python3 tools/i2cslave_tool.py loop [--flash]   # (flash,) reboot XIAO, wait for its
                                                  # boot scan + settle, print deltas
  python3 tools/i2cslave_tool.py observe SECONDS  # log counter changes over time

The XIAO is rebooted with the Meshtastic CLI (`pip install meshtastic`, tested
with 2.7.11): `meshtastic --port PORT --timeout 30 --reboot`. Set MESHTASTIC to
the CLI path if it is not on PATH, and XIAO_PORT if it is not /dev/ttyACM0.

Uses the shared ST-Link through tools/vape.py. Only run it when the user has
said the probe is free.
"""
import os, sys, time, subprocess

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vape  # noqa: E402

MB_ADDR, LOG_ADDR = 0x20001800, 0x20001900
# Mailbox layout: must match `Mb` in examples/i2cslave/src/main.c.
FIELDS = (["magic", "loops", "starts", "other_addr", "hits_w", "hits_r", "reads", "wbytes",
           "stops", "timeouts", "log_len", "last_addr"]
          + ["tmo%d" % i for i in range(5)] + ["fb%d" % i for i in range(9)]
          + ["rx_start", "rx_stop", "glitches", "frames", "last_draw_ms", "max_draw_ms", "win", "disp_on"]
          # CardKB keyboard at 0x5F — appended in main.c, so offsets above are unchanged
          + ["kbd_polls", "kbd_sent", "kbd_writes", "keys", "last_key", "btn_now"]
          # low-voltage cutoff — appended in main.c, offsets above unchanged
          + ["bat_raw", "bat_cut", "bat_mode", "mesh_gone"])
MAGIC = 0x53433249
MESHTASTIC = os.environ.get("MESHTASTIC", "meshtastic")
XIAO_PORT = os.environ.get("XIAO_PORT", "/dev/ttyACM0")


def snap(s, settle=5.0):
    """Read the mailbox, waiting out the firmware's boot before giving up.

    Attaching OpenOCD resets the target, and main() spends ~800 ms in
    clock_boost_48mhz() + display_init() before it writes the magic. Reading
    immediately therefore returns uninitialised SRAM and looks exactly like
    "the firmware is dead" -- which cost real debugging time [2026-09-30].
    Retry through that window instead of failing on the first sample."""
    deadline = time.time() + settle
    while True:
        w = vape.parse_words(s.cmd("mdw 0x%08X %d" % (MB_ADDR, len(FIELDS))), MB_ADDR, len(FIELDS))
        d = {n: int(x, 16) for n, x in zip(FIELDS, w)}
        if d["magic"] == MAGIC:
            return d
        if time.time() >= deadline:
            raise vape.VapeError("mailbox magic 0x%08X after %.0fs: i2cslave is not running"
                                 % (d["magic"], settle))
        time.sleep(0.25)


def log_bytes(s, d):
    n = min(d["log_len"], 256)
    if not n:
        return b""
    words = vape.parse_words(s.cmd("mdw 0x%08X %d" % (LOG_ADDR, (n + 3) // 4)), LOG_ADDR, (n + 3) // 4)
    return b"".join(int(x, 16).to_bytes(4, "little") for x in words)[:n]


def fmt(d):
    return " ".join("%s=%s" % (k, hex(v) if k in ("magic", "last_addr", "win") else v)
                    for k, v in d.items() if v)


def reboot_xiao():
    return subprocess.Popen([MESHTASTIC, "--port", XIAO_PORT, "--timeout", "30", "--reboot"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def cmd_loop(flash):
    t = time.time()
    lap = lambda m: print("[%5.1fs] %s" % (time.time() - t, m), flush=True)
    if flash:
        vape.flash_bin(vape.build("i2cslave"))
        lap("flashed")
    s = vape.OcdSession()
    try:
        base = snap(s)
        lap("armed (other_addr=%d)" % base["other_addr"])
        rb = reboot_xiao()
        seen, last, quiet, t0 = None, base["starts"], time.time(), time.time()
        while time.time() - t0 < 120:
            d = snap(s)
            if d["starts"] != last:
                last, quiet = d["starts"], time.time()
            if seen is None and d["other_addr"] >= base["other_addr"] + 100:   # ~111 per scan
                seen = time.time()
                lap("boot scan seen")
            if seen and time.time() - quiet > 3 and time.time() - seen > 5:
                break
            time.sleep(0.5)
        else:
            lap("TIMEOUT (%s)" % ("no boot scan" if seen is None else "bus never settled"))
        out = rb.communicate(timeout=90)[0]
        # The CLI often reports "Connection timed out" because the XIAO drops off USB
        # as it reboots; that's only a problem when no boot scan was seen.
        if seen is None:
            print("  meshtastic reboot exited %d: %s" % (rb.returncode, out.strip()[-300:]))
        d = snap(s)
        skip = ("magic", "last_addr", "log_len", "loops", "last_draw_ms", "max_draw_ms", "win", "disp_on")
        delta = {k: d[k] - base[k] for k in d if k not in skip}
        lap("delta: " + " ".join("%s=%d" % kv for kv in delta.items() if kv[1])
            + " | last_draw_ms=%d max_draw_ms=%d win=0x%08X disp_on=%d"
            % (d["last_draw_ms"], d["max_draw_ms"], d["win"], d["disp_on"]))
        errors = delta["timeouts"] + delta["glitches"]
        print("RESULT:", "PASS" if seen and errors == 0 and delta["frames"] > 0 else "CHECK", flush=True)
    finally:
        s.close()


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    c = argv[0]
    if c == "build":
        p = vape.build("i2cslave")
        print(p, os.path.getsize(p))
    elif c == "flash":
        vape.flash_bin(vape.build("i2cslave"))
    elif c == "loop":
        cmd_loop("--flash" in argv)
    elif c in ("read", "observe"):
        s = vape.OcdSession()
        try:
            if c == "read":
                for i in range(int(argv[1]) if len(argv) > 1 else 1):
                    d = snap(s)
                    print(fmt(d), flush=True)
                    if i == 0 and d["log_len"]:
                        print("log:", log_bytes(s, d).hex(" "))
                    time.sleep(1)
            else:
                t0, last = time.time(), None
                while time.time() - t0 < float(argv[1]):
                    d = snap(s)
                    key = (d["other_addr"], d["timeouts"], d["glitches"], d["frames"])
                    if key != last:
                        print(time.strftime("%T"), fmt(d), flush=True)
                        last = key
                    time.sleep(2)
        finally:
            s.close()
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except vape.VapeError as e:
        print("Error:", e)
        sys.exit(1)

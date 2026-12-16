#!/usr/bin/env python3
"""vape.py — identify a connected vape, back up its firmware, flash games, factory-reset.

Linux, OpenOCD + ST-Link (no WSL). Wiring: docs/WIRING.md.

Usage:
    tools/vape.py                 interactive menu
    tools/vape.py info            show the connected vape and exit
    tools/vape.py flash <name>    build + flash one firmware (i2cslave, flappy, slots, launcher)
    tools/vape.py flash-file F    flash a prebuilt .bin (e.g. release/i2cslave.bin); no compiler needed
    tools/vape.py backup          save a copy of the firmware currently on the vape
    tools/vape.py factory-reset   restore the stock firmware for this vape

Every vape is identified by the N32G031's 96-bit UID (0x1FFFF4FC), which is
factory-programmed and survives reflashing. The board version (e.g.
"GV2024 1210V9", shown by the stock firmware when the button is held ~10 s)
is not readable over SWD, so it is asked for once and remembered.

Registry: firmware/devices.json (firmware/ is gitignored)
    boards/<BOARD>/stock_<uid>.bin     stock firmware, used for factory reset
    boards/<BOARD>/snapshot_<uid>_<time>.bin   manual backups

A vape whose firmware is neither a known stock image nor a Vaporware build is
treated as factory firmware and backed up automatically before anything is
flashed. delay_hit is deliberately not offered: it drives the coil gate HIGH.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SDK = os.path.join(ROOT, "src")
CFG = os.path.join(ROOT, "examples", "flappy", "n32g031.openocd.cfg")
GEN = os.path.join(ROOT, "examples", "slots", "gen_direct_flash.py")  # accepts argv
FW_DIR = os.path.join(ROOT, "firmware")
REGISTRY = os.path.join(FW_DIR, "devices.json")
LEGACY_STOCK = {"GV2024 1210V9": os.path.join(FW_DIR, "gv2024_1018v8_stock.bin")}  # file named before the version was read correctly

UID_ADDR, UID_WORDS = 0x1FFFF4FC, 3
UCID_ADDR, UCID_WORDS = 0x1FFFF4D0, 4
FLASH_BASE, FLASH_SIZE = 0x08000000, 64 * 1024
WAIT_S = 120

CPU = ["-mcpu=cortex-m0", "-mthumb"]
SDK_DRIVERS = ["system", "display", "vape", "button", "battery", "nv", "app"]
STANDALONE_DRIVERS = ["system", "display", "battery"]

# name: (kind, app sources, description)
# "sdk"  = SDK startup.s + n32g031.ld + all SDK drivers; the app provides app_* hooks.
# "bare" = SDK startup.s + n32g031.ld, no SDK drivers; the app lists what it needs and provides main().
GAMES = {
    "i2cslave":   ("bare",       ["src/main.c", "../../src/src/system.c", "../../src/src/display.c",
                                  "../../src/src/battery.c"],
                   "Meshtastic display + keyboard (SSD1306 at 0x3C, CardKB at 0x5F)"),
    "flappy":     ("sdk",        ["src/flappy.c"],               "Flappy Bird (tap to flap)"),
    "slots":      ("sdk",        ["src/slots.c", "src/main.c"],  "Slot machine with saved high score"),
    "launcher":   ("sdk",        ["src/launcher.c", "src/flappy_wrap.c", "src/slots_wrap.c",
                                  "../slots/src/slots.c"],
                   "Flappy + Slots in one image; hold the button 10 s to swap"),
}
TARGETS = dict(GAMES)


class VapeError(Exception):
    pass


# ── Registry ────────────────────────────────────────────────────────────

def slug(board):
    return re.sub(r"[^A-Za-z0-9]+", "_", board).strip("_")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load_registry():
    if os.path.exists(REGISTRY):
        with open(REGISTRY) as f:
            return json.load(f)
    reg = {"boards": {}, "devices": {}}
    for board, path in LEGACY_STOCK.items():   # backups made before this tool existed
        if os.path.exists(path):
            with open(path, "rb") as f:
                add_stock_image(reg, board, f.read(), uid=None, name="stock_imported.bin")
    save_registry(reg)
    return reg


def save_registry(reg):
    os.makedirs(FW_DIR, exist_ok=True)
    tmp = REGISTRY + ".tmp"
    with open(tmp, "w") as f:
        json.dump(reg, f, indent=2)
    os.replace(tmp, REGISTRY)


def add_stock_image(reg, board, data, uid, name=None):
    h = sha256(data)
    images = reg["boards"].setdefault(board, {"stock_images": []})["stock_images"]
    for img in images:
        if img["sha256"] == h:
            return img
    rel = os.path.join("boards", slug(board), name or "stock_%s.bin" % uid)
    path = os.path.join(FW_DIR, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    img = {"file": rel, "sha256": h, "source_uid": uid,
           "saved": datetime.date.today().isoformat()}
    images.append(img)
    return img


def find_stock_by_hash(reg, h):
    for board, info in reg["boards"].items():
        for img in info["stock_images"]:
            if img["sha256"] == h:
                return board, img
    return None, None


def stock_for_device(reg, uid):
    """Prefer the stock image dumped from this exact vape, else any for its board."""
    board = reg["devices"].get(uid, {}).get("board")
    images = reg["boards"].get(board, {}).get("stock_images", [])
    own = [i for i in images if i["source_uid"] == uid]
    return (own or images or [None])[0]


# ── OpenOCD ─────────────────────────────────────────────────────────────

def openocd(cmds, cwd=None, timeout=60):
    """Run OpenOCD commands after init, retrying until the vape answers."""
    args = ["openocd", "-f", CFG, "-c", "tcl_port disabled; telnet_port disabled; gdb_port disabled",
            "-c", "init"]
    for c in cmds:
        args += ["-c", c]
    args += ["-c", "exit"]
    deadline = time.time() + WAIT_S
    warned = False
    while True:
        try:
            p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout)
            out = p.stdout + p.stderr
        except subprocess.TimeoutExpired:
            out = "timeout"
        if "init mode failed" not in out and out != "timeout":
            return out
        if time.time() > deadline:
            raise VapeError("no vape answering on SWD (wiring? asleep? press the button)")
        if not warned:
            print("  Waiting for the vape (up to %ds) — press its button if it's asleep..." % WAIT_S)
            warned = True
        time.sleep(0.3)


def parse_words(out, addr, count):
    words = []
    for line in out.splitlines():
        m = re.match(r"^0x([0-9a-f]+):((?:\s+[0-9a-f]{8})+)", line.strip())
        if m:
            base = int(m.group(1), 16)
            for i, w in enumerate(m.group(2).split()):
                if addr <= base + 4 * i < addr + 4 * count:
                    words.append(w)
    if len(words) != count:
        raise VapeError("could not read 0x%08X from the vape" % addr)
    return words


def read_vape():
    """Return (uid, ucid, flash bytes). Halts briefly, then resumes."""
    with tempfile.TemporaryDirectory() as tmp:
        dump = os.path.join(tmp, "flash.bin")
        out = openocd(["halt",
                       "mdw 0x%08X %d" % (UID_ADDR, UID_WORDS),
                       "mdw 0x%08X %d" % (UCID_ADDR, UCID_WORDS),
                       "dump_image %s 0x%08X %d" % (dump, FLASH_BASE, FLASH_SIZE),
                       "resume"])
        if not os.path.exists(dump) or os.path.getsize(dump) != FLASH_SIZE:
            raise VapeError("flash dump failed:\n" + out)
        with open(dump, "rb") as f:
            data = f.read()
    uid = "".join(parse_words(out, UID_ADDR, UID_WORDS))
    ucid = "".join(parse_words(out, UCID_ADDR, UCID_WORDS))
    return uid, ucid, data


def flash_bin(bin_path):
    """Write bin_path to flash via the direct-PG TCL generator, then verify."""
    with tempfile.TemporaryDirectory() as tmp:
        tcl = os.path.join(tmp, "direct_flash.tcl")
        subprocess.run([sys.executable, GEN, bin_path, tcl], check=True, capture_output=True)
        with open(tcl) as f:
            verify = re.search(r"dump_image (\S+)", f.read()).group(1)
        if os.path.exists(verify):
            os.remove(verify)
        size = os.path.getsize(bin_path)
        print("  Writing %d bytes..." % size)
        out = openocd(["source %s" % tcl], cwd=tmp, timeout=900)
        errors = [l for l in out.splitlines() if l.startswith("Error")]
        if errors:
            raise VapeError("flash reported errors:\n" + "\n".join(errors))
        with open(bin_path, "rb") as a:
            want = a.read()
        want += b"\xff" * (-len(want) % 4)   # generator pads to a word boundary
        if not os.path.exists(verify) or open(verify, "rb").read()[:len(want)] != want:
            raise VapeError("readback does NOT match — the vape may not boot; try again")
    print("  Verified. Firmware is running.")


class OcdSession:
    """A long-running OpenOCD driven over its TCL port, for many small commands."""

    LOG = "/tmp/vape_openocd_session.log"

    def __init__(self, port=6666, attempts=8):
        self.port = port
        for attempt in range(attempts):     # the SWD link is flaky: OpenOCD may exit on init
            if self._start():
                return
            print("  OpenOCD could not attach (attempt %d of %d), retrying..." % (attempt + 1, attempts))
            time.sleep(1.0)
        raise VapeError("OpenOCD did not start (no vape answering? press its button); see %s" % self.LOG)

    def _start(self):
        # Log to a file: an undrained PIPE fills up (~64 KB of warnings) and blocks OpenOCD.
        self.log = open(self.LOG, "w")
        self.sock = None
        self.proc = subprocess.Popen(
            ["openocd", "-f", CFG, "-c", "tcl_port %d; telnet_port disabled; gdb_port disabled" % self.port],
            stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.time() + 10
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                self.sock.settimeout(60)
                return True
            except OSError:
                if self.proc.poll() is not None or time.time() > deadline:
                    self.close()
                    return False
                time.sleep(0.2)

    def cmd(self, c):
        self.sock.sendall((c + "\x1a").encode())
        buf = b""
        while not buf.endswith(b"\x1a"):
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                raise VapeError("OpenOCD stopped answering (see %s)" % self.LOG)
            if not chunk:
                raise VapeError("OpenOCD connection closed")
            buf += chunk
        return buf[:-1].decode(errors="replace")

    def fresh_start(self, first, count):
        """Reset-halt, zero a mailbox, then run: SRAM survives resets, so stale
        values from an earlier run must never be mistaken for a fresh boot."""
        self.cmd("reset halt")
        time.sleep(0.5)                   # commands right after reset halt can be lost
        for a in range(first, first + 4 * count, 4):
            self.write32(a, 0)
        self.cmd("resume")

    def read32(self, addr):
        out = self.cmd("mdw 0x%08X" % addr)
        return int(parse_words(out, addr, 1)[0], 16)

    def write32(self, addr, value):
        self.cmd("mww 0x%08X 0x%08X" % (addr, value))

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.log.close()


# ── Build ───────────────────────────────────────────────────────────────

def build(name):
    kind, srcs, _ = TARGETS[name]
    d = os.path.join(ROOT, "examples", name)
    b = os.path.join(d, "build")
    os.makedirs(b, exist_ok=True)
    cflags = CPU + ["-I" + os.path.join(SDK, "include"), "-I" + os.path.join(d, "include"),
                    "-Os", "-ffunction-sections", "-fdata-sections", "-std=c11"]
    cflags += os.environ.get("VAPE_CFLAGS", "").split()   # e.g. -DORIENT_DEFAULT=3 for i2cslave
    if kind == "sdk":
        startup, ld, drivers = os.path.join(SDK, "src", "startup.s"), os.path.join(SDK, "n32g031.ld"), SDK_DRIVERS
    elif kind == "bare":
        startup, ld, drivers = os.path.join(SDK, "src", "startup.s"), os.path.join(SDK, "n32g031.ld"), []
    else:
        startup, ld, drivers = os.path.join(d, "src", "startup.s"), os.path.join(d, "n32g031.ld"), STANDALONE_DRIVERS

    def cc(args):
        p = subprocess.run(["arm-none-eabi-gcc"] + args, capture_output=True, text=True)
        if p.returncode:
            raise VapeError("build failed:\n" + p.stderr)

    print("  Building %s..." % name)
    objs = [os.path.join(b, "startup.o")]
    cc(CPU + ["-x", "assembler-with-cpp", "-c", startup, "-o", objs[0]])
    for m in drivers:
        objs.append(os.path.join(b, m + ".o"))
        cc(cflags + ["-c", os.path.join(SDK, "src", m + ".c"), "-o", objs[-1]])
    for s in srcs:
        objs.append(os.path.join(b, "app_" + os.path.basename(s)[:-2] + ".o"))
        cc(cflags + ["-c", os.path.join(d, s), "-o", objs[-1]])
    elf, bin_path = os.path.join(b, name + ".elf"), os.path.join(b, name + ".bin")
    cc(CPU + ["-T" + ld, "-Wl,--gc-sections", "-nostdlib", "-lnosys"] + objs + ["-o", elf])
    subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", elf, bin_path], check=True)
    if os.path.getsize(bin_path) > 60 * 1024:
        raise VapeError("%s is larger than the 60 KB code region" % name)
    return bin_path


# ── Identification ──────────────────────────────────────────────────────

def identify_firmware(reg, data):
    board, img = find_stock_by_hash(reg, sha256(data))
    if img:
        return "stock (%s)" % board, "stock"
    for name in TARGETS:
        for p in (os.path.join(ROOT, "examples", name, "build", name + ".bin"),
                  os.path.join(ROOT, "release", name + ".bin")):
            if not os.path.exists(p):
                continue
            with open(p, "rb") as f:
                bin_data = f.read()
            if bin_data and data[:len(bin_data)] == bin_data:
                return "Vaporware: %s" % name, "vaporware"
    return "unrecognised (assumed factory firmware)", "unknown"


def ask(prompt, choices=None):
    while True:
        a = input(prompt).strip()
        if choices is None or a in choices:
            return a
        print("  Please choose one of: %s" % ", ".join(choices))


def ask_board(reg, hint):
    boards = sorted(reg["boards"])
    print(hint)
    for i, b in enumerate(boards, 1):
        print("  %d) %s" % (i, b))
    print("  %d) Enter a new board version" % (len(boards) + 1))
    c = int(ask("> ", [str(i) for i in range(1, len(boards) + 2)]))
    if c <= len(boards):
        return boards[c - 1]
    while True:
        b = input("Board version (as shown on the stock firmware screen, e.g. GV2024 1210V9): ").strip()
        if b:
            return b


def connect(reg):
    """Read the vape, register it if new (backing up factory firmware). Returns state dict."""
    print("Reading vape...")
    uid, ucid, data = read_vape()
    desc, kind = identify_firmware(reg, data)
    dev = reg["devices"].get(uid)

    if dev is None:
        print("\nNew vape (UID %s), firmware: %s" % (uid, desc))
        if kind == "stock":
            board = find_stock_by_hash(reg, sha256(data))[0]
            print("  Matches known stock firmware for %s." % board)
        elif kind == "unknown":
            board = ask_board(reg, "Which board version is this? (hold the button ~10 s on the "
                                   "stock firmware to see it)")
            img = add_stock_image(reg, board, data, uid)
            print("  Factory firmware backed up to firmware/%s" % img["file"])
        else:
            board = ask_board(reg, "This vape is already running Vaporware firmware, so its stock "
                                   "firmware can't be read. Which board version is it?")
        reg["devices"][uid] = {"board": board, "ucid": ucid,
                               "first_seen": datetime.date.today().isoformat()}
        save_registry(reg)
    elif kind == "unknown" and not stock_for_device(reg, uid):
        img = add_stock_image(reg, dev["board"], data, uid)
        save_registry(reg)
        print("  Backed up unrecognised firmware as stock: firmware/%s" % img["file"])

    return {"uid": uid, "ucid": ucid, "data": data, "desc": desc, "kind": kind}


def show(reg, st):
    dev = reg["devices"][st["uid"]]
    img = stock_for_device(reg, st["uid"])
    if img is None:
        stock = "NONE — factory reset unavailable"
    else:
        note = ("" if img["source_uid"] == st["uid"] else
                "  (source vape unknown)" if img["source_uid"] is None else
                "  (from another %s)" % dev["board"])
        stock = "firmware/%s%s" % (img["file"], note)
    print()
    print("  Board version : %s" % dev["board"])
    print("  UID           : %s" % st["uid"])
    print("  Firmware      : %s" % st["desc"])
    print("  Stock backup  : %s" % stock)
    print()


# ── Actions ─────────────────────────────────────────────────────────────

def do_flash(reg, st, name):
    if stock_for_device(reg, st["uid"]) is None:
        a = ask("No stock backup exists for this board, so you could not factory-reset it "
                "afterwards. Continue? [y/N] ")
        if a.lower() != "y":
            return
    flash_bin(build(name))


def do_backup(reg, st):
    dev = reg["devices"][st["uid"]]
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    rel = os.path.join("boards", slug(dev["board"]), "snapshot_%s_%s.bin" % (st["uid"], stamp))
    path = os.path.join(FW_DIR, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(st["data"])
    print("  Saved current firmware to firmware/%s" % rel)


def do_factory_reset(reg, st):
    img = stock_for_device(reg, st["uid"])
    if img is None:
        raise VapeError("no stock firmware saved for board %s" % reg["devices"][st["uid"]]["board"])
    if img["source_uid"] != st["uid"]:
        print("  Note: this stock image was dumped from a different %s."
              % reg["devices"][st["uid"]]["board"])
    if ask("Restore stock firmware (firmware/%s)? [y/N] " % img["file"]).lower() != "y":
        return
    flash_bin(os.path.join(FW_DIR, img["file"]))


def do_flash_file(reg, st, path):
    """Flash a prebuilt image. connect() has already backed up factory firmware."""
    if not os.path.isfile(path):
        raise VapeError("no such file: %s" % path)
    size = os.path.getsize(path)
    if size == 0 or size > 60 * 1024:
        raise VapeError("%s is %d bytes; expected 1..61440 (the 60 KB code region)" % (path, size))
    if stock_for_device(reg, st["uid"]) is None:
        a = ask("No stock backup exists for this board, so you could not factory-reset it "
                "afterwards. Continue? [y/N] ")
        if a.lower() != "y":
            return
    flash_bin(os.path.abspath(path))


def menu(reg, st):
    names = list(GAMES)
    while True:
        show(reg, st)
        for i, n in enumerate(names, 1):
            print("  %d) %-11s %s" % (i, n, GAMES[n][2]))
        print("  b) Back up the firmware currently on the vape")
        print("  f) Factory reset (restore stock firmware)")
        print("  r) Re-read vape (after swapping vapes)")
        print("  q) Quit")
        c = ask("> ", [str(i) for i in range(1, len(names) + 1)] + ["b", "f", "r", "q"])
        try:
            if c == "q":
                return
            if c == "b":
                do_backup(reg, st)
                continue
            if c == "f":
                do_factory_reset(reg, st)
            elif c != "r":
                do_flash(reg, st, names[int(c) - 1])
            st = connect(reg)
        except VapeError as e:
            print("ERROR: %s" % e)


def main():
    args = sys.argv[1:]
    prebuilt = bool(args) and args[0] in ("info", "backup", "factory-reset", "flash-file")
    for tool in ("openocd",) if prebuilt else ("openocd", "arm-none-eabi-gcc"):
        if not shutil.which(tool):
            sys.exit("ERROR: %s not found on PATH" % tool)
    reg = load_registry()
    try:
        st = connect(reg)
        if not args:
            menu(reg, st)
        elif args[0] == "info":
            show(reg, st)
        elif args[0] == "flash" and len(args) == 2 and args[1] in GAMES:
            do_flash(reg, st, args[1])
        elif args[0] == "backup":
            do_backup(reg, st)
        elif args[0] == "factory-reset":
            do_factory_reset(reg, st)
        elif args[0] == "flash-file" and len(args) == 2:
            do_flash_file(reg, st, args[1])
        else:
            sys.exit(__doc__)
    except VapeError as e:
        sys.exit("ERROR: %s" % e)
    except (KeyboardInterrupt, EOFError):
        print()


if __name__ == "__main__":
    main()

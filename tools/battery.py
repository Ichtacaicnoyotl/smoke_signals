#!/usr/bin/env python3
"""battery.py — read the vape's battery voltage over SWD, without halting the core.

  python3 tools/battery.py [SAMPLES]   read the cell (default, 8 conversions)
  python3 tools/battery.py --dump      decode the ADC sample-time/control registers
  python3 tools/battery.py --sweep     sweep ch6 sample time 0..15, report mean/spread
  python3 tools/battery.py --vdda      measure VDDA against an internal reference

*** THIS SCRIPT CANNOT CURRENTLY MEASURE THIS BOARD'S CELL.  See below. ***

Battery sense is on **PA6 / ADC channel 6**, and that part is solid:
  - src/src/battery.c       (the SDK's driver: "PA6 = battery sense, ADC1 ch6")
  - src/include/config.h:57 (BAT_ADC_CHANNEL 6)
  - docs/FINDINGS.md:48     ("Battery ADC is PA6 (channel 6), not PB0/channel 8")

**The divider ratio 0.71 is NOT solid — it is disproven (2026-10-20).**
config.h:49, FINDINGS.md and this script's own earlier version all agreed on
0.71, but they agreed because they shared one root error (the sample-time bug
below), so the agreement was worthless.  With the sample time actually applied,
ch6 RAILS at 4095 against a measured VDDA of ~3.06 V.  A ratio of 0.71 would
put full scale at 4.31 V, above the physical ceiling of a LiPo — so a cell that
cannot reach that voltage is railing anyway, which makes 0.71 impossible.
The true ratio is >= 0.73, and the ADC saturates across most or all of the
cell's usable range.  Until that is resolved, every voltage printed below is
derived from a constant known to be wrong.  Do not quote it.

NOTE: an earlier version of this script read PB2 / ADC ch10 with a x2 divider and
drove PA12 HIGH.  That is wrong for the GV2024 board on all three counts and its
readings were meaningless.  The stale "PB0 / channel 8" comment in n32g031.h:347
is also wrong.  This version mirrors battery.c exactly.

    Vbat = raw * VDDA / 4096 / 0.71      <- VOID: the 0.71 is disproven

VDDA no longer has to be assumed — see --vdda.  The old note here claimed the
VREFINT cross-check needed "the ch10-19 sample-time register, whose offset is
not established in this repo".  That premise was wrong on both counts, per the
official NSING N32G031 User Manual (EN_UM_N32G031.pdf):

  - There is no ch10-19 register.  SAMPT1 (0x0C) is ENTIRELY RESERVED on this
    part; SAMPT2 (0x10) covers channels 8-15; SAMPT3 (0x14) covers channels 0-7.
  - Sample time is FOUR bits per channel, not three (0b1011 = 240 cycles,
    0b1111 = 600 cycles max).  The "239.5 cycles" figure is STM32 semantics.

Consequence, and it is a live bug this script used to share with battery.c:
writing (7 << 18) to 0x10 does NOT set channel 6's sample time.  Channel 6 lives
in SAMPT3 bits [27:24], so it ran at the reset default of 6 cycles, while those
bits corrupted the sample time of internal channels 12/13.  Expect the old
readings to be both low and jittery (a ~107-count spread on 8 conversions).

For absolute VDDA the datasheet offers VREFP (ch14, 2.400 V typ, +/-1.5%) and
VREFINT (ch13, 1.21 V typ, +/-4.1%, with NO factory trim constant on this part).
VREFP would be the better reference, but **measured 2026-10-20: ch14 rails at
full scale, so it is not delivering 2.400 V here** — either the channel differs
from UM 15.3.4 or CTRL3.VREFEN alone does not route it.  So VREFINT is what
actually works, and the result inherits its +/-4.1%:

    VDDA = 1.21 * 4096 / raw_ch13        measured 3.06 V (config.h assumes 3.0)

ch15 (the VDDA pin) railing is the EXPECTED result, not a fault: REFSEL=0 makes
VDDA its own reference, so a full-scale ch15 confirms the channel map and the
reference selection are both right.

Internal channels need no GPIO at all, which makes them strictly safer to read
than the battery divider — nothing has to release PA6, so the panel cannot
brown out (see below).

PA6 is normally an output driven LOW (display VCC enable), so its GPIO mode is
saved, switched to analog for the conversions, and restored — same as
bat_read_raw() does.  RCC is restored and the ADC powered down afterwards.

Caveat: this drives the ADC while the vape's own firmware is running.  If that
firmware also uses the ADC or PA6 there is a race; readings may be disturbed.

Thresholds: flashing gate warn < 3.6 V, stop < 3.5 V (agreed 2026-09-27) — more
conservative than the firmware's own BAT_WARN (3.00 V) / BAT_CRIT (2.50 V),
because a battery dying mid-flash can leave the chip half-written.

Uses the shared ST-Link through tools/vape.py. Only run it when the user has
said the probe is free.
"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vape  # noqa: E402

RCC_AHBENR, RCC_APB2ENR, RCC_CFGR2 = 0x40021014, 0x40021018, 0x4002102C
GPIOA_MODER = 0x40010800

ADC = 0x40020800                 # [battery.c] confirmed via OpenOCD 2026-04-09
# Offsets below are the full map from [UM 15.11], which confirms every offset
# this repo already used.  SAMPT1 is listed for the --dump only: it is reserved.
ADC_STS, ADC_CTRL2, ADC_SAMPT1, ADC_SAMPT2, ADC_SAMPT3 = (
    ADC + o for o in (0x00, 0x08, 0x0C, 0x10, 0x14))
ADC_RSEQ1, ADC_RSEQ3, ADC_DAT, ADC_CTRL3 = (
    ADC + o for o in (0x30, 0x38, 0x50, 0x54))

CH_BAT = 6                       # [config.h] BAT_ADC_CHANNEL
BAT_PIN = 6                      # [config.h] BAT_GPIO_PIN (PA6)
VDDA = 3.0                       # [config.h:9] assumed; --vdda measures it
DIV_RATIO = 0.71                 # [config.h:49] DISPROVEN 2026-10-20; true
                                 # ratio is >= 0.73. Kept only so old readings
                                 # stay reproducible -- see the docstring.
ADC_PRESCALER = 0x00003804       # [battery.c] keeps ADC clock in spec

# Internal channels [UM 15.3.4, vendor SDK n32g031_adc.h, and the datasheet all
# agree on 12/13; the note under UM 15.11.6 says 13/14 and is believed to be a
# typo].  Confirmed on silicon 2026-10-20 by ch15 reading full scale, which is
# only correct if ch15 really is the VDDA pin and REFSEL=0 makes VDDA the
# reference.  ch13 then yields a VDDA of 3.06 V, consistent with the documented
# 3.0 V LDO.  ch14 rails, so VREFP is NOT available on this part -- do not
# treat raw13/raw14 as a sanity ratio; it fails for that reason alone.
CH_TEMP, CH_VREFINT, CH_VREFP, CH_VDDA = 12, 13, 14, 15
VREFP_V = 2.400                  # [DS table 4-35] min 2.364 typ 2.400 max 2.436
VREFINT_V = 1.21                 # [DS table 4-7]  min 1.16  typ 1.21  max 1.26

CTRL2_TEMPEN = 1 << 23           # [UM 15.8] enables temp sensor AND VREFINT ch
CTRL3_REFSEL = 1 << 0            # [UM 15.3.4] 0 = ref is VDDA, 1 = internal 2.4 V
CTRL3_VREFEN = 1 << 1            # [UM 15.3.4] enable the internal reference
CTRL3_VREFRDY = 1 << 2           # [UM 15.3.4] poll until the reference is ready

SAMPT_MAX = 0xF                  # 600 cycles; 0b1011 = 240.  4 bits per channel.

BAT_FULL, BAT_WARN, BAT_CRIT = 3582, 2906, 2422   # [config.h] raw 12-bit
WARN_V, STOP_V = 3.6, 3.5                          # flashing gate


def rd(s, addr):
    return int(vape.parse_words(s.cmd("mdw 0x%08X" % addr), addr, 1)[0], 16)


def wr(s, addr, val):
    s.cmd("mww 0x%08X 0x%08X" % (addr, val & 0xFFFFFFFF))


def sampt_loc(ch):
    """(register, bit shift) holding channel `ch`'s 4-bit sample time.

    [UM 15.11.6/15.11.7, and ADC_ConfigRegularChannel() in the vendor SDK's
    n32g031_adc.c]: SAMPT2 covers channels 8-15, SAMPT3 covers channels 0-7.
    SAMPT1 is reserved on this part and holds nothing.
    """
    if ch > 7:
        return ADC_SAMPT2, 4 * (ch - 8)
    return ADC_SAMPT3, 4 * ch


def set_sample_time(s, ch, code):
    """Clear-then-set channel `ch`'s sample time, leaving its neighbours alone.

    Read-modify-write, not |=: OR-ing can only ever lengthen a sample time, so
    a stale nibble would silently win and the sweep in --sweep would be a lie.
    """
    reg, sh = sampt_loc(ch)
    wr(s, reg, (rd(s, reg) & ~(0xF << sh)) | ((code & 0xF) << sh))


def wait_eoc(s):
    # Each iteration is a full OpenOCD mdw round trip (~1-3 ms), so even one
    # pass covers the longest conversion this part can be asked for (600
    # sample cycles plus 12.5 conversion cycles).  The count is margin against
    # a stalled probe, not against a slow ADC.
    for _ in range(200):
        if rd(s, ADC_STS) & 2:
            return
    raise vape.VapeError("ADC: end-of-conversion never arrived")


def mean(xs):
    return sum(xs) / len(xs)


def raw_to_volts(raw):
    """Kept for comparison against historical readings only.

    Both constants it uses are suspect: VDDA is an assumption (--vdda measures
    3.06, not 3.00) and DIV_RATIO is disproven outright.  Callers must label
    the result as unreliable rather than print it as a measurement.
    """
    return raw * VDDA / 4096.0 / DIV_RATIO


def read_channel(s, ch, n=8, sampt=SAMPT_MAX, analog_pin=None, internal_ref=False):
    """n conversions of `ch`, dropping the first (it reads low).

    analog_pin    GPIOA pin number to hold in analog mode for the duration —
                  PA6 for the battery divider.  None for internal channels,
                  which need NO GPIO at all: nothing releases PA6, so the
                  panel's VCC enable is never interrupted and the GC9107
                  cannot brown out.  That makes internal reads strictly safer
                  than battery reads.
    internal_ref  set CTRL2.TEMPEN and CTRL3.VREFEN, then poll CTRL3.VREFRDY.
                  Required for ch13 (VREFINT); harmless for ch14 (VREFP).

    Everything touched is restored: GPIOA MODER, three RCC registers, both
    sample-time registers, both control registers.  The ADC is powered down on
    the way out.  The device is left exactly as it was found.
    """
    sampt_reg, _ = sampt_loc(ch)
    saved = {r: rd(s, r) for r in (RCC_AHBENR, RCC_APB2ENR, RCC_CFGR2, GPIOA_MODER)}
    saved_sampt = saved_ctrl2 = saved_ctrl3 = None
    try:
        wr(s, RCC_AHBENR, saved[RCC_AHBENR] | (1 << 12))    # ADCEN (AHB, not APB2)
        wr(s, RCC_CFGR2, ADC_PRESCALER)
        wr(s, RCC_APB2ENR, saved[RCC_APB2ENR] | (1 << 2))   # IOPAEN
        # Save the ADC's own registers only after its clock is on, or the reads
        # come back as zeroes and the restore would write garbage.
        saved_sampt = rd(s, sampt_reg)
        saved_ctrl2, saved_ctrl3 = rd(s, ADC_CTRL2), rd(s, ADC_CTRL3)

        set_sample_time(s, ch, sampt)
        wr(s, ADC_RSEQ1, 0)                                 # one conversion
        wr(s, ADC_RSEQ3, ch)
        wr(s, ADC_CTRL2, 1)                                 # ADON
        if internal_ref:
            wr(s, ADC_CTRL2, rd(s, ADC_CTRL2) | CTRL2_TEMPEN)
            wr(s, ADC_CTRL3, rd(s, ADC_CTRL3) | CTRL3_VREFEN)
            for _ in range(200):
                if rd(s, ADC_CTRL3) & CTRL3_VREFRDY:
                    break
            else:
                raise vape.VapeError("ADC: CTRL3.VREFRDY never asserted")
        wr(s, ADC_CTRL2, rd(s, ADC_CTRL2) | (7 << 17) | (1 << 20))  # SW trigger
        if analog_pin is not None:
            # -> analog (MODER=11); disconnects the digital driver and Schmitt
            # trigger, which floating digital inputs would otherwise inject into.
            wr(s, GPIOA_MODER, saved[GPIOA_MODER] | (3 << (analog_pin * 2)))
        raw = []
        for i in range(n + 1):
            wr(s, ADC_STS, 0)
            wr(s, ADC_CTRL2, rd(s, ADC_CTRL2) | (1 << 22))  # SWSTRRCH
            wait_eoc(s)
            if i:
                raw.append(rd(s, ADC_DAT) & 0xFFF)
    finally:
        # Restore PA6 first: it is the display VCC enable and must return to
        # output-LOW before anything else is allowed to take time.
        wr(s, GPIOA_MODER, saved[GPIOA_MODER])
        # Each of these is None if we failed before its clock was up and we
        # could read it; writing a guessed value back would be worse than
        # leaving the register alone.
        if saved_ctrl3 is not None:
            wr(s, ADC_CTRL3, saved_ctrl3)
        if saved_sampt is not None:
            wr(s, sampt_reg, saved_sampt)
        wr(s, ADC_CTRL2, saved_ctrl2 if saved_ctrl2 is not None else 0)
        wr(s, RCC_CFGR2, saved[RCC_CFGR2])
        wr(s, RCC_APB2ENR, saved[RCC_APB2ENR])
        wr(s, RCC_AHBENR, saved[RCC_AHBENR])
    return raw


def read_battery(s, n=8, sampt=SAMPT_MAX):
    """n conversions of PA6/ch6, at a sample time that is actually applied.

    The old version wrote (7 << 18) to SAMPT2 and believed it had asked for
    239.5 cycles on ch6.  It had not — see the module docstring.
    """
    return read_channel(s, CH_BAT, n, sampt=sampt, analog_pin=BAT_PIN)


# Only the encodings this repo has a source for are listed.  The rest are left
# blank rather than interpolated: --sweep reports measured behaviour anyway, so
# a guessed cycle count would add nothing but a chance to be wrong.
SAMPT_CYCLES = {0x0: 6, 0x7: 72, 0xB: 240, 0xF: 600}


def sampt_label(code):
    # "%b" is not a thing in printf-style formatting; format() is.
    cyc = SAMPT_CYCLES.get(code)
    return "0b{:04b} ({} cycles)".format(code, cyc if cyc else "?")


def read_adc_regs(s):
    """Snapshot the sample-time and control registers.  Leaves nothing changed.

    The ADC's clock has to be on for its registers to read as anything but
    zero, so ADCEN is raised and put back.
    """
    saved_ahb = rd(s, RCC_AHBENR)
    try:
        wr(s, RCC_AHBENR, saved_ahb | (1 << 12))
        return {name: rd(s, addr) for name, addr in (
            ("STS", ADC_STS), ("CTRL2", ADC_CTRL2), ("SAMPT1", ADC_SAMPT1),
            ("SAMPT2", ADC_SAMPT2), ("SAMPT3", ADC_SAMPT3), ("CTRL3", ADC_CTRL3))}
    finally:
        wr(s, RCC_AHBENR, saved_ahb)


def cmd_dump(s):
    r = read_adc_regs(s)
    for name in ("STS", "CTRL2", "SAMPT1", "SAMPT2", "SAMPT3", "CTRL3"):
        print("%-6s = 0x%08X" % (name, r[name]))
    print()
    print("SAMPT1 is reserved on this part [UM 15.11.5]; a non-zero value there")
    print("means something wrote to it by mistake.")
    print()
    print("per-channel sample time (4 bits each):")
    for ch in range(16):
        reg, sh = sampt_loc(ch)
        code = (r["SAMPT2" if reg == ADC_SAMPT2 else "SAMPT3"] >> sh) & 0xF
        tag = {CH_BAT: " <- battery divider (PA6)", CH_TEMP: " <- temp sensor",
               CH_VREFINT: " <- VREFINT 1.21 V", CH_VREFP: " <- VREFP 2.400 V",
               CH_VDDA: " <- VDDA pin"}.get(ch, "")
        print("  ch%-2d %-6s bits[%2d:%2d]  %s%s"
              % (ch, "SAMPT2" if reg == ADC_SAMPT2 else "SAMPT3",
                 sh + 3, sh, sampt_label(code), tag))
    print()
    print("REFSEL = %d (%s)" % (r["CTRL3"] & CTRL3_REFSEL,
                                "reference is VDDA" if not (r["CTRL3"] & CTRL3_REFSEL)
                                else "reference is the internal 2.4 V -- the battery "
                                     "divider would CLIP against it"))
    bad = (r["SAMPT2"] >> 16) & 0xFF
    print()
    if (r["SAMPT3"] >> (4 * CH_BAT)) & 0xF:
        print("ch6 sample time is NON-ZERO: something has already set it.")
    else:
        print("CONFIRMED: ch6 sample time is 0 (reset default), i.e. never set.")
    if bad:
        print("CONFIRMED: SAMPT2 bits[23:16] = 0x%02X -- ch12/ch13 sample times are\n"
              "dirty, which is the footprint of the (7 << 18) write in battery.c:50." % bad)
    else:
        print("SAMPT2 bits[23:16] are clean; the firmware has not run its buggy\n"
              "write since the last reset (it only writes during bat_init()).")
    return 0


def cmd_sweep(s, n):
    print("sweeping ch6 sample time; mean should rise and spread should collapse")
    print("if the old 107-count spread was incomplete settling.\n")
    print("  code                     mean      spread   volts @ VDDA=3.0")
    rows = []
    for code in range(16):
        raw = read_battery(s, n, sampt=code)
        m, spread = mean(raw), max(raw) - min(raw)
        rows.append((code, m, spread))
        print("  %-22s %8.1f %8d   %5.2f V"
              % (sampt_label(code), m, spread, raw_to_volts(m)))
    lo, hi = rows[0], rows[-1]
    print()
    print("0b0000 -> 0b1111 moved the mean by %+.1f counts (%+.3f V) and the"
          % (hi[1] - lo[1], raw_to_volts(hi[1]) - raw_to_volts(lo[1])))
    print("spread from %d to %d counts." % (lo[2], hi[2]))
    if hi[2] < lo[2] / 2:
        print("Spread collapsed: insufficient settling WAS the dominant error.")
    else:
        print("Spread did NOT collapse. Settling is not the dominant error --")
        print("suspect divider leakage or the race with the running firmware.")
    return 0


def cmd_vdda(s, n):
    raw14 = read_channel(s, CH_VREFP, n, internal_ref=True)
    raw13 = read_channel(s, CH_VREFINT, n, internal_ref=True)
    raw15 = read_channel(s, CH_VDDA, n, internal_ref=True)
    m14, m13, m15 = mean(raw14), mean(raw13), mean(raw15)
    print("ch14 VREFP   raw %7.1f  (spread %d)" % (m14, max(raw14) - min(raw14)))
    print("ch13 VREFINT raw %7.1f  (spread %d)" % (m13, max(raw13) - min(raw13)))
    print("ch15 VDDA    raw %7.1f  (spread %d)" % (m15, max(raw15) - min(raw15)))
    print()

    # Each candidate reference implies a VDDA.  Print both and let the one that
    # is self-consistent win: a reference reading at/above full scale is telling
    # you it is NOT the voltage you think it is, since REFSEL=0 means the scale
    # top IS VDDA and no internal reference below VDDA can rail.
    RAIL = 4090
    print("ch15 reads %.0f%% of full scale. With REFSEL=0 the reference IS VDDA,"
          % (100 * m15 / 4096))
    print("     so ~100%% means ch15 is undivided -- which is what we see, and it")
    print("     confirms both the channel map and that the reference is VDDA.")
    print()
    cands = []
    for label, ch, raw, nom, tol in (
            ("ch13 VREFINT", CH_VREFINT, m13, VREFINT_V, 4.1),
            ("ch14 VREFP", CH_VREFP, m14, VREFP_V, 1.5)):
        if raw >= RAIL:
            print("%s: railed at %.1f, so it is NOT %.3f V (that would read %.0f"
                  % (label, raw, nom, nom * 4096.0 / 3.0))
            print("     at a 3.0 V VDDA). Either the channel is not what the UM says,"
                  "\n     or the reference is not enabled and the input is floating.")
            continue
        if raw < 1:
            print("%s: read ~0 -- not enabled, or not on this channel." % label)
            continue
        v = nom * 4096.0 / raw
        cands.append((label, v, tol))
        print("%s: raw %.1f -> VDDA = %.3f V  (+/-%.1f%%)" % (label, raw, v, tol))
    print()
    if not cands:
        print("No usable internal reference. VDDA stays an assumption.")
        return 3
    label, vdda, tol = cands[0]
    print("Taking VDDA = %.3f V from %s (+/-%.1f%%)." % (vdda, label, tol))
    print("config.h assumes %.1f V -- a %+.1f%% difference."
          % (VDDA, 100 * (vdda / VDDA - 1)))

    raw6 = read_channel(s, CH_BAT, n, analog_pin=BAT_PIN)
    m6 = mean(raw6)
    print()
    print("ch6  battery raw %7.1f  (spread %d)" % (m6, max(raw6) - min(raw6)))
    if m6 < RAIL:
        vpin = m6 * vdda / 4096.0
        print("  Vpin = %.3f V" % vpin)
        print("  Vbat = %.3f V at the assumed ratio %.2f" % (vpin / DIV_RATIO, DIV_RATIO))
        print()
        print("Off the rail, so the ratio is solvable the moment you have one")
        print("trustworthy Vbat: k = Vpin/Vbat = %.3f / Vbat." % vpin)
        return 0

    # Railed. We only get a bound, but the bound is enough to kill the 0.71.
    print("  RAILED: Vpin >= VDDA = %.3f V, so the true voltage is off-scale." % vdda)
    print()
    print("The divider ratio k = Vpin/Vbat is therefore bounded below:")
    for vbat in (3.40, 3.46, 3.70, 4.00, 4.20):
        print("    if Vbat = %.2f V  ->  k >= %.3f" % (vbat, vdda / vbat))
    print()
    print("config.h assumes k = %.2f, which would put full scale at Vbat = %.2f V"
          % (DIV_RATIO, vdda / DIV_RATIO))
    print("-- above the 4.20 V ceiling of a LiPo. A cell that cannot physically")
    print("reach that voltage is railing anyway, so k = %.2f is WRONG, and every"
          % DIV_RATIO)
    print("voltage this script has ever printed inherited the error.")
    print()
    print("Note the 0.71 was 'confirmed by live ADC scan 2026-05-29' (config.h:48)")
    print("-- but that scan ran with the same unset sample time, so it measured a")
    print("starved sample capacitor, not the divider. The confirmation is void.")
    print()
    print("A railed reading cannot be calibrated. Either discharge the cell until")
    print("raw6 drops below %d, or stop using ch6 as the battery source." % RAIL)
    return 0


def main(argv):
    mode = None
    if argv and argv[0].startswith("--"):
        mode, argv = argv[0], argv[1:]
    n = int(argv[0]) if argv else 8

    s = vape.OcdSession()
    try:
        uid = "".join(vape.parse_words(s.cmd("mdw 0x%08X %d" % (vape.UID_ADDR, vape.UID_WORDS)),
                                       vape.UID_ADDR, vape.UID_WORDS))
        print("UID %s" % uid)
        if mode == "--dump":
            return cmd_dump(s)
        if mode == "--sweep":
            return cmd_sweep(s, n)
        if mode == "--vdda":
            return cmd_vdda(s, n)
        if mode is not None:
            print("unknown mode %s (see the docstring)" % mode)
            return 2
        raw = read_battery(s, n)
    finally:
        s.close()

    m = mean(raw)
    v = raw_to_volts(m)
    print("ch6 (PA6) raw : %s" % raw)
    print("mean raw      : %.1f  (spread %d)" % (m, max(raw) - min(raw)))
    print("thresholds    : FULL=%d WARN=%d CRIT=%d (raw, from config.h)"
          % (BAT_FULL, BAT_WARN, BAT_CRIT))
    print("BATTERY %.2f V  (raw %.0f, VDDA %.1f V assumed, divider %.2f)"
          % (v, m, VDDA, DIV_RATIO))
    print("  ^ UNRELIABLE: divider %.2f is disproven (see the docstring). The raw"
          % DIV_RATIO)
    print("    count above is real; the volts are not.")

    if m >= 4080:
        print()
        print("RAILED at full scale. On this board that is the EXPECTED result and")
        print("not a transient fault: the divider puts Vpin above VDDA (~3.06 V)")
        print("across the cell's usable range. Run --vdda for the bound on the true")
        print("ratio. Until the ratio is resolved there is no pre-flash voltage")
        print("gate on this board -- check the cell another way before flashing.")
        return 3
    if m <= 16:
        print("IMPLAUSIBLE: raw is pinned at zero — the ADC is not reading the "
              "divider (wrong channel, PA6 held low by firmware, or ADC contention).")
        return 3
    if m < BAT_CRIT:
        print("STOP: below the firmware's own CRIT threshold (%.2f V)" % raw_to_volts(BAT_CRIT))
        return 2
    if v < STOP_V:
        print("STOP: below %.1f V, charge before flashing" % STOP_V)
        return 2
    if v < WARN_V:
        print("WARN: below %.1f V" % WARN_V)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

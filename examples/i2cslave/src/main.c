/* i2cslave/src/main.c — software I2C slave at 0x3C (Meshtastic bring-up, step 2)
 *
 * The vape answers at the SSD1306 address so a stock Meshtastic XIAO nRF52840
 * detects it as a 128x64 OLED (docs/MESHTASTIC_DISPLAY.md): ACK the address,
 * answer the probe read with 0x03 (an SSD1306 status nibble in Meshtastic's
 * probeOLED()), then decode the SSD1306 command/data stream into a 128x64
 * 1-bpp framebuffer and draw it 2x tall (128x128, rows 16..143) on the panel.
 *
 * Drawing happens when the data window set by 0x21/0x22 has been filled,
 * inside the transaction while the slave holds SCL low, so the master waits
 * and no bytes are lost. 0xAE/0xAF (display off/on) switch the backlight.
 *
 * Bus: PC14 = SCL, PC15 = SDA (test pads wired to the XIAO NFC pads).
 * Both pins are OPEN-DRAIN outputs with the internal pull-ups on: the vape
 * only ever pulls a line LOW or lets go, never drives it HIGH.
 *
 * Timing: polled at 48 MHz. Wherever the slave must act (ACK, each bit it
 * sends), it first pulls SCL low itself (clock stretching), sets SDA, then
 * releases SCL, so correctness does not depend on the bus speed.
 *
 * Before the first frame, the screen colour shows progress (drawn only after
 * the bus has been quiet ~200 ms): blue = waiting, yellow = 0x3C ACKed,
 * green = probe answered, magenta = the XIAO is writing to us.
 *
 * SRAM mailbox at 0x20001800 (read with OpenOCD `mdw 0x20001800 34`), plus the
 * first 256 bytes written to us at 0x20001900.
 */
#include <stdint.h>
#include "n32g031.h"
#include "vape.h"
#include "system.h"
#include "display.h"
#include "battery.h"

/* ── Low-voltage cutoff ─────────────────────────────────────────────
 * i2cslave never sleeps and holds the backlight on, so a vape left connected
 * runs its cell flat. A lithium cell taken below ~2.5 V is damaged and is
 * hazardous to RECHARGE (internal copper shunts -> internal short), so the
 * cutoff must land well above that. config.h calls BAT_CRIT 2422 (2.50 V)
 * "force sleep immediately", but that is already the damage threshold.
 *
 * Cut off at ~3.20 V, resume at ~3.45 V. The gap is deliberate: voltage
 * rebounds once the backlight load is removed, so without hysteresis it would
 * oscillate. Each check takes the MAX of several conversions because the
 * divider settles slowly and early samples read LOW [MEASURED] — max avoids
 * cutting off on a settling artifact or a transient LoRa-TX sag. Three
 * consecutive low checks are required before acting.
 *
 * CRITICAL [MEASURED 2026-09-30]: PA6 is BOTH the battery sense input and the
 * display VCC enable, and config.h warns "PA6 must NOT be driven LOW or it
 * corrupts readings". Sampling while the panel is being driven returns a
 * crushed value — an idle display read 3582 (3.70 V) while an active one read
 * 1505 (1.55 V) on the same cell, which false-triggered the cutoff and blanked
 * a perfectly healthy device. So: only sample after the display has been quiet
 * for BAT_QUIET_MS, and discard anything below BAT_FLOOR_RAW, because the LDO
 * needs >3.1 V in to make 3.0 V out — a reading that implies the MCU is dead
 * while the MCU is demonstrably running is by definition a bad sample. */
#define BAT_CUTOFF_RAW  3100u           /* ~3.20 V: blank and stop drawing */
#define BAT_RESUME_RAW  3350u           /* ~3.45 V: safe to resume         */
#define BAT_FLOOR_RAW   2300u           /* ~2.37 V: below this, distrust the sample */
#define BAT_CHECK_MS   60000u           /* 60 s: voltage moves slowly; each sample
                                         * costs a display re-init, so sample rarely */
#define BAT_QUIET_MS     200u           /* display must be idle this long first */
#define BAT_SAMPLES        4u
#define BAT_LOW_STRIKES    6u           /* ~30 s of sustained low before acting */

#define SCL  (1UL << 14)
#define SDA  (1UL << 15)
#define ADDR 0x3C
#define PROBE_REPLY 0x03

/* ── CardKB keyboard emulation ──────────────────────────────────────
 * Meshtastic probes I2C 0x5F at boot for a CardKB keyboard and then polls it
 * for one byte every ~20 ms; 0x00 means "no key". Answering there turns the
 * vape's single button into Meshtastic menu input with no extra wire and no
 * custom Meshtastic build. Keycodes are the CardKB set:
 *   13 = Enter (select), 27 = Esc, 9 = Tab, 180..183 = LEFT/UP/DOWN/RIGHT.
 * The vape has one button (PA7, active-LOW, internal pull-up), so three actions
 * are distinguished by gesture:
 *   tap          -> RIGHT, next UI frame
 *   hold >=600ms -> Enter, select
 *   double tap   -> Esc, back out
 *
 * A tap must be DEFERRED by BTN_DOUBLE_MS before it fires, because until that
 * window expires we cannot know whether a second tap is coming. A hold fires
 * immediately -- it is unambiguous. The cost is ~350 ms of latency on the most
 * common action; the benefit is that Esc is a natural gesture instead of a long
 * hold. Deferring also means only one keycode is ever written per gesture, so
 * the single pending_key slot cannot be overwritten mid-gesture.
 *
 * Mapping determined empirically [MEASURED 2026-09-29] by injecting keycodes
 * into pending_key over SWD while watching the panel:
 *   183 RIGHT -> advances to the next UI frame        <- what we want
 *   182 DOWN  -> drops into the canned "send message" picker, with no way back
 *   27  ESC   -> backs out of that picker
 * DOWN was the original short-press mapping and made the button a trapdoor:
 * one press entered the message menu and nothing escaped it. Enter (13) is
 * deliberately not bound for the same reason -- it selects deeper into menus.
 */
#define KBD_ADDR  0x5F
#define KEY_NONE  0u
#define KEY_ENTER 13u                   /* select */
#define KEY_ESC   27u                   /* back out of any menu */
#define KEY_RIGHT 183u                  /* 0xB7: next UI frame */
#define BTN_PIN   7u                    /* PA7 [config.h BTN_GPIO_PIN] */
#define BTN_DEBOUNCE_MS   30u
#define BTN_SELECT_MS    600u           /* held >= this -> Enter, fires at once */
#define BTN_DOUBLE_MS    350u           /* 2nd tap starting within this -> Esc  */

typedef struct {
    volatile uint32_t magic;        /* "I2CS" */
    volatile uint32_t loops;        /* idle-loop passes / 65536, alive counter */
    volatile uint32_t starts;       /* START + repeated START conditions */
    volatile uint32_t other_addr;   /* address bytes not for us (NACKed) */
    volatile uint32_t hits_w;       /* 0x3C write address ACKed */
    volatile uint32_t hits_r;       /* 0x3C read address ACKed */
    volatile uint32_t reads;        /* bytes sent in read transactions */
    volatile uint32_t wbytes;       /* data bytes received after our address */
    volatile uint32_t stops;
    volatile uint32_t timeouts;     /* waits that gave up (bus stuck/glitch) */
    volatile uint32_t log_len;      /* bytes stored at LOG (max 256) */
    volatile uint32_t last_addr;    /* last address byte seen (raw, incl. R/W) */
    volatile uint32_t tmo_site[5];  /* timeouts by place: rx wait-high, rx wait-low,
                                     * ack, tx, start wait-low */
    volatile uint32_t fail_bits[9]; /* bits already received when an rx_byte failed */
    volatile uint32_t rx_start;     /* rx_byte ended by a START (SDA fell, SCL high) */
    volatile uint32_t rx_stop;      /* rx_byte ended by a STOP (SDA rose, SCL high) */
    volatile uint32_t glitches;     /* brief SDA lows while SCL high, ignored */
    volatile uint32_t frames;       /* renders done */
    volatile uint32_t last_draw_ms; /* duration of the last render (SCL held) */
    volatile uint32_t max_draw_ms;
    volatile uint32_t win;          /* last window: col0 | col1<<8 | page0<<16 | page1<<24 */
    volatile uint32_t disp_on;      /* 1 after 0xAF, 0 after 0xAE */
    /* --- CardKB keyboard at 0x5F (appended: keeps the offsets above stable) --- */
    volatile uint32_t kbd_polls;    /* read transactions addressed to 0x5F */
    volatile uint32_t kbd_sent;     /* non-zero keycodes actually handed over */
    volatile uint32_t kbd_writes;   /* write transactions to 0x5F (accepted, ignored) */
    volatile uint32_t keys;         /* button presses that produced a keycode */
    volatile uint32_t last_key;     /* the most recent keycode queued */
    volatile uint32_t btn_now;      /* live button state: 1 = held */
    /* --- low-voltage cutoff (appended: offsets above stay stable) --- */
    volatile uint32_t bat_raw;      /* last battery reading, 12-bit ADC ch6 */
    volatile uint32_t bat_cut;      /* 1 = cut off: backlight off, not drawing */
    /* What to do to the panel after a sample. Writable over SWD so the three
     * behaviours can be compared on a RUNNING device without reflashing:
     *   0 = nothing (isolates whether sampling alone corrupts the panel)
     *   1 = repaint only
     *   2 = display_init() + repaint  (what we have been shipping) */
    volatile uint32_t bat_mode;
    volatile uint32_t mesh_gone;    /* 1 = master stopped polling 0x5F */
} Mb;
#define MB  ((Mb *)0x20001800UL)
#define LOG ((volatile uint8_t *)0x20001900UL)
#define LOG_MAX 256u

#define TMO 200000u                 /* ~25-50 ms of polling per wait */

enum { EV_BYTE, EV_START, EV_STOP, EV_TMO };

/* The bus handlers run from SRAM: no flash wait states at 48 MHz. */
#define RAMFUNC __attribute__((section(".data.ramfunc"), noinline, long_call))

static inline void scl_low(void) { GPIOC->BRR  = SCL; }
static inline void scl_rel(void) { GPIOC->BSRR = SCL; }
static inline void sda_low(void) { GPIOC->BRR  = SDA; }
static inline void sda_rel(void) { GPIOC->BSRR = SDA; }

/* Timing strategy: the slave holds SCL low at EVERY bit boundary. It grabs
 * SCL as soon as the master pulls it low, waits SETTLE so a slow (weak
 * pull-up) SDA rise has finished, and only then releases SCL. That removes
 * the races between slow edges and fast clocks, and gives bookkeeping all the
 * time it needs, at the cost of a slower effective bus clock. */
#define SETTLE 6u                   /* ~1 µs busy-wait while holding SCL */

/* How long SCL must stay high after SDA rises before that rise counts as a
 * STOP (80 passes, ~20-25 µs). Longer than any data-bit SCL high time. */
#define STOP_WIN 80u

/* Consecutive reads that SDA must stay low with SCL high before a falling
 * SDA counts as a START. A real START holds >= 0.6 µs; keep this well under
 * that (~0.1 µs per read) so repeated STARTs at 400 kHz are still seen. */
#define START_CONFIRM 3u

RAMFUNC static void settle(void) {
    for (volatile uint32_t d = SETTLE; d; d--) { }
}

RAMFUNC static int wait_level(uint32_t mask, uint32_t want) {
    uint32_t t = TMO;
    while ((GPIOC->IDR & mask) != want)
        if (!--t) return 0;
    return 1;
}

/* SDA fell while SCL was high: 1 if it stays low with SCL high for
 * START_CONFIRM reads (a real START), 0 if SCL fell or SDA bounced back. */
RAMFUNC static int confirm_start(void) {
    uint32_t w;
    w = GPIOC->IDR; if (!(w & SCL) || (w & SDA)) return 0;
    w = GPIOC->IDR; if (!(w & SCL) || (w & SDA)) return 0;
    w = GPIOC->IDR; if (!(w & SCL) || (w & SDA)) return 0;
    return 1;
}

/* Entered with SCL held low by us. Reads 8 bits; each bit is the SDA level
 * just before SCL falls. While SCL is high, a confirmed SDA fall is a START
 * and an SDA rise followed by SCL staying high for STOP_WIN is a STOP.
 * On EV_BYTE, returns with SCL held low by us; otherwise SCL is released. */
RAMFUNC static int rx_byte(uint8_t *out) {
    uint32_t b = 0;
    for (uint32_t i = 0; i < 8; i++) {
        settle();
        scl_rel();
        uint32_t v, t = TMO;
        while (!((v = GPIOC->IDR) & SCL))
            if (!--t) { MB->tmo_site[0]++; MB->fail_bits[i]++; return EV_TMO; }
        uint32_t sda = v & SDA, pend = 0;
        t = TMO;
        while ((v = GPIOC->IDR) & SCL) {
            if ((v & SDA) != sda) {
                if (!(v & SDA)) {
                    if (confirm_start()) { MB->rx_start++; return EV_START; }
                    if (!(GPIOC->IDR & SCL)) break;     /* SCL fell: bit = sda */
                    MB->glitches++;                     /* SDA blip: ignore */
                    continue;
                }
                sda = v & SDA;
                pend = STOP_WIN;
            } else if (pend && !--pend) {
                MB->rx_stop++; return EV_STOP;
            }
            if (!--t) { MB->tmo_site[1]++; MB->fail_bits[i + 1]++; return EV_TMO; }
        }
        scl_low();                  /* grab SCL at once: stretch this bit boundary */
        b = (b << 1) | (sda ? 1u : 0u);
    }
    *out = (uint8_t)b;
    return EV_BYTE;
}

/* Entered and left with SCL held low by us: ACK on the 9th clock. */
RAMFUNC static int send_ack(void) {
    sda_low();
    scl_rel();
    if (!wait_level(SCL, SCL) || !wait_level(SCL, 0)) { sda_rel(); MB->tmo_site[2]++; return 0; }
    scl_low();
    sda_rel();
    return 1;
}

/* Entered and left with SCL held low by us. Sends one byte MSB first, then
 * reads the master's ACK (1) or NACK (0) on the 9th clock, taking SDA just
 * before SCL falls. Returns -1 on timeout (SCL released). */
RAMFUNC static int tx_byte(uint8_t b) {
    for (uint32_t i = 0; i < 8; i++) {
        if (b & 0x80) sda_rel(); else sda_low();
        b <<= 1;
        settle();
        scl_rel();
        if (!wait_level(SCL, SCL) || !wait_level(SCL, 0)) { sda_rel(); MB->tmo_site[3]++; return -1; }
        scl_low();
    }
    sda_rel();
    settle();
    scl_rel();
    if (!wait_level(SCL, SCL)) { MB->tmo_site[3]++; return -1; }
    uint32_t v, sda = GPIOC->IDR & SDA, t = TMO;
    while ((v = GPIOC->IDR) & SCL) {
        sda = v & SDA;
        if (!--t) { MB->tmo_site[3]++; return -1; }
    }
    scl_low();
    return !sda;
}

static uint16_t state_colour(void);     /* defined below; needed by battery_poll */

/* REAL display power control on this board [MEASURED 2026-10-03].
 * config.h calls PB4 the "backlight enable (active-LOW)", but driving PB4 HIGH
 * changes nothing — the backlight stays lit. display_set_backlight() is a no-op
 * here, which is why display.screen_on_secs never saved any power and why a
 * cell died overnight with the panel lit the whole time.
 * PA4 + PA6 HIGH genuinely cuts display VCC and the backlight with it, matching
 * app.c's sleep path. PA5 is deliberately NEVER touched: it is one of the
 * coil-gate candidates (PB0/PB8/PA5) and HIGH there fires the heating element.
 * Cutting VCC also depowers the GC9107, so waking requires a full display_init(). */
static void panel_power(uint8_t on) {
    if (on) GPIOA->BSRR = (1UL << (4 + 16)) | (1UL << (6 + 16));   /* LOW  = powered */
    else    GPIOA->BSRR = (1UL << 4)        | (1UL << 6);          /* HIGH = off     */
}

static volatile uint8_t need_panel_wake;   /* set by 0xAF, serviced in the idle loop */

/* Is the I2C master still there?
 *
 * Only a 0xAF from Meshtastic re-powers the panel, so if the master dies while
 * the display is off the vape sits dark forever and looks broken however many
 * times the button is pressed [MEASURED 2026-10-07: XIAO battery went flat,
 * kbd_polls froze, 55 button presses registered locally with nowhere to go].
 *
 * Detect it by watching kbd_polls stop advancing -- Meshtastic polls 0x5F every
 * ~20 ms. Deliberately sampled here in the idle loop rather than timestamping
 * inside transaction(), which is RAMFUNC and timing-critical. The latch avoids
 * 16-bit ms wraparound: once set it stays until polling resumes. */
#define MESH_GONE_MS 3000u
static uint32_t prev_polls;
static uint16_t polls_quiet_since;
static uint8_t  mesh_gone;

static void track_master(void) {
    uint32_t p = MB->kbd_polls;
    uint16_t t = ms_now();
    if (p != prev_polls) {
        prev_polls = p;
        polls_quiet_since = t;
        if (mesh_gone) { mesh_gone = 0; MB->mesh_gone = 0; }
    } else if (!mesh_gone && (uint16_t)(t - polls_quiet_since) > MESH_GONE_MS) {
        mesh_gone = 1;
        MB->mesh_gone = 1;
    }
}

/* ── Button -> keycode ─────────────────────────────────────────────
 * Polled from the idle loop, never from the bus handlers: keeping it out of
 * the RAMFUNC path means it cannot perturb I2C timing. One pending keycode is
 * enough — Meshtastic polls every ~20 ms, far faster than a human can press.
 * The keycode is produced on RELEASE, so the press duration picks short vs long.
 *
 * Caveat: the button is not sampled while a transaction is in progress, so a
 * press falling entirely inside one render (<= 91 ms) can be missed. Human
 * presses are far longer than that, so in practice it does not bite. */
static volatile uint8_t pending_key;
static uint8_t  btn_prev;
static uint16_t btn_t0;         /* when the current press started        */
static uint8_t  tap_pending;    /* a tap is waiting out the double window */
static uint16_t tap_rel;        /* when that tap was released            */
static uint8_t  eat_release;    /* ignore the release that completes a double */

static void emit_key(uint8_t k) {
    pending_key = k;
    MB->last_key = k;
    MB->keys++;
    /* Local wake: with no master to send 0xAF, the panel would stay dark and the
     * vape would look dead. Bring it back ourselves so a press always produces
     * visible proof of life. Only when the master is actually gone -- if it is
     * alive it owns the display and a press will make it send 0xAF anyway. */
    if (mesh_gone && !MB->disp_on) {
        need_panel_wake = 1;
        MB->disp_on = 1;    /* the panel really will be on; keeps state honest and
                             * stops every later press re-running display_init() */
    }
}

static void button_poll(void) {
    uint8_t now = (uint8_t)(((GPIOA->IDR >> BTN_PIN) & 1u) ^ 1u);   /* active LOW */
    uint16_t t = ms_now();
    MB->btn_now = now;

    if (now && !btn_prev) {                           /* press edge */
        if (tap_pending && (uint16_t)(t - tap_rel) < BTN_DOUBLE_MS) {
            tap_pending = 0;                          /* 2nd tap in time: Esc */
            eat_release = 1;                          /* its release is not a new tap */
            emit_key((uint8_t)KEY_ESC);
        }
        btn_t0 = t;
    } else if (!now && btn_prev) {                    /* release edge */
        if (eat_release) {
            eat_release = 0;
        } else {
            uint16_t held = (uint16_t)(t - btn_t0);
            if (held >= BTN_SELECT_MS) {
                emit_key((uint8_t)KEY_ENTER);         /* hold: unambiguous, fire now */
                tap_pending = 0;
            } else if (held >= BTN_DEBOUNCE_MS) {
                tap_pending = 1;                      /* defer: may be half a double */
                tap_rel = t;
            }
        }
    } else if (tap_pending && !now &&
               (uint16_t)(t - tap_rel) >= BTN_DOUBLE_MS) {
        tap_pending = 0;                              /* window closed: it was a single */
        emit_key((uint8_t)KEY_RIGHT);
    }

    btn_prev = now;
}

/* ── SSD1306 emulation ─────────────────────────────────────────────── */

static uint8_t fb[8 * 128];             /* page-major, like the SSD1306 GDDRAM */
static uint16_t line[2 * 128];          /* one logical row, doubled */

static struct {
    uint8_t ctrl;           /* 1: next byte is a control byte */
    uint8_t co, dc;         /* from the control byte: continuation, data/command */
    uint8_t cmd, nargs, argi, args[2];
    uint8_t mode;           /* 0x20 addressing mode: 0 horizontal, 2 page */
    uint8_t c0, c1, p0, p1; /* window */
    uint8_t col, page;      /* write pointer */
    uint8_t segremap, comdec, invert;
    uint8_t dmin, dmax;     /* dirty page range, dmin > dmax = clean */
    uint8_t draw;           /* window just filled: render now */
    uint8_t ever;           /* a frame has been drawn */
} S = { .ctrl = 1, .mode = 2, .c0 = 0, .c1 = 127, .p0 = 0, .p1 = 7, .dmin = 8, .dmax = 0 };

#define ON_COL  COL_RGB(103, 234, 148)  /* Meshtastic green */

/* Meshtastic's default SSD1306 setup (0xA0, 0xC0) came out upside down on the
 * vape panel [OBSERVED 2026-09-27], so rotate 180° on top of the controller's
 * own SEG/COM flip commands. */
/* 1 on vape #2 (GV2024 0714v1), 0 on vape #3 — the panel is mounted the other
 * way up on that unit, so the correct value is per-device, not per-firmware.
 * If the UI reads upside down, flip this. [MEASURED 2026-10-03] */
/* X and Y flips are INDEPENDENT. A single ROTATE_180 flag could only reach two
 * of the four orientations, and on this unit both of those came out mirrored
 * [MEASURED 2026-10-11] — the panel init appears to mirror one axis already.
 * Live-pokable over SWD so all four can be tried without reflashing:
 *   bit0 = flip X, bit1 = flip Y.   mwb &orient <0..3>, then force a full
 *   redraw by setting S.dmin=0 / S.dmax=7. */
/* 0 on one test unit [MEASURED 2026-10-16 via live poke]; 3 on another. The
 * initializer must match the unit this build ships to, or a power cycle
 * silently reverts a live-tuned orientation. Override at build time with
 *   VAPE_CFLAGS=-DORIENT_DEFAULT=3 python3 tools/i2cslave_tool.py build */
#ifndef ORIENT_DEFAULT
#define ORIENT_DEFAULT 0u
#endif
volatile uint8_t orient = ORIENT_DEFAULT;
#define OFF_COL COL_BLACK

/* Draw dirty pages to the panel, 2x tall at rows 16..143. Runs from flash;
 * called while the slave holds SCL, so the master simply waits. */

static uint8_t  bat_cut;        /* 1 = cut off: backlight off, rendering stopped */

/* Self-recovery after a vape reset [MEASURED 2026-10-08].
 *
 * Normally a render is triggered by the 0x21/0x22 window filling up, or by the
 * idle loop after 50 ms of bus quiet. Both can fail together: after the vape is
 * reflashed, Meshtastic keeps running and sends only PARTIAL updates (it assumes
 * the panel still holds what it drew before), so no window ever completes — and
 * the bus is never quiet for 50 ms because the CardKB at 0x5F is polled every
 * ~20 ms. Result: data pours in, nothing is ever drawn, and the screen sits on
 * the magenta progress colour until the user presses a button.
 *
 * Fallback: once a full frame's worth of pixel data has arrived with no render,
 * draw anyway. */
#define FORCE_RENDER_BYTES 1024u        /* 128x64 / 8 = one full SSD1306 frame */
static uint16_t bytes_since_render;
static uint8_t  bat_strikes;
static uint16_t bat_t0;
static uint16_t last_render_ms; /* PA6 is unusable as an ADC input until this settles */

__attribute__((long_call, noinline)) static void render(void) {
    if (bat_cut) return;        /* battery too low: do not drive the panel */
    if (S.dmin > S.dmax) return;
    uint16_t t0 = ms_now();
    if (!S.ever) { display_fill(OFF_COL); S.ever = 1; S.dmin = 0; S.dmax = 7; }
    /* y = panel row (0..63 before 2x), sy = framebuffer row. When flipped, the
     * dirty framebuffer pages land on the mirrored panel rows. */
    uint32_t flip_y = S.comdec ^ ((orient >> 1) & 1u);
    uint32_t y0 = flip_y ? (7u - S.dmax) * 8u : S.dmin * 8u;
    uint32_t y1 = flip_y ? (8u - S.dmin) * 8u : (S.dmax + 1u) * 8u;
    for (uint32_t y = y0; y < y1; y++) {
        uint32_t sy = flip_y ? 63u - y : y;
        const uint8_t *row = &fb[(sy >> 3) * 128u];
        uint32_t bit = 1u << (sy & 7u);
        for (uint32_t x = 0; x < 128u; x++) {
            uint32_t sx = (S.segremap ^ (orient & 1u)) ? 127u - x : x;
            uint32_t on = (row[sx] & bit) ? 1u : 0u;
            line[x] = line[128u + x] = (on ^ S.invert) ? ON_COL : OFF_COL;
        }
        display_draw_chunk_cpu(line, (uint16_t)(16u + 2u * y), 2u);
    }
    S.dmin = 8; S.dmax = 0;
    bytes_since_render = 0;
    uint16_t dt = (uint16_t)(ms_now() - t0);
    MB->last_draw_ms = dt;
    if (dt > MB->max_draw_ms) MB->max_draw_ms = dt;
    MB->frames++;
    last_render_ms = ms_now();      /* PA6 was just driven: battery reads invalid */
}

/* Sample the cell every BAT_CHECK_MS and blank the panel if it is running low.
 * Called from the idle loop only, never mid-transaction: bat_read_raw() flips
 * PA6 to analog for ~50 us, and PA6 is also the display VCC enable. */
static void battery_poll(void) {
    uint16_t t = ms_now();
    if ((uint16_t)(t - bat_t0) < BAT_CHECK_MS) return;
    /* ONLY sample while Meshtastic has the panel switched off (0xAE).
     *
     * PA6 is both the battery sense input and a display VCC P-FET enable, held
     * LOW to keep the panel powered. bat_read_raw() releases it to analog for
     * ~50 us per conversion, which momentarily cuts panel power — do that every
     * few seconds with the display live and the controller eventually browns
     * out and loses its init, leaving a WHITE screen while the firmware happily
     * keeps drawing into it [MEASURED 2026-10-03]. Waiting for the display to
     * be idle is not enough: the power glitch happens regardless of rendering.
     * With the panel already off there is nothing to disturb. Pair this with a
     * short display.screen_on_secs (30) so idle windows actually occur. */
    if (MB->disp_on) return;
    if ((uint16_t)(t - last_render_ms) < BAT_QUIET_MS) return;
    bat_t0 = t;

    uint16_t raw = 0;
    for (uint32_t i = 0; i < BAT_SAMPLES; i++) {
        uint16_t r = bat_read_raw();
        if (r > raw) raw = r;               /* max: early samples read low */
    }
    if (raw < BAT_FLOOR_RAW) return;        /* implausible: the MCU could not run
                                             * this low, so distrust the sample */
    MB->bat_raw = raw;

    /* Releasing PA6 for the conversion leaves the panel showing WHITE until
     * something repaints it — a button press was observed to clear it, which
     * proves the controller is still initialised and only the content is lost
     * [MEASURED 2026-10-03].
     *
     * A REPAINT IS NOT ENOUGH — tried, still went white. The VCC glitch resets
     * the GC9107 to its power-on state, which is ASLEEP; it ignores window and
     * pixel writes until SLPOUT/DISPON are re-sent. Only a full display_init()
     * recovers it. (A button press appeared to fix it because Meshtastic's
     * response happens to drive a path that wakes the panel.)
     *
     * This is why BAT_CHECK_MS is 60 s: each sample costs a re-init. It is
     * invisible in practice because we only sample while the panel is already
     * blanked (disp_on == 0), so the user is not looking at it. */
    if (MB->bat_mode == 0) return;          /* isolation test: touch nothing */

    if (MB->bat_mode >= 2) {
        display_init();
        SPI1->CR1 &= ~SPI_CR1_SPE;          /* restore the /4 SPI speed that */
        SPI1->CR1 = (SPI1->CR1 & ~(7UL << 3)) | SPI_CR1_BR_DIV4;  /* main() set up */
        SPI1->CR1 |= SPI_CR1_SPE;
        /* display_init() switches the backlight on. We only get here with the
         * panel already blanked, so put it straight back off. */
        if (!MB->disp_on || bat_cut) display_set_backlight(0);
    }
    /* display_init() leaves the panel blank, so SOMETHING must be drawn after it
     * or the screen is left white. The `S.ever` case is not enough: before
     * Meshtastic has sent any frames the screen is showing a progress colour,
     * S.ever is false, and skipping the repaint here is exactly what produced
     * the white screens [MEASURED 2026-10-03]. Repaint either way. */
    if (S.ever) { S.dmin = 0; S.dmax = 7; render(); }
    else         display_fill(state_colour());

    if (!bat_cut) {
        if (raw < BAT_CUTOFF_RAW) {
            if (++bat_strikes >= BAT_LOW_STRIKES) {
                bat_cut = 1;
                MB->bat_cut = 1;
                display_set_backlight(0);   /* the dominant load, cut it first */
            }
        } else {
            bat_strikes = 0;                /* one good reading clears the count */
        }
    } else if (raw >= BAT_RESUME_RAW) {     /* recovered (charged, or rebounded) */
        bat_cut = 0;
        MB->bat_cut = 0;
        bat_strikes = 0;
        display_set_backlight(1);
        S.dmin = 0; S.dmax = 7;             /* force a full repaint */
    }
}

static inline __attribute__((always_inline)) void ssd_data(uint8_t b) {
    uint8_t col = S.col, page = S.page;
    /* Fallback trigger — see FORCE_RENDER_BYTES. Guards against partial updates
     * that never fill a window while the keyboard keeps the bus too busy for the
     * idle-loop render to fire. */
    if (++bytes_since_render >= FORCE_RENDER_BYTES) S.draw = 1;
    fb[(page & 7u) * 128u + (col & 127u)] = b;
    if (page < S.dmin) S.dmin = page;
    if (page > S.dmax) S.dmax = page;
    if (S.mode == 0) {                      /* horizontal: wrap col, then page */
        if (col >= S.c1) {
            col = S.c0;
            if (page >= S.p1) { page = S.p0; S.draw = 1; } else page++;
        } else col++;
    } else {                                /* page mode: col only */
        col = (uint8_t)((col + 1u) & 127u);
    }
    S.col = col; S.page = page;
}

static inline __attribute__((always_inline)) void ssd_cmd(uint8_t b) {
    if (S.nargs) {                          /* argument of a pending command */
        S.args[S.argi++] = b;
        if (S.argi < S.nargs) return;
        S.nargs = 0;
        switch (S.cmd) {
        case 0x20: S.mode = S.args[0] & 3u; break;
        /* 0x21/0x22 exist only in horizontal/vertical addressing (SSD1306
         * datasheet; page-mode masters use 0xB0 + column nibbles), so a window
         * implies horizontal and overrides the power-on default of page mode.
         * Without this, a vape that reboots while the radio stays up decodes
         * the radio's windowed partial updates in page mode — every rect
         * smears across one page row and the UI collapses into horizontal
         * streaks until the radio next reboots [OBSERVED 2026-10-16]. */
        case 0x21: S.c0 = S.args[0] & 127u; S.c1 = S.args[1] & 127u; S.col = S.c0; S.mode = 0; break;
        case 0x22: S.p0 = S.args[0] & 7u;   S.p1 = S.args[1] & 7u;   S.page = S.p0; S.mode = 0; break;
        }
        MB->win = S.c0 | (uint32_t)S.c1 << 8 | (uint32_t)S.p0 << 16 | (uint32_t)S.p1 << 24;
        return;
    }
    S.cmd = b; S.argi = 0;
    switch (b) {
    case 0x21: case 0x22: S.nargs = 2; break;
    case 0x20: case 0x81: case 0xD5: case 0xA8: case 0xD3: case 0x8D:
    case 0xDA: case 0xD9: case 0xDB: S.nargs = 1; break;
    /* Cut real power, not just the inert PB4. This is what actually saves battery. */
    case 0xAE: MB->disp_on = 0; display_set_backlight(0); panel_power(0); break;
    /* Waking needs VCC back plus a full display_init(), which is far too slow to
     * run here — we are inside a transaction holding SCL. Flag it for the idle
     * loop instead. Honour the cutoff: a flat battery overrides Meshtastic. */
    case 0xAF: MB->disp_on = 1; if (!bat_cut) need_panel_wake = 1; break;
    case 0xA0: case 0xA1: S.segremap = b & 1u; break;
    case 0xC0: S.comdec = 0; break;
    case 0xC8: S.comdec = 1; break;
    case 0xA6: case 0xA7: S.invert = b & 1u; S.dmin = 0; S.dmax = 7; break;
    default:
        if (b >= 0xB0 && b <= 0xB7) S.page = b & 7u;                       /* page mode */
        else if (b <= 0x0F) S.col = (uint8_t)((S.col & 0xF0u) | b);        /* col low  */
        else if (b <= 0x1F) S.col = (uint8_t)((S.col & 0x0Fu) | (b & 7u) << 4); /* col high */
        break;
    }
}

/* One byte written to us (SCL held by us). */
static inline __attribute__((always_inline)) void ssd_byte(uint8_t b) {
    if (S.ctrl) {
        S.co = b & 0x80u; S.dc = b & 0x40u; S.ctrl = 0;
        return;
    }
    if (S.dc) ssd_data(b); else ssd_cmd(b);
    if (S.co) S.ctrl = 1;                   /* Co=1: one byte, then a new control byte */
}

/* One transaction, entered just after a START. Returns the event that ended
 * it: EV_START (repeated start: call again), EV_STOP, or EV_TMO. SCL is
 * released on every return. */
RAMFUNC static int transaction(void) {
    uint8_t a, d;
    int r;
    if (!wait_level(SCL, 0)) { MB->tmo_site[4]++; return EV_TMO; }
    scl_low();
    r = rx_byte(&a);
    if (r != EV_BYTE) return r;
    uint8_t addr7 = (uint8_t)(a >> 1);
    if (addr7 != ADDR && addr7 != KBD_ADDR) {
        scl_rel();                  /* NACK: leave SDA released */
        MB->last_addr = a;
        MB->other_addr++;
        return EV_STOP;             /* not ours: wait for the next START */
    }
    if (!send_ack()) return EV_TMO;
    MB->last_addr = a;
    if (a & 1) {
        if (addr7 == KBD_ADDR) {    /* CardKB poll: one byte, 0 = no key */
            MB->kbd_polls++;
            for (;;) {
                uint8_t k = pending_key;
                int ack = tx_byte(k);
                if (ack < 0) return EV_TMO;         /* keep the key for the next poll */
                if (k) { pending_key = KEY_NONE; MB->kbd_sent++; }   /* consume once delivered */
                if (!ack) { scl_rel(); return EV_STOP; }
            }
        }
        MB->hits_r++;
        for (;;) {
            int ack = tx_byte(PROBE_REPLY);
            if (ack < 0) return EV_TMO;
            MB->reads++;
            if (!ack) { scl_rel(); return EV_STOP; }   /* master NACK: STOP follows */
        }
    }
    if (addr7 == KBD_ADDR) {        /* writes to the keyboard: ACK and discard */
        MB->kbd_writes++;
        for (;;) {
            r = rx_byte(&d);
            if (r != EV_BYTE) return r;
            if (!send_ack()) return EV_TMO;
        }
    }
    MB->hits_w++;
    S.ctrl = 1;                     /* each transaction starts with a control byte */
    for (;;) {
        r = rx_byte(&d);
        if (r != EV_BYTE) return r;
        if (!send_ack()) return EV_TMO;
        MB->wbytes++;
        if (MB->log_len < LOG_MAX) LOG[MB->log_len++] = d;
        ssd_byte(d);
        if (S.draw) { S.draw = 0; render(); }   /* SCL still held: master waits */
    }
}

/* Poll the idle bus for up to `polls` reads. Returns 1 on a confirmed START,
 * else 2 if the lines moved, else 0. */
RAMFUNC static int wait_start(uint32_t polls) {
    uint32_t prev = GPIOC->IDR, moved = 0;
    while (polls--) {
        uint32_t v = GPIOC->IDR;
        if (v != prev) {
            moved = 2;
            if ((prev & SCL) && (prev & SDA) && (v & SCL) && !(v & SDA) && confirm_start())
                return 1;
            prev = v;
        }
    }
    return moved;
}

static uint16_t state_colour(void) {
    if (MB->wbytes) return COL_MAGENTA;
    if (MB->reads)  return COL_GREEN;
    if (MB->hits_w || MB->hits_r) return COL_YELLOW;
    return COL_BLUE;
}

int main(void) {
    coil_gates_off();                 /* both coil gates LOW before anything else */
    IWDG_START();
    IWDG_CONFIGURE_26S();
    clock_init();
    clock_boost_48mhz();
    tim1_init();
    display_init();                   /* picks SPI1 /16 at 48 MHz; use /4 (12 MHz) */
    SPI1->CR1 &= ~SPI_CR1_SPE;
    SPI1->CR1 = (SPI1->CR1 & ~(7UL << 3)) | SPI_CR1_BR_DIV4;
    SPI1->CR1 |= SPI_CR1_SPE;
    display_set_backlight(1);
    bat_init();                       /* ADC ch6 / PA6 for the low-voltage cutoff */

    /* PC14/PC15: open-drain outputs, released (HIGH via pull-ups). */
    RCC->APB2ENR |= RCC_APB2ENR_IOPCEN;
    GPIOC->BSRR = SCL | SDA;
    GPIOC->OTYPER |= SCL | SDA;
    GPIOC->PUPDR = (GPIOC->PUPDR & ~((3UL << 28) | (3UL << 30))) | (1UL << 28) | (1UL << 30);
    GPIOC->OSPEEDR |= (3UL << 28) | (3UL << 30);
    GPIOC->MODER = (GPIOC->MODER & ~((3UL << 28) | (3UL << 30))) | (1UL << 28) | (1UL << 30);

    /* PA7: button input with internal pull-up (active LOW). GPIOA's clock is
     * already on from coil_gates_off(). Input mode is PA7's reset state, but
     * set it explicitly so this does not depend on what ran before. */
    GPIOA->MODER &= ~(3UL << (BTN_PIN * 2));
    GPIOA->PUPDR = (GPIOA->PUPDR & ~(3UL << (BTN_PIN * 2))) | (1UL << (BTN_PIN * 2));

    for (uint32_t i = 1; i < sizeof(Mb) / 4; i++) ((volatile uint32_t *)MB)[i] = 0;
    MB->magic = 0x53433249UL;         /* "I2CS" */
    MB->bat_mode = 0;                 /* start in isolation mode: sample, touch
                                       * nothing. Raise it over SWD to compare. */

    uint16_t shown = 0, last_act = ms_now();
    uint32_t n = 0;
    for (;;) {
        int w = wait_start(4096);
        if (w == 1) {
            int r;
            do {
                MB->starts++;
                r = transaction();
            } while (r == EV_START);
            if (r == EV_STOP) MB->stops++;
            if (r == EV_TMO) { MB->timeouts++; scl_rel(); sda_rel(); }
        }
        if (w) last_act = ms_now();
        if (need_panel_wake) {
            /* Panel was fully depowered, so the controller lost everything:
             * restore VCC, re-init it, put the SPI speed back, then repaint. */
            need_panel_wake = 0;
            panel_power(1);
            display_init();
            SPI1->CR1 &= ~SPI_CR1_SPE;
            SPI1->CR1 = (SPI1->CR1 & ~(7UL << 3)) | SPI_CR1_BR_DIV4;
            SPI1->CR1 |= SPI_CR1_SPE;
            display_set_backlight(1);
            if (S.ever) { S.dmin = 0; S.dmax = 7; render(); }
            else         display_fill(state_colour());
        }
        track_master();
        button_poll();
        battery_poll();
        IWDG_FEED();
        if (!(++n & 0xFu)) MB->loops++;
        uint16_t quiet = (uint16_t)(ms_now() - last_act);
        if (S.ever) {
            /* Page-mode or partial writes never "fill the window": draw them once
             * the bus has been quiet a while. */
            if (S.dmin <= S.dmax && quiet >= 50) render();
        } else {
            uint16_t c = state_colour();
            if (c != shown && quiet >= 200) {
                display_fill(c);      /* progress colours until the first frame */
                shown = c;
            }
        }
    }
}

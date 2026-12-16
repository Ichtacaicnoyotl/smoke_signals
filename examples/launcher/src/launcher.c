/* launcher.c — switch between Flappy and Slots on the device, no reflashing.
 *
 * Both games are linked into one image and dispatched at runtime. The choice
 * lives in NV_KEY_APP_0, which nv.h reserves for exactly this, so it survives
 * power loss and the vape boots straight back into whichever game you left.
 *
 *   Hold the button 10 s  ->  store the other game, then reboot into it.
 *
 * Both games define app_init/app_update/app_wake, which would collide at link
 * time. Each is therefore compiled through a thin wrapper that renames those
 * three symbols before including the game's source (flappy_wrap.c,
 * slots_wrap.c). Neither game's source is modified, so they stay in step with
 * upstream. The renamed symbols deliberately avoid slots_init/slots_update/
 * slots_wake, which slots.c already exports -- renaming onto those would make
 * the app entry point call itself.
 *
 * Trade-off: this takes over the 10 s hold from each game's own hard-reset
 * (Flappy's on_hard_reset, Slots' counter clear). The framework supports only
 * one hold callback, and switching games is the more useful binding.
 */
#include <stdint.h>
#include "app.h"
#include "nv.h"

void game_flappy_init(void);
void game_flappy_update(uint32_t frame);
void game_flappy_wake(void);

void game_slots_init(void);
void game_slots_update(uint32_t frame);
void game_slots_wake(void);

#define GAME_FLAPPY 0u
#define GAME_SLOTS  1u
#define GAME_COUNT  2u

static uint8_t game;

/* Cortex-M0+ software reset. The SDK has no helper for this. AIRCR ignores any
 * write without the 0x5FA key in its top half; SYSRESETREQ is bit 2. */
static void reboot(void) {
    *(volatile uint32_t *)0xE000ED0CUL = (0x5FAUL << 16) | (1UL << 2);
    for (;;) { }                    /* the reset lands before this returns */
}

/* Bound to the 10 s hold: remember the next game, then restart into it.
 * Rebooting rather than re-initialising in place means the incoming game gets
 * genuinely fresh state -- neither game expects its statics to be reused. */
static void switch_game(void) {
    nv_write(NV_KEY_APP_0, (uint32_t)((game + 1u) % GAME_COUNT));
    reboot();
}

void app_init(void) {
    game = (uint8_t)(nv_read(NV_KEY_APP_0, GAME_FLAPPY) % GAME_COUNT);

    if (game == GAME_SLOTS) game_slots_init();
    else                    game_flappy_init();

    /* Registered AFTER the game's own init so ours wins: both games set a 10 s
     * hold of their own, and the framework keeps only the last one. */
    app_set_hold_reset(10000, switch_game);
}

void app_update(uint32_t frame) {
    if (game == GAME_SLOTS) game_slots_update(frame);
    else                    game_flappy_update(frame);
}

void app_wake(void) {
    if (game == GAME_SLOTS) game_slots_wake();
    else                    game_flappy_wake();
}

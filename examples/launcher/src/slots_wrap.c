/* slots_wrap.c — compile the Slots app layer with its entry points renamed.
 *
 * Only examples/slots/src/main.c defines app_*; the game logic in slots.c is
 * compiled normally and linked alongside. The new names deliberately are NOT
 * slots_init/slots_update/slots_wake -- slots.c already exports those, and
 * renaming onto them would turn main.c's app_init into a call to itself. */
#define app_init   game_slots_init
#define app_update game_slots_update
#define app_wake   game_slots_wake

#include "../../slots/src/main.c"

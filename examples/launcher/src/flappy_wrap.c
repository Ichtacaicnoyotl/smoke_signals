/* flappy_wrap.c — compile Flappy with its app entry points renamed.
 *
 * Flappy and Slots both define app_init/app_update/app_wake; linking them
 * together needs one of each renamed. Doing it here keeps examples/flappy
 * untouched, so it still builds and runs standalone. */
#define app_init   game_flappy_init
#define app_update game_flappy_update
#define app_wake   game_flappy_wake

#include "../../flappy/src/flappy.c"

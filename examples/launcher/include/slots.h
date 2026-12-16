/* Forwarding header: slots' main.c does #include "slots.h", and the build only
 * puts THIS example's include/ on the path. Forward to the real one rather than
 * copying it, so there is no second copy to drift. */
#include "../../slots/include/slots.h"

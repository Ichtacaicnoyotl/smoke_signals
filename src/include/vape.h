/* vaporware/include/vape.h — Framework-internal hardware safety stubs
 *
 * These functions are called automatically by the app framework (app.c).
 * Apps do not need to call them directly.
 */
#ifndef VAPE_H
#define VAPE_H

#include <stdint.h>
#include "n32g031.h"

/* Force both coil MOSFET gates off: PB8 (coil A, TIM8_CH1) and PA5 (coil B,
 * TIM1_CH3) as push-pull outputs driven LOW.  HIGH fires the heating element.
 * Source: decompile of the GV2024 stock firmware, which drives both coils and
 * parks both gates low.  PB0, the gate on some other board revisions, is NOT
 * driven here.  Header-only
 * so standalone firmwares without vape.c can call it first thing in main(). */
static inline void coil_gates_off(void) {
    RCC->APB2ENR |= RCC_APB2ENR_IOPAEN | RCC_APB2ENR_IOPBEN;
    GPIOB->BSRR = 1UL << (8 + 16);                    /* latch LOW before enabling output */
    GPIOA->BSRR = 1UL << (5 + 16);
    GPIOB->OTYPER &= ~(1UL << 8);
    GPIOA->OTYPER &= ~(1UL << 5);
    GPIOB->MODER = (GPIOB->MODER & ~(3UL << (8 * 2))) | (1UL << (8 * 2));
    GPIOA->MODER = (GPIOA->MODER & ~(3UL << (5 * 2))) | (1UL << (5 * 2));
}

/* Called by the framework before clock_init(). */
void vape_safety_init(void);

/* Called by the framework after display_init(). */
void vape_init(void);

#endif /* VAPE_H */

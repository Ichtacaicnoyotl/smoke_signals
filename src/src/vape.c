/* src/vape.c — Framework hardware safety init
 *
 * The coil MOSFET gate pin VARIES BY BOARD REVISION: PB0, PB8 and PA5 have all
 * been seen (PB0 came from Ghidra analysis of one firmware dump).  On every
 * variant, HIGH energises the heating element and LOW is the safe state.
 *
 * vape_safety_init() is called as the VERY FIRST thing in main(), before any
 * other hardware init.  It parks PB8 and PA5 LOW.  It does NOT drive PB0:
 * check your own board's gate pin before trusting this (docs/GUIDE.md, Safety).
 *
 * Nothing in this repository drives a coil gate HIGH.  Battery sense is
 * PA6 / ADC channel 6 (config.h), not PB0 / channel 8 as older comments said.
 */
#include "vape.h"
#include "config.h"

void vape_safety_init(void) {
    /* Drive both coil MOSFET gates LOW (PB8 = coil A, PA5 = coil B on the
     * GV2024 board). HIGH energises the coil. Latch LOW before enabling output. */
    RCC->APB2ENR |= RCC_APB2ENR_IOPAEN | RCC_APB2ENR_IOPBEN;
    GPIOB->BSRR = 1UL << (8 + 16);
    GPIOA->BSRR = 1UL << (5 + 16);
    GPIOB->OTYPER &= ~(1UL << 8);
    GPIOA->OTYPER &= ~(1UL << 5);
    GPIOB->MODER = (GPIOB->MODER & ~(3UL << (8 * 2))) | (1UL << (8 * 2));
    GPIOA->MODER = (GPIOA->MODER & ~(3UL << (5 * 2))) | (1UL << (5 * 2));
}

void vape_init(void) {
    /* No-op in this SDK release.
     * Reserved for future coil PWM or temperature-sensing init. */
}

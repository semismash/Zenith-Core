/* Zenith Core demo: computes digits of pi with the Rabinowitz-Wagon spigot algorithm, integer maths only.
 * Every step needs a divide and a modulo, which rv32i does in software (libgcc), so this is a nice stress test.
 * Digits are streamed in groups of 10. Plain text, no ANSI escapes needed. */
#include <stdint.h>
#include "zenith.h"

#define DIGITS 300u
#define LEN    (10u * DIGITS / 3u + 1u)

static uint32_t a[LEN];

static char     ob[96];
static uint32_t on;
static void flush(void) { if (on) { z_puts(ob, on); on = 0; } }
static void put(char c) { if (on >= sizeof ob) flush(); ob[on++] = c; }

static uint32_t emitted;       /* digits emitted so far, the leading 3 included */
static void emit(uint32_t d)
{
    put((char)('0' + d));
    emitted++;
    if (emitted == 1u) put('.');
    if (emitted > 1u) {
        uint32_t k = emitted - 1u;                  /* digits after the decimal point */
        if (k % 50u == 0u) { put('\n'); flush(); }
        else if (k % 10u == 0u) { put(' '); flush(); }
    }
}

int main(void)
{
    Z_PUTS_LIT("pi, computed on Zenith Core (integer spigot):\n");

    for (uint32_t i = 0; i < LEN; i++) a[i] = 2u;

    uint32_t nines = 0, predigit = 0;
    for (uint32_t j = 1; j <= DIGITS; j++) {
        uint32_t q = 0;
        for (uint32_t i = LEN; i > 0; i--) {
            uint32_t x = 10u * a[i - 1u] + q * i;
            a[i - 1u] = x % (2u * i - 1u);
            q = x / (2u * i - 1u);
        }
        a[0] = q % 10u;
        q /= 10u;

        if (q == 9u) {
            nines++;
        } else if (q == 10u) {
            if (j > 1u) emit(predigit + 1u);
            for (; nines; nines--) emit(0);
            predigit = 0;
        } else {
            if (j > 1u) emit(predigit);
            predigit = q;
            for (; nines; nines--) emit(9);
        }
    }
    emit(predigit);
    flush();
    Z_PUTS_LIT("\ndone\n");
    return 0;
}

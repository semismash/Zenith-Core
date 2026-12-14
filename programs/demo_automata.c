/* Zenith Core demo: one-dimensional cellular automata, Rule 90 (Sierpinski triangle), Rule 30 (chaos) and Rule 110
 * (the Turing-complete one). One generation is printed per line, so the pattern scrolls down the terminal.
 * Plain text, no ANSI escapes needed. Each row is one framed message (z_puts). */
#include <stdint.h>
#include "zenith.h"

#define WIDTH 63u              /* odd, so a single seed cell sits exactly in the middle */
#define ROWS  28u

static char row[WIDTH + 1u];
static uint8_t cell[2][WIDTH];

static void run(uint8_t rule, const char *title, uint32_t tlen)
{
    uint32_t cur = 0;
    for (uint32_t x = 0; x < WIDTH; x++) cell[0][x] = 0;
    cell[0][WIDTH / 2u] = 1;

    z_puts(title, tlen);
    for (uint32_t r = 0; r < ROWS; r++) {
        uint8_t *a = cell[cur], *b = cell[cur ^ 1u];
        for (uint32_t x = 0; x < WIDTH; x++) {
            row[x] = a[x] ? '#' : ' ';
            uint32_t l = a[x == 0 ? WIDTH - 1u : x - 1u];
            uint32_t rr = a[x == WIDTH - 1u ? 0u : x + 1u];
            uint32_t idx = (l << 2) | ((uint32_t)a[x] << 1) | rr;
            b[x] = (uint8_t)((rule >> idx) & 1u);
        }
        row[WIDTH] = '\n';
        z_puts(row, WIDTH + 1u);
        cur ^= 1u;
    }
}

#define RUN(rule, title) run((rule), (title), (uint32_t)(sizeof(title) - 1u))

int main(void)
{
    RUN(90,  "\nRule 90: Sierpinski triangle\n");
    RUN(30,  "\nRule 30: chaos from a single cell\n");
    RUN(110, "\nRule 110: Turing complete\n");
    Z_PUTS_LIT("\ndone\n");
    return 0;
}

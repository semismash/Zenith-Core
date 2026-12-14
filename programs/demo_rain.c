/* Zenith Core demo: "digital rain" in green, falling columns with a bright head.
 * Needs an ANSI terminal with colour, at least 80x24. Runs for a fixed number of ticks, then restores the terminal.
 * The UART only carries ~960 characters per second, so only a handful of columns fall at a time. */
#include <stdint.h>
#include "zenith.h"

#define W        60
#define H        22
#define MAXACT   7u
#define TICKS    500u
#define PAUSE    220000u       /* busy-wait per tick, roughly 40 ms at 50 MHz (about 9 cycles per pass), tune to taste */

static char     ob[768];
static uint32_t on;
static void flush(void) { if (on) { z_puts(ob, on); on = 0; } }
static void put(char c) { if (on >= sizeof ob) flush(); ob[on++] = c; }
static void str(const char *s) { while (*s) put(*s++); }
static void num(uint32_t v) { char t[10]; int n = 0; do { t[n++] = (char)('0' + v % 10u); v /= 10u; } while (v); while (n) put(t[--n]); }
static void at(uint32_t row, uint32_t col) { str("\033["); num(row); put(';'); num(col); put('H'); }

static uint32_t rng = 2463534242u;
static uint32_t rnd(void) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return rng; }
static char glyph(void) { static const char set[] = "01ABCDEFXYZ$#@%&*+=<>?"; return set[rnd() % (sizeof set - 1u)]; }

static void delay(uint32_t n) { for (volatile uint32_t i = 0; i < n; i++) { } }

static uint8_t act[W], ln[W];
static int16_t hy[W];
static char    last[W];

int main(void)
{
    uint32_t nact = 0;
    str("\033[2J\033[?25l\033[32m");
    at(24, 1); str("Zenith Core | RV32I @ 50 MHz | digital rain");
    flush();

    for (uint32_t t = 0; t < TICKS; t++) {
        if (nact < MAXACT) {                               /* start one new drop in a random idle column */
            uint32_t c = rnd() % W;
            if (!act[c]) { act[c] = 1; hy[c] = -1; ln[c] = (uint8_t)(5u + rnd() % 12u); last[c] = 0; nact++; }
        }
        for (uint32_t c = 0; c < W; c++) {
            if (!act[c]) continue;
            hy[c]++;
            int y = hy[c];
            if (y > 0 && y - 1 < H && last[c]) { at((uint32_t)y, c + 1u); str("\033[32m"); put(last[c]); }      /* old head -> dim */
            if (y < H) { last[c] = glyph(); at((uint32_t)y + 1u, c + 1u); str("\033[97m"); put(last[c]); }       /* new head -> bright */
            int ty = y - (int)ln[c];
            if (ty >= 0 && ty < H) { at((uint32_t)ty + 1u, c + 1u); put(' '); }
            if (ty >= H - 1) { act[c] = 0; nact--; }
        }
        str("\033[32m");
        at(H + 1, 1);
        flush();
        delay(PAUSE);
    }

    str("\033[0m\033[2J\033[H\033[?25h");
    flush();
    Z_PUTS_LIT("rain stopped\n");
    return 0;
}

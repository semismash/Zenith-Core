/* Zenith Core demo: Conway's Game of Life on a 40x20 torus, seeded with an R-pentomino.
 * Only the cells that changed are redrawn (cursor addressing), because the UART is only ~960 characters per second.
 * Needs a terminal that understands ANSI escapes and is at least 80x24. Output goes out as framed messages (z_puts). */
#include <stdint.h>
#include "zenith.h"

#define W      40
#define H      20
#define GENS   330u
#define PAUSE  500000u         /* extra busy-wait per generation, roughly 90 ms at 50 MHz (about 9 cycles per pass), tune to taste */

/* ---- tiny output buffer: everything is batched into as few z_puts() frames as possible ---- */
static char     ob[1024];
static uint32_t on;
static void flush(void) { if (on) { z_puts(ob, on); on = 0; } }
static void put(char c) { if (on >= sizeof ob) flush(); ob[on++] = c; }
static void str(const char *s) { while (*s) put(*s++); }
static void num(uint32_t v) { char t[10]; int n = 0; do { t[n++] = (char)('0' + v % 10u); v /= 10u; } while (v); while (n) put(t[--n]); }
static void at(uint32_t row, uint32_t col) { str("\033["); num(row); put(';'); num(col); put('H'); }

static uint8_t grid[2][H][W];

static void delay(uint32_t n) { for (volatile uint32_t i = 0; i < n; i++) { } }

int main(void)
{
    uint32_t cur = 0, gen = 0, pop = 0;

    /* R-pentomino near the centre */
    static const uint8_t seed[5][2] = { {0, 1}, {0, 2}, {1, 0}, {1, 1}, {2, 1} };
    for (int i = 0; i < 5; i++) grid[0][H / 2 - 1 + seed[i][0]][W / 2 - 1 + seed[i][1]] = 1;

    str("\033[2J\033[?25l");
    at(1, 1);  str("Zenith Core | RV32I @ 50 MHz | Conway's Game of Life");
    for (uint32_t y = 0; y < H; y++)
        for (uint32_t x = 0; x < W; x++)
            if (grid[0][y][x]) { at(y + 2, x + 1); put('#'); pop++; }

    for (;;) {
        at(H + 3, 1); str("gen "); num(gen); str("   pop "); num(pop); str("      ");
        at(H + 4, 1);                       /* park the cursor out of the way */
        flush();
        if (gen >= GENS) break;
        delay(PAUSE);

        uint8_t (*a)[W] = grid[cur];
        uint8_t (*b)[W] = grid[cur ^ 1u];
        uint32_t ly = 0xFFFFu, lx = 0xFFFFu;
        pop = 0;
        for (uint32_t y = 0; y < H; y++) {
            uint32_t ym = (y == 0) ? H - 1u : y - 1u, yp = (y == H - 1u) ? 0u : y + 1u;
            for (uint32_t x = 0; x < W; x++) {
                uint32_t xm = (x == 0) ? W - 1u : x - 1u, xp = (x == W - 1u) ? 0u : x + 1u;
                uint32_t n = (uint32_t)a[ym][xm] + a[ym][x] + a[ym][xp] + a[y][xm] + a[y][xp] + a[yp][xm] + a[yp][x] + a[yp][xp];
                uint8_t was = a[y][x];
                uint8_t now = was ? (uint8_t)(n == 2u || n == 3u) : (uint8_t)(n == 3u);
                b[y][x] = now;
                pop += now;
                if (now != was) {
                    if (!(y == ly && x == lx + 1u)) at(y + 2, x + 1);   /* cursor already there after the previous cell */
                    put(now ? '#' : ' ');
                    ly = y; lx = x;
                }
            }
        }
        cur ^= 1u;
        gen++;
    }

    at(H + 4, 1); str("done after "); num(gen); str(" generations\033[?25h");
    flush();
    return 0;
}

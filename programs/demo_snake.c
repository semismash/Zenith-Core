/* Zenith Core demo: Snake, playable over the UART, with an autopilot for when nobody is typing.
 *
 * Controls: send a one-letter message with the CLI (the CLI's message command, e.g. sendmsg):
 *     w a s d   steer           p   toggle autopilot           q   quit
 * Any key starts the game ('p' starts it on autopilot). Input is only polled between ticks; the UART receive FIFO
 * keeps up to 16 bytes, so a key that arrives while a frame is being drawn is read at the next poll.
 * Needs an ANSI terminal of at least 80x24. */
#include <stdint.h>
#include "zenith.h"

#define W        40
#define H        18
#define TICK     15000000u     /* receive-poll timeout per tick, roughly 300 ms at 50 MHz (a key that arrives ends the wait early) */

static char     ob[512];
static uint32_t on;
static void flush(void) { if (on) { z_puts(ob, on); on = 0; } }
static void put(char c) { if (on >= sizeof ob) flush(); ob[on++] = c; }
static void str(const char *s) { while (*s) put(*s++); }
static void num(uint32_t v) { char t[10]; int n = 0; do { t[n++] = (char)('0' + v % 10u); v /= 10u; } while (v); while (n) put(t[--n]); }
static void at(uint32_t row, uint32_t col) { str("\033["); num(row); put(';'); num(col); put('H'); }
static void cell(uint32_t x, uint32_t y, char c) { at(y + 3u, x + 2u); put(c); }

static uint32_t rng = 2463534242u;
static uint32_t rnd(void) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return rng; }

/* Returns the first printable byte of one received frame, or 0 if nothing arrived within `timeout`. */
static int poll_key(uint32_t timeout)
{
    uint8_t b;
    if (z_uart_rx(&b, timeout) != 0 || b != Z_MSG_STR) return 0;
    uint32_t size = 0;
    for (int i = 0; i < 4; i++) {
        if (z_uart_rx(&b, 1000000u) != 0) return 0;
        size |= (uint32_t)b << (8 * i);
    }
    if (size > 16u) size = 16u;
    int key = 0;
    for (uint32_t i = 0; i < size; i++) {
        if (z_uart_rx(&b, 1000000u) != 0) break;
        if (!key && b > ' ') key = b;
    }
    return key;
}

static uint8_t  occ[H][W];
static uint8_t  sx[W * H], sy[W * H];
static uint32_t head, tail, len;
static int      fx, fy;

static const int8_t DX[4] = { 0, 1, 0, -1 };       /* up, right, down, left */
static const int8_t DY[4] = { -1, 0, 1, 0 };

static void place_food(void)
{
    do { fx = (int)(rnd() % W); fy = (int)(rnd() % H); } while (occ[fy][fx]);
    cell((uint32_t)fx, (uint32_t)fy, '*');
}

static int blocked(int x, int y) { return x < 0 || y < 0 || x >= W || y >= H || occ[y][x]; }

/* greedy autopilot: of straight / left / right pick a free move that gets closest to the food */
static int autopilot(int d)
{
    int best = d, bestdist = 1 << 20;
    int hx = sx[head], hy = sy[head];
    for (int k = 0; k < 3; k++) {
        int nd = (k == 0) ? d : (k == 1) ? ((d + 3) & 3) : ((d + 1) & 3);
        int nx = hx + DX[nd], ny = hy + DY[nd];
        if (blocked(nx, ny)) continue;
        int dist = (nx > fx ? nx - fx : fx - nx) + (ny > fy ? ny - fy : fy - ny);
        if (dist < bestdist) { bestdist = dist; best = nd; }
    }
    return best;
}

int main(void)
{
    str("\033[2J\033[?25l");
    at(1, 1); str("Zenith Core Snake  -  w/a/s/d steer, p autopilot, q quit");
    at(H + 5, 1); str("press a key to start (p = autopilot)");
    at(H + 6, 1);
    flush();

    int key = 0;
    uint32_t spin = 0;
    while (!(key = poll_key(Z_UART_FOREVER))) spin++;   /* never returns 0 in practice; the loop is just a guard */
    rng ^= spin * 2654435761u + (uint32_t)key;
    if (!rng) rng = 1u;

    int ap = (key == 'p');
    if (key == 'q') { str("\033[?25h"); at(H + 6, 1); flush(); return 0; }

    /* playfield border */
    at(2, 1);  put('+'); for (int x = 0; x < W; x++) put('-'); put('+');
    for (int y = 0; y < H; y++) { at((uint32_t)y + 3u, 1); put('|'); at((uint32_t)y + 3u, W + 2u); put('|'); }
    at(H + 3, 1); put('+'); for (int x = 0; x < W; x++) put('-'); put('+');
    at(H + 5, 1); str("                                     ");

    head = 2; tail = 0; len = 3;
    for (uint32_t i = 0; i < 3; i++) { sx[i] = (uint8_t)(W / 2 - 2 + (int)i); sy[i] = H / 2; occ[H / 2][sx[i]] = 1; cell(sx[i], sy[i], i == 2 ? '@' : 'o'); }
    int d = 1;
    place_food();

    uint32_t score = 0;
    for (;;) {
        at(H + 5, 1); str("score "); num(score); str(ap ? "   autopilot  " : "   manual      ");
        at(H + 6, 1);
        flush();

        int k = poll_key(TICK);
        if (k == 'q') break;
        if (k == 'p') ap = !ap;
        else if (k == 'w' && d != 2) d = 0;
        else if (k == 'd' && d != 3) d = 1;
        else if (k == 's' && d != 0) d = 2;
        else if (k == 'a' && d != 1) d = 3;
        if (ap) d = autopilot(d);

        int nx = sx[head] + DX[d], ny = sy[head] + DY[d];
        int eat = (nx == fx && ny == fy);
        if (!eat) {                                        /* the tail moves away first, so its cell is free */
            cell(sx[tail], sy[tail], ' ');
            occ[sy[tail]][sx[tail]] = 0;
            tail = (tail + 1u) % (W * H);
            len--;
        }
        if (blocked(nx, ny)) {
            at(H + 5, 1); str("GAME OVER, score "); num(score); str("                ");
            break;
        }
        cell(sx[head], sy[head], 'o');
        head = (head + 1u) % (W * H);
        sx[head] = (uint8_t)nx; sy[head] = (uint8_t)ny;
        occ[ny][nx] = 1; len++;
        cell((uint32_t)nx, (uint32_t)ny, '@');
        if (eat) {
            score++;
            if (len >= W * H) { at(H + 5, 1); str("YOU FILLED THE BOARD"); break; }
            place_food();
        }
    }
    str("\033[?25h");
    at(H + 6, 1);
    flush();
    return 0;
}

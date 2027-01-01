// [CHANGED] : unit test for the branch predictor (built and run by tests/run_all.py, suite "predictor").
//
// Part 1: directed checks of the rules in docs/Branch_Predictor_Spec.md.
// Part 2: random lookups and resolves, compared every cycle against a plain C++ model of the same rules.
//
// The sizes come in as -D macros so they match the generated rv32i.sv of each configuration.

#include <cstdint>
#include <cstdio>
#include <deque>
#include <memory>
#include <random>
#include <vector>
#include <verilated.h>
#include "Vbp_tb.h"

//--------------------------------------------------------------------------------
// [CHANGED] : the same two things test_main.cpp has, without them the link fails on MSYS2
double sc_time_stamp() { return 0; }

#if defined(_WIN32)
#include <string>
namespace std { namespace __cxx11 { template class basic_string<char>; } }
#endif
//--------------------------------------------------------------------------------

static constexpr int BHT_N = 1 << PC_IDX_BIT_C;
static constexpr int PHT_N = 1 << HISTORY_BIT_C;
static constexpr int SETS  = 1 << BTB_IDX_BIT_C;
static constexpr int WAYS  = 4;

static int checks = 0, failures = 0;

#define CHECK(cond, ...)                                                        \
    do {                                                                        \
        ++checks;                                                               \
        if (!(cond)) {                                                          \
            if (++failures <= 20) { std::printf("FAIL line %d: ", __LINE__);    \
                                    std::printf(__VA_ARGS__); std::printf("\n"); } \
        }                                                                       \
    } while (0)

struct Pred {                   // what the lookup says, carried with the instruction
    bool taken = false, is_branch = false, hit = false;
    uint32_t next = 0, history = 0;
};
struct Resolve {                // what EX reports, all zeros = a bubble
    uint32_t pc = 0, target = 0;
    bool is_branch = false, is_jump = false, taken = false;
    Pred pred;
};

static bool mispredicted(const Resolve &r) {
    return r.pred.taken != r.taken || (r.taken && r.pred.next != r.target);
}
static uint32_t shift(uint32_t h, bool t) { return (h >> 1) | (uint32_t(t) << (HISTORY_BIT_C - 1)); }

// ------------------------------------------------------------------------------------------ DUT driver
struct Dut {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    std::unique_ptr<Vbp_tb> top{new Vbp_tb{ctx.get()}};
    bool last_mispredict = false;

    Dut() {
        top->rst_n = 0; top->clk = 0;
        drive(0, false, Resolve{});
        top->eval(); top->clk = 1; top->eval(); top->clk = 0;
        top->rst_n = 1; top->eval();
    }

    void drive(uint32_t pc, bool valid, const Resolve &r) {
        top->pc = pc; top->predict_valid = valid;
        top->ex_pc = r.pc; top->ex_is_branch = r.is_branch; top->ex_is_jump = r.is_jump;
        top->ex_br_taken_predict = r.pred.taken; top->ex_br_taken_actual = r.taken;
        top->ex_br_history = r.pred.history; top->ex_btb_hit = r.pred.hit;
        top->ex_br_target = r.target; top->ex_br_target_predict = r.pred.next;
    }

    Pred peek() {
        top->eval();
        last_mispredict = top->mispredict_out;
        return {bool(top->branch_taken), bool(top->is_branch_out), bool(top->btb_hit_out),
                top->pc_addr, top->br_history_out};
    }

    Pred cycle(uint32_t pc, bool valid, const Resolve &r = Resolve{}) {
        drive(pc, valid, r);
        const Pred p = peek();
        top->clk = 1; top->eval(); top->clk = 0; top->eval();
        return p;
    }
    Pred look(uint32_t pc) { drive(pc, false, Resolve{}); return peek(); }     // no clock, no state change

    // EX resolves one instruction (the lookup port sits on an address that never hits)
    void resolve(const Resolve &r) {    // [CHANGED] : one more idle cycle, the tables are written a cycle after EX
        cycle(0x1FFC, false, r);
        const bool mispredict = last_mispredict;
        cycle(0x1FFC, false);
        last_mispredict = mispredict;
    }
    void jump(uint32_t pc, uint32_t target) { resolve({pc, target, false, true, true, look(pc)}); }
    void branch(uint32_t pc, uint32_t target, bool taken) { resolve({pc, target, true, false, taken, look(pc)}); }
};

// ------------------------------------------------------------------------------------- reference model
struct Model {
    struct Way { bool valid = false, uncond = false; uint32_t tag = 0, target = 0; };
    struct Set { Way way[WAYS]; int plru[3] = {0, 0, 0}; };
    std::vector<Set> btb = std::vector<Set>(SETS);
    std::vector<uint32_t> bht = std::vector<uint32_t>(BHT_N, 0);
    std::vector<int> pht = std::vector<int>(PHT_N, 0);

    struct Write {                  // [CHANGED] : table writes decided in one cycle and applied in the next
        bool repair = false, late = false, spec = false, spec_taken = false;
        int widx = 0;
        bool train = false, hit = false, taken = false;
        uint32_t history = 0;
        bool write = false, invalidate = false, uncond = false;
        int wset = 0;
        uint32_t tag = 0, target = 0;
    } pending;

    static int bht_of(uint32_t pc) { return (pc >> 2) % BHT_N; }
    static int set_of(uint32_t pc) { return (pc >> 2) % SETS; }
    static uint32_t tag_of(uint32_t pc) { return (pc & 0x3FFFF) >> 2 >> BTB_IDX_BIT_C; }

    Pred cycle(uint32_t pc, bool valid, const Resolve &r) {
        const Write &u = pending;   // [CHANGED] : what gets written this cycle was decided in the previous one

        // PHT, with the write forwarded to the read
        const uint32_t history = bht[bht_of(pc)];
        const uint32_t train = u.hit ? u.history : bht[u.widx];
        const int trained = u.taken ? (pht[train] < 3 ? pht[train] + 1 : 3) : (pht[train] > 0 ? pht[train] - 1 : 0);
        const int counter = (u.train && history == train) ? trained : pht[history];

        // BTB: the set being written, forwarded to the read
        Set next = btb[u.wset];
        int match = -1;
        for (int w = 0; w < WAYS; w++) if (next.way[w].valid && next.way[w].tag == u.tag) match = w;
        if (u.invalidate) {
            if (match >= 0) next.way[match].valid = false;
        } else if (u.write) {
            const Way entry{true, u.uncond, u.tag, u.target};
            if (match >= 0) {
                next.way[match] = entry;
            } else {
                const int half = next.plru[0], node = 1 + half, victim = 2 * half + next.plru[node];
                next.way[victim] = entry;
                next.plru[node] ^= 1;
                next.plru[0] ^= 1;
            }
        }
        const Set &view = ((u.write || u.invalidate) && set_of(pc) == u.wset) ? next : btb[set_of(pc)];
        int hit = -1;
        for (int w = WAYS - 1; w >= 0; w--) if (view.way[w].valid && view.way[w].tag == tag_of(pc)) hit = w;

        Pred p;
        p.history = history;
        p.next = pc + 4;
        if (hit >= 0) {
            p.hit = true;
            p.is_branch = !view.way[hit].uncond;
            p.taken = view.way[hit].uncond || counter >= 2;
            if (p.taken) p.next = view.way[hit].target << 2;
        }

        // clock edge
        if (u.train)    pht[train] = trained;
        if (u.repair)    bht[u.widx] = shift(u.history, u.taken);
        else if (u.late) bht[u.widx] = shift(bht[u.widx], u.taken);
        else if (u.spec) bht[u.widx] = shift(bht[u.widx], u.spec_taken);
        if (u.write || u.invalidate) {
            btb[u.wset] = next;
        } else if (hit >= 0) {                      // read hits move the PLRU bits too
            Set &s = btb[set_of(pc)];
            s.plru[0] = hit < 2;
            s.plru[hit < 2 ? 1 : 2] = !(hit & 1);
        }

        // [CHANGED] : this cycle's decisions, for the next one
        const bool miss = mispredicted(r), cf = r.is_branch || r.is_jump;
        Write n;
        n.repair = miss && r.is_branch && r.pred.hit;
        n.late = !n.repair && r.is_branch && !r.pred.hit;
        n.widx = (n.repair || n.late) ? bht_of(r.pc) : bht_of(pc);
        n.spec = !n.repair && !n.late && p.is_branch && valid && !miss;
        n.spec_taken = p.taken;
        n.train = r.is_branch;
        n.hit = r.pred.hit;
        n.taken = r.taken;
        n.history = r.pred.history;
        n.write = miss && cf;
        n.invalidate = r.pred.hit && !cf;
        n.uncond = r.is_jump;
        n.wset = set_of(r.pc);
        n.tag = tag_of(r.pc);
        n.target = (r.target & 0x3FFFF) >> 2;
        pending = n;
        return p;
    }
};

// -------------------------------------------------------------------------------------- directed checks
static void directed() {
    const uint32_t base = 0x2000, stride = SETS * 4;                // same BTB set, different tags

    {   // a taken branch and a jump get allocated, a not-taken branch does not
        Dut d;
        CHECK(!d.look(base).hit && d.look(base).next == base + 4, "hit straight out of reset");
        d.branch(base, 0x3000, false);
        CHECK(!d.look(base).hit, "a not-taken branch was allocated");
        d.branch(base, 0x3000, true);
        CHECK(d.last_mispredict, "first taken branch was not a mispredict");
        CHECK(d.look(base).hit && d.look(base).is_branch, "taken branch not allocated");
        d.jump(base + 4, 0x4000);
        const Pred p = d.look(base + 4);
        CHECK(p.hit && !p.is_branch && p.taken && p.next == 0x4000, "jump not predicted taken (next %05x)", p.next);
    }

    {   // unit test 1: updating a branch again never creates a second way with the same tag
        Dut d;
        for (int w = 0; w < WAYS; w++) d.jump(base + w * stride, 0x3000 + 16 * w);
        for (int i = 0; i < 16; i++) d.jump(base, i & 1 ? 0x5000 : 0x6000);         // target changes every time
        for (int w = 1; w < WAYS; w++) {
            const Pred p = d.look(base + w * stride);
            CHECK(p.hit && p.next == uint32_t(0x3000 + 16 * w), "way %d was evicted by a duplicate", w);
        }
        CHECK(d.look(base).next == 0x5000, "target was not updated in place");
    }

    {   // unit test 2: after a mispredict the repaired history includes the actual outcome
        Dut d;
        d.branch(base, 0x3000, true);                               // missed the BTB, shifted in at EX
        uint32_t expect = shift(0, true);
        std::mt19937 rng(7);
        for (int i = 0; i < 200; i++) {
            const Pred p = d.cycle(base, true);                     // looked up: predicted outcome shifted in
            CHECK(p.hit && p.history == expect, "step %d: history %x, expected %x", i, p.history, expect);
            const bool taken = rng() & 1;
            d.resolve({base, 0x3000, true, false, taken, p});
            expect = shift(expect, taken);                          // right or wrong, ends up as the real outcome
        }
    }

    {   // a false hit is a mispredict and is dropped, a wrong target is a mispredict
        Dut d;
        d.jump(base, 0x3000);
        d.resolve({base, 0, false, false, false, d.look(base)});
        CHECK(d.last_mispredict, "false hit not flagged");
        CHECK(!d.look(base).hit, "false hit stayed in the BTB");
        d.jump(base, 0x3000);
        d.jump(base, 0x3100);
        CHECK(d.last_mispredict, "wrong target not flagged");
        CHECK(d.look(base).next == 0x3100, "wrong target not corrected");
        d.jump(base, 0x3100);
        CHECK(!d.last_mispredict, "correct prediction flagged as mispredict");
    }

    {   // a jump entry sitting on a (not taken) conditional branch turns back into a branch entry
        Dut d;
        d.jump(base, 0x3000);
        d.branch(base, 0x3000, false);
        CHECK(d.look(base).hit && d.look(base).is_branch, "entry is still marked as a jump");
    }

    {   // it learns a repeating T T N loop completely
        Dut d;
        int wrong_late = 0;
        for (int i = 0; i < 300; i++) {
            const Pred p = d.cycle(base, true);
            const bool taken = (i % 3) != 2;
            if (i >= 150 && p.taken != taken) wrong_late++;
            d.resolve({base, 0x3000, true, false, taken, p});
        }
        CHECK(wrong_late == 0, "%d mispredicts on a T T N loop after warm-up", wrong_late);
    }
}

// ------------------------------------------------------------------------------------------ random test
static void random_test(uint32_t seed, int cycles) {
    Dut d;
    Model m;
    std::mt19937 rng(seed);
    auto pick = [&](uint32_t n) { return rng() % n; };

    // a small pool of PCs so that sets fill up, histories alias and tags repeat
    std::vector<uint32_t> pcs;
    for (int i = 0; i < 24; i++) pcs.push_back(0x2000 + pick(4) * 4 + pick(12) * SETS * 4);
    const uint32_t targets[] = {0x0, 0x100, 0x2004, 0x21FFC};

    std::deque<std::pair<uint32_t, Pred>> in_flight;
    const int before = failures;
    for (int c = 0; c < cycles && failures - before < 5; c++) {
        const uint32_t pc = pcs[pick(pcs.size())];
        const bool valid = pick(4) != 0;

        Resolve r;                                                  // a bubble half of the time
        if (pick(2)) {
            if (!in_flight.empty() && pick(8) != 0) { r.pc = in_flight.front().first; r.pred = in_flight.front().second; in_flight.pop_front(); }
            else { r.pc = pcs[pick(pcs.size())]; r.pred.next = r.pc + 4; }
            const uint32_t kind = pick(8);                          // 0-4 branch, 5-6 jump, 7 neither
            r.is_branch = kind < 5;
            r.is_jump = kind == 5 || kind == 6;
            r.taken = r.is_jump || (r.is_branch && pick(3) != 0);
            r.target = targets[pick(4)];
        }

        const Pred got = d.cycle(pc, valid, r);
        const Pred want = m.cycle(pc, valid, r);
        CHECK(got.hit == want.hit && got.taken == want.taken && got.is_branch == want.is_branch
              && got.next == want.next && got.history == want.history,
              "seed %u cycle %d pc %05x: hit %d/%d taken %d/%d next %05x/%05x history %x/%x", seed, c, pc,
              got.hit, want.hit, got.taken, want.taken, got.next, want.next, got.history, want.history);
        CHECK(d.last_mispredict == mispredicted(r), "seed %u cycle %d: mispredict_out", seed, c);

        if (valid) in_flight.emplace_back(pc, got);
        if (in_flight.size() > 4) in_flight.pop_front();
    }
}

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    directed();
    for (uint32_t seed = 1; seed <= 20; seed++) random_test(seed, 5000);
    std::printf("%d checks, %d failed\n", checks, failures);
    return failures ? 1 : 0;
}

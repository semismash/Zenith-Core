// NEW: unit test for the branch predictor (built and run by tests/run_all.py, suite "predictor").
//
// Part 1: directed checks of the rules in docs/Branch_Predictor_Spec.md.
// Part 2: random lookups and resolves, compared every cycle against a plain C++ model of the same spec.
//
// The sizes come in as -D macros so they match the generated rv32i.sv of each configuration.

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <memory>
#include <random>
#include <vector>
#include <verilated.h>
#include "Vbp_tb.h"

static constexpr int BHT_N = 1 << BP_BHT_IDX_BITS;
static constexpr int PHT_N = 1 << BP_HIST_BITS;
static constexpr int SETS  = 1 << BP_BTB_SETS_LOG2;
static constexpr int WAYS  = BP_BTB_WAYS;
static constexpr int ADDR_BITS = 18;

static int checks = 0, failures = 0;

#define CHECK(cond, ...)                                                        \
    do {                                                                        \
        ++checks;                                                               \
        if (!(cond)) {                                                          \
            if (++failures <= 20) { std::printf("FAIL line %d: ", __LINE__);    \
                                    std::printf(__VA_ARGS__); std::printf("\n"); } \
        }                                                                       \
    } while (0)

struct Info { bool looked_up = false, hit = false, uncond = false, taken = false; uint32_t history = 0; };
struct Pred { Info info; uint32_t target = 0; };
struct Resolve {
    bool valid = false, is_branch = false, is_jump = false, taken = false;
    uint32_t pc = 0, target = 0;
    Info info;
};

// ------------------------------------------------------------------------------------------ DUT driver
struct Dut {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    std::unique_ptr<Vbp_tb> top{new Vbp_tb{ctx.get()}};

    Dut() { reset(); }

    void reset() {
        top->rst_n = 0; top->clk = 0;
        drive(0, false, Resolve{});
        top->eval(); top->clk = 1; top->eval(); top->clk = 0;
        top->rst_n = 1; top->eval();
    }

    void drive(uint32_t pc, bool fire, const Resolve &r) {
        top->lookup_pc = pc; top->lookup_fire = fire;
        top->res_valid = r.valid; top->res_is_branch = r.is_branch; top->res_is_jump = r.is_jump;
        top->res_taken = r.taken; top->res_pc = r.pc; top->res_target = r.target;
        top->res_looked_up = r.info.looked_up; top->res_hit = r.info.hit; top->res_uncond = r.info.uncond;
        top->res_pred_taken = r.info.taken; top->res_history = r.info.history;
    }

    Pred peek() {
        top->eval();
        Pred p;
        p.info = {true, bool(top->pred_hit), bool(top->pred_uncond), bool(top->pred_taken), top->pred_history};
        p.target = top->pred_pc;
        return p;
    }

    void edge() { top->clk = 1; top->eval(); top->clk = 0; top->eval(); }

    // one cycle: lookup at pc (optionally accepted) and optionally a resolve
    Pred cycle(uint32_t pc, bool fire, const Resolve &r = Resolve{}) {
        drive(pc, fire, r);
        Pred p = peek();
        edge();
        return p;
    }
    Pred look(uint32_t pc) { drive(pc, false, Resolve{}); return peek(); }   // no clock, no state change
    void idle(int n = 2) { for (int i = 0; i < n; i++) cycle(0, false); }

    // resolve one instruction and let the update land
    void resolve(bool is_branch, bool is_jump, bool taken, uint32_t pc, uint32_t target, Info info = Info{}) {
        cycle(0, false, Resolve{true, is_branch, is_jump, taken, pc, target, info});
        idle();
    }
};

// ------------------------------------------------------------------------------------- reference model
struct Model {
    struct Entry { bool valid = false, uncond = false; uint32_t tag = 0, target = 0; };
    struct State {
        std::vector<Entry> btb = std::vector<Entry>(SETS * WAYS);
        std::vector<std::vector<int>> tree = std::vector<std::vector<int>>(SETS, std::vector<int>(WAYS, 0));
        std::vector<uint32_t> bht = std::vector<uint32_t>(BHT_N, 0);
        std::vector<int> pht = std::vector<int>(PHT_N, 2);          // weakly taken
    } s;
    Resolve pending;                                                // the registered update

    static bool fits(uint32_t a) { return (a >> ADDR_BITS) == 0 && (a & 3) == 0; }
    static int  set_of(uint32_t pc) { return (pc >> 2) % SETS; }
    static uint32_t tag_of(uint32_t pc) { return (pc & ((1u << ADDR_BITS) - 1)) >> 2 >> BP_BTB_SETS_LOG2; }
    static int  bht_of(uint32_t pc) { return (pc >> 2) % BHT_N; }
    static uint32_t shift(uint32_t h, bool t) { return (h >> 1) | (uint32_t(t) << (BP_HIST_BITS - 1)); }

    // apply the pending update to a state; returns true if it wrote the BHT
    bool apply(State &st) const {
        const Resolve &u = pending;
        const bool cf = u.is_branch || u.is_jump;
        if (!u.valid || !(cf || u.info.hit)) return false;
        bool wrote_bht = false;
        if (u.is_branch) {
            const uint32_t cur = st.bht[bht_of(u.pc)];
            int &ctr = st.pht[u.info.looked_up ? u.info.history : cur];
            ctr = u.taken ? (ctr < 3 ? ctr + 1 : 3) : (ctr > 0 ? ctr - 1 : 0);
            if (BP_SPEC_HIST && u.info.hit && !u.info.uncond) {
                if (u.taken != u.info.taken) { st.bht[bht_of(u.pc)] = shift(u.info.history, u.taken); wrote_bht = true; }
            } else {
                st.bht[bht_of(u.pc)] = shift(cur, u.taken); wrote_bht = true;
            }
        }
        if (!fits(u.pc)) return wrote_bht;
        const int set = set_of(u.pc);
        Entry *e = &st.btb[set * WAYS];
        int match = -1;
        for (int w = 0; w < WAYS; w++) if (e[w].valid && e[w].tag == tag_of(u.pc)) match = w;
        if (cf && u.taken && fits(u.target)) {
            const Entry want{true, u.is_jump, tag_of(u.pc), u.target};
            if (match >= 0 && e[match].uncond == want.uncond && e[match].target == want.target) return wrote_bht;
            int way = match;
            for (int w = 0; way < 0 && w < WAYS; w++) if (!e[w].valid) way = w;
            if (way < 0) {                                          // tree PLRU: walk down to the victim
                int node = 1;
                while (node < WAYS) node = 2 * node + st.tree[set][node];
                way = node - WAYS;
            }
            e[way] = want;
            for (int node = way + WAYS; node > 1; node /= 2) st.tree[set][node / 2] = !(node & 1);
        } else if (match >= 0 && (!cf || (u.is_branch && u.info.hit && u.info.uncond) || (u.taken && !fits(u.target)))) {
            e[match].valid = false;
        }
        return wrote_bht;
    }

    // what the lookup sees this cycle, then the clock edge
    Pred cycle(uint32_t pc, bool fire, const Resolve &in) {
        State next = s;
        const bool update_wrote_bht = apply(next);
        const State &view = BP_FWD ? next : s;

        Pred p;
        p.info.looked_up = true;
        p.info.history = view.bht[bht_of(pc)];
        const Entry *e = &view.btb[set_of(pc) * WAYS];
        for (int w = 0; w < WAYS; w++) {
            if (fits(pc) && e[w].valid && e[w].tag == tag_of(pc)) {
                p.info.hit = true;
                p.info.uncond = e[w].uncond;
                p.info.taken = e[w].uncond || view.pht[p.info.history] >= 2;
                p.target = e[w].target;
            }
        }
        if (BP_SPEC_HIST && fire && p.info.hit && !p.info.uncond && !update_wrote_bht)
            next.bht[bht_of(pc)] = shift(p.info.history, p.info.taken);

        s = next;
        pending = in;
        return p;
    }
};

// -------------------------------------------------------------------------------------- directed checks
static void directed() {
    const uint32_t base = 0x2000, stride = SETS * 4;                // same BTB set, different tags

    {   // a taken branch is allocated, a jump is predicted taken, a not-taken branch is not allocated
        Dut d;
        CHECK(!d.look(base).info.hit, "hit straight out of reset");
        d.resolve(true, false, false, base, 0x3000);
        CHECK(!d.look(base).info.hit, "a not-taken branch was allocated");
        d.resolve(true, false, true, base, 0x3000);
        Pred p = d.look(base);
        CHECK(p.info.hit && !p.info.uncond && p.target == 0x3000, "taken branch not allocated (target %08x)", p.target);
        d.resolve(false, true, true, base + 4, 0x4000);
        p = d.look(base + 4);
        CHECK(p.info.hit && p.info.uncond && p.info.taken && p.target == 0x4000, "jump not predicted taken");
    }

    {   // unit test 1: resolving a branch again never creates a second way with the same tag
        Dut d;
        for (int w = 0; w < WAYS; w++) d.resolve(false, true, true, base + w * stride, 0x3000 + 16 * w);
        for (int i = 0; i < 4 * WAYS; i++) d.resolve(false, true, true, base, i & 1 ? 0x5000 : 0x6000);
        for (int w = 1; w < WAYS; w++) {
            Pred p = d.look(base + w * stride);
            CHECK(p.info.hit && p.target == uint32_t(0x3000 + 16 * w), "way %d was evicted by a duplicate", w);
        }
        CHECK(d.look(base).target == 0x5000, "target was not updated in place");
        d.resolve(false, true, true, base + WAYS * stride, 0x7000);     // a full set must now evict exactly one
        int hits = 0;
        for (int w = 0; w <= WAYS; w++) hits += d.look(base + w * stride).info.hit;
        CHECK(hits == WAYS, "%d of %d branches in a full set", hits, WAYS + 1);
    }

    {   // unit test 2: after every resolve, mispredicted or not, the history holds the actual outcomes
        Dut d;
        d.resolve(true, false, true, base, 0x3000);
        uint32_t expect = Model::shift(0, true);
        std::mt19937 rng(7);
        for (int i = 0; i < 200; i++) {
            Pred p = d.cycle(base, true);                           // the lookup is accepted (matters for spec history)
            CHECK(p.info.history == expect, "step %d: history %x, expected %x", i, p.info.history, expect);
            const bool taken = rng() & 1;
            d.resolve(true, false, taken, base, 0x3000, p.info);
            expect = Model::shift(expect, taken);
        }
    }

    {   // a false hit (not a control-flow instruction) is dropped; so is a jump entry that turns out to be a branch
        Dut d;
        d.resolve(false, true, true, base, 0x3000);
        Info i = d.look(base).info;
        d.resolve(false, false, false, base, 0, i);
        CHECK(!d.look(base).info.hit, "false hit stayed in the BTB");
        d.resolve(false, true, true, base, 0x3000);
        i = d.look(base).info;
        d.resolve(true, false, false, base, 0x3000, i);
        CHECK(!d.look(base).info.hit, "stale jump entry stayed on a conditional branch");
    }

    {   // targets and PCs that do not fit are not stored, and do not alias
        Dut d;
        d.resolve(false, true, true, base, 0x80000000);
        d.resolve(false, true, true, base + 4, 0x3002);
        d.resolve(false, true, true, 0x40000 + base + 8, 0x3000);
        CHECK(!d.look(base).info.hit, "out-of-range target stored");
        CHECK(!d.look(base + 4).info.hit, "misaligned target stored");
        CHECK(!d.look(base + 8).info.hit, "out-of-range PC aliased onto a real one");
        d.resolve(false, true, true, base, 0x3000);
        CHECK(!d.look(0x40000 + base).info.hit, "out-of-range lookup hit");
        d.resolve(false, true, true, base, 0x80000000);
        CHECK(!d.look(base).info.hit, "entry kept after its target left the range");
    }

    {   // it learns a repeating T T N loop completely
        Dut d;
        int wrong_late = 0;
        for (int i = 0; i < 300; i++) {
            Pred p = d.cycle(base, true);
            const bool taken = (i % 3) != 2;
            const bool predicted = p.info.hit && p.info.taken;
            if (i >= 150 && predicted != taken) wrong_late++;
            d.resolve(true, false, taken, base, 0x3000, p.info);
        }
        CHECK(wrong_late == 0, "%d mispredicts on a T T N loop after warm-up", wrong_late);
    }

    {   // visibility: with BP_FWD the pending update is seen one cycle earlier
        Dut d;
        d.cycle(0, false, Resolve{true, false, true, true, base, 0x3000, Info{}});
        CHECK(d.look(base).info.hit == bool(BP_FWD), "update visibility one cycle after the resolve");
        d.idle(1);
        CHECK(d.look(base).info.hit, "update not visible two cycles after the resolve");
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
    for (int i = 0; i < 24; i++) {
        uint32_t pc = 0x2000 + pick(4) * 4 + pick(3 * WAYS) * SETS * 4;
        if (i % 11 == 10) pc += 0x40000;                            // outside the predictor's range
        pcs.push_back(pc);
    }
    const uint32_t targets[] = {0x0, 0x100, 0x2004, 0x21FFC, 0x3002, 0x80000000u};

    std::deque<std::pair<uint32_t, Info>> in_flight;
    const int before = failures;
    for (int c = 0; c < cycles && failures - before < 5; c++) {
        const uint32_t pc = pcs[pick(pcs.size())];
        const bool fire = pick(4) != 0;

        Resolve r;
        if (pick(2)) {
            r.valid = true;
            if (!in_flight.empty() && pick(8) != 0) { r.pc = in_flight.front().first; r.info = in_flight.front().second; in_flight.pop_front(); }
            else r.pc = pcs[pick(pcs.size())];
            const uint32_t kind = pick(8);                          // 0-4 branch, 5-6 jump, 7 neither
            r.is_branch = kind < 5;
            r.is_jump = kind == 5 || kind == 6;
            r.taken = r.is_jump || (r.is_branch && pick(3) != 0);
            r.target = targets[pick(8) % 6];
        }

        const Pred got = d.cycle(pc, fire, r);
        const Pred want = m.cycle(pc, fire, r);
        CHECK(got.info.hit == want.info.hit && got.info.history == want.info.history,
              "seed %u cycle %d pc %05x: hit %d/%d history %x/%x", seed, c, pc,
              got.info.hit, want.info.hit, got.info.history, want.info.history);
        if (got.info.hit && want.info.hit)
            CHECK(got.info.taken == want.info.taken && got.info.uncond == want.info.uncond && got.target == want.target,
                  "seed %u cycle %d pc %05x: taken %d/%d target %05x/%05x", seed, c, pc,
                  got.info.taken, want.info.taken, got.target, want.target);

        if (fire) in_flight.emplace_back(pc, got.info);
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

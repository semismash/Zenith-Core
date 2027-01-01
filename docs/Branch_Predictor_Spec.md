# Zenith Core branch predictor

**Status:** the modules in `src/design/predictor/` implement this spec and are tested on their own. **They are not
instantiated yet**, so the CPU behaves (and times) exactly as before. The integration section is a proposal, still to
be discussed.

The design starts from the riscVia predictor (two-level local direction predictor plus a 4-way PLRU BTB), shrunk to
fit Zenith's 136 KiB of code space and moved to the front of fetch.

## 1. Overview

The predictor is asked about an **address**, before the instruction at that address has arrived. A BTB hit means "a
control-flow instruction lives here". It is trained when that instruction resolves in EX.

```
 IF:   req_pc ─┬─> BTB (tag match) ───────────────> hit, type, target ─┐
               └─> BHT (history of this PC) ─> PHT (2-bit counter) ────┴─> taken? next req_pc = target : req_pc + 4

 EX:   outcome ──> [update register] ──> BTB / BHT / PHT write
```

The predictor is only ever a hint. EX compares every prediction with what really happened and redirects on a
difference, so a wrong, stale or aliased entry costs cycles and never correctness.

## 2. Parameters (`rv32i.sv`)

| Parameter | Default | Meaning |
|---|---|---|
| `BP_BHT_IDX_BITS` | 8 | BHT has 2^n entries, indexed by `pc[n+1:2]` |
| `BP_HIST_BITS` | 8 | history length; PHT has 2^n counters |
| `BP_BTB_SETS_LOG2` | 5 | BTB has 2^n sets (at least 1), indexed by `pc[n+1:2]` |
| `BP_BTB_WAYS` | 4 | power of two, at least 2 |
| `BP_FWD` | 0 | forward the pending table write to the lookup (section 5) |
| `BP_SPEC_HIST` | 0 | speculative history (section 6) |
| `BP_ADDR_BITS` | 18 (derived) | `$clog2(RAM_END)`: code only exists below this |

The 8/8 sizes, `BP_FWD` and `BP_SPEC_HIST` are to be chosen by measurement once integrated.

## 3. Storage

| Structure | Entry | Default size |
|---|---|---|
| BTB data, one RAM per way | type (1) + tag (11) + target (16) | 128 x 28 = 3584 bits |
| BTB valid bits | 1 per way, in flops with reset | 128 bits |
| BTB PLRU | tree, `ways - 1` per set, in flops | 96 bits |
| BHT | 8-bit history | 2048 bits |
| PHT | 2-bit counter | 512 bits |
| **Total** | | **about 6.4 kbit** (riscVia: about 57.6 kbit) |

The BHT, PHT and BTB data arrays have **no reset**, so the FPGA can put them in distributed RAM. They start from
their `initial` values (history 0, counters weakly taken) and keep their contents across a button reset. Only the BTB
valid bits reset, which is enough to make every old entry a miss. For an ASIC flow the `initial` blocks are ignored;
the contents are then random at power-up, which is harmless for the same reason.

## 4. Lookup rules

* Looked up with the request address of the **sequential** fetch path only. Redirect targets and replayed requests
  are not looked up (their addresses arrive late), so the first instruction after a redirect is never predicted.
* Hit = a valid way of the set has the same tag, and the PC is word aligned and below 2^`BP_ADDR_BITS`.
* Predicted taken = hit and (entry is a jump, or the PHT counter for this PC's history is 2 or 3).
* Predicted target = the stored 16-bit word address, zero extended to 32 bits.

## 5. Update rules

The resolve inputs are **registered** before they touch any table, so the late EX signals (`branch_taken` and the
target) do not drive the tables in the same cycle. The write lands one cycle after EX, and lookups see it the cycle
after that. With `BP_FWD = 1` the pending write is forwarded to the lookup, which sees it one cycle earlier at the
cost of a longer fetch path.

An instruction is reported once, when it leaves EX, if it is a branch, a jump, or was a BTB hit.

| Resolved instruction | BTB | BHT / PHT |
|---|---|---|
| Taken branch or jump, no entry | allocate: an invalid way first, else the PLRU victim | branches only |
| Taken, entry has another target or type | rewrite it in place | branches only |
| Taken, entry already correct | nothing (PLRU untouched) | branches only |
| Not-taken branch | nothing; never allocated | shift in 0, count down |
| Not-taken branch on a **jump** entry | invalidate | shift in 0, count down |
| Not a control-flow instruction (false hit) | invalidate | nothing |
| PC or target that cannot be stored | never allocated; an existing entry with that target problem is invalidated | branches only |

* The BTB checks for its own tag before choosing a way, so a set never holds the same tag twice.
* PLRU moves only when an entry is written.
* The PHT counter trained is the one that made the prediction (the history carried with the instruction). With no
  lookup, it is the history currently stored for that PC.
* The BHT shifts the **actual** outcome into the top bit of the history.

## 6. Speculative history (`BP_SPEC_HIST = 1`)

A lookup that hits a conditional entry shifts the **predicted** outcome into the history at once. If EX finds the
direction wrong, it writes back the carried history with the **actual** outcome shifted in. One write port: a resolving
branch wins over a speculative shift in the same cycle.

Known limits, both affecting accuracy only: shifts made by lookups on a wrong path are not undone, and a shift that
loses the write port to a resolving branch is not replayed.

## 7. What the pipeline carries

`BPInfo` (packed, 28 bits): `looked_up`, `hit`, `uncond`, `taken`, `target_addr[15:0]`, `history[7:0]`.
All zeros means "no lookup", which is what bubbles, flushes and unpredicted fetches should hold.

## 8. Module interface

`branch_predictor`:

| Port | Direction | Meaning |
|---|---|---|
| `lookup_pc` | in | address of the sequential request |
| `lookup_fire` | in | that request is accepted this cycle (used only by `BP_SPEC_HIST`) |
| `pred_info`, `pred_pc` | out | combinational answer for `lookup_pc` |
| `res_valid` | in | one cycle per instruction leaving EX; must be low while stalled |
| `res_is_branch`, `res_is_jump`, `res_taken` | in | what it was and what it did |
| `res_pc`, `res_target` | in | its address and actual target |
| `res_info` | in | the `pred_info` it was fetched with |

## 9. Integration (proposed, not done, to be discussed)

Mispredict, checked in EX:

```
mispredict  = (pred.taken != actual_taken) || (actual_taken && {pred.target_addr, 2'b00} != actual_target)
redirect_pc = actual_taken ? actual_target : ex_pc + 4
```

The target comparison must use all 32 bits of the actual target.

| File | Change |
|---|---|
| `fetch.sv` | `req_pc` takes `pred_pc` when predicted taken (sequential path only); `BPInfo` travels with the in-flight FIFO and capture buffer |
| `if_id.sv`, `id_ex.sv` | carry `BPInfo` |
| `branch_unit.sv` | mispredict check |
| `rv32i_core.sv` | instantiate; redirect on mispredict; drive the `res_*` ports |
| `hazard_unit.sv` | flush on mispredict instead of `branch_taken` |
| telemetry | count predictions and mispredicts (the flush counter then counts mispredict flushes) |

Points to keep in mind:

* In-flight requests behind a predicted-taken address must **not** be marked stale by the prediction itself: they were
  issued before it. Which requests are sequential and which are predicted has to be decided in `fetch.sv`, which allows
  two in flight.
* After a program is reloaded, old BTB entries can point anywhere. EX catches them and the false-hit rule removes them.
* Timing is checked at 50 MHz after integration. The fallback is a lower clock.

## 10. Tests

`python3 tests/run_all.py --suite predictor` builds the predictor alone in six configurations and runs directed checks
(no duplicate tags, history holds the actual outcomes, false hits and stale types dropped, unstorable targets, learns
a loop, update latency) plus 100,000 random cycles per configuration against a C++ model.

## 11. Changes from riscVia

| riscVia | Here |
|---|---|
| Predicts at decode, `OP_B` only | Predicts from the address, branches and JAL/JALR |
| 256 BTB sets, 22-bit tags, 30-bit targets | 32 sets, 11-bit tags, 16-bit targets |
| Every update takes a new PLRU way | Reuses the way that already has the tag |
| PLRU also moves on read hits | Moves on writes only |
| History repair restores the old history | Restores old history plus the actual outcome |
| History always speculative | Non-speculative by default, speculative by parameter |
| Same-cycle forwarding from EX signals | Update registered first, forwarding optional |
| BTB written on a mispredict | Written on any taken resolve whose entry is missing or wrong |
| Tables reset by `rst_n` | Distributed RAM, only valid and PLRU bits reset |
| Counters start strongly not taken | Start weakly taken |

# Zenith Core branch predictor

**Status:** `src/design/predictor/` is the riscVia predictor with the changes listed in section 2, tested on its own.
**It is not instantiated yet**, so the CPU behaves (and times) exactly as before. Integration is still to be discussed.

## 1. Design

A two-level local direction predictor (BHT of per-PC histories, indexing a PHT of 2-bit counters) plus a 4-way BTB
with tree PLRU. It is looked up with an **address** before the instruction arrives; a BTB hit means "a branch or jump
lives here". EX checks every prediction, so a wrong, stale or aliased entry costs cycles and never correctness.

| Structure | Size | Bits |
|---|---|---|
| BHT | 256 x 8-bit history | 2048 |
| PHT | 256 x 2-bit counter | 512 |
| BTB | 32 sets x 4 ways x (valid 1 + jump 1 + tag 11 + target 16) | 3712 |
| PLRU | 32 sets x 3 | 96 |

All of it is flip-flops (about 6.4 kbit; riscVia's was about 57.6 kbit). Reset clears the BHT, PHT, PLRU and BTB
valid bits. Sizes are `PC_IDX_BIT_C`,
`HISTORY_BIT_C` and `BTB_IDX_BIT_C` in `rv32i.sv`; the four ways are fixed. Addresses are stored up to `ADDR_BIT_C`
= 18 bits, since no code exists above `RAM_END`.

## 2. What changed from riscVia

| Change | Why |
|---|---|
| Looked up by address, no opcode decode | so fetch can redirect without waiting for the instruction |
| JAL/JALR stored too, marked `uncond`, always predicted taken | jumps cost two cycles today |
| Mispredict also covers a wrong target | JALR targets change |
| A hit on a non-branch invalidates the entry | reachable now that no decode filters the lookup |
| A tag already in the set is updated in place | every write took a new way before |
| History repair shifts in the actual outcome | it restored only the old history |
| A branch that missed the BTB shifts its history at EX | it is not known to be a branch at lookup time |
| PHT trains with the stored history when there was no lookup | there is no carried history then |
| BTB index, tag and target shrunk | 136 KiB of code space |

Unchanged: speculative history, the BHT/PHT/BTB forwarding paths, PLRU (also updated on read hits), counters
starting strongly not taken, BTB written on a mispredict, what reset clears.

## 3. Behaviour

* Predicted taken = BTB hit and (entry is a jump, or the counter for this history is 2 or 3).
* `pc_addr` = the stored target when predicted taken, else `pc + 4`.
* `mispredict_out` = predicted direction differs from the actual one, or both taken with different targets.
* A hit on a conditional entry shifts the predicted outcome into the history when `predict_valid` is high.
* One BHT write port: a repair, or the late shift of a branch that missed the BTB, beats the speculative shift.
* Known limits, accuracy only: a shift that loses that port is not replayed, and wrong-path shifts are only undone
  for the entry being repaired.
* Targets or PCs at or above `0x40000` are not filtered; they are truncated, and EX catches the wrong prediction.

## 4. Interface rules for integration

| Signal | Rule |
|---|---|
| `ex_*` | describe the instruction leaving EX, for **one** cycle; all zeros for bubbles and while stalled |
| `ex_is_branch`, `ex_is_jump` | conditional branch; JAL or JALR |
| `ex_br_taken_predict`, `ex_br_target_predict` | `branch_taken` and `pc_addr` from this instruction's lookup |
| `ex_br_history`, `ex_btb_hit` | `br_history_out` and `btb_hit_out` from its lookup, zero if it was not looked up |
| `ex_br_target` | the actual target (all 32 bits) |
| `predict_valid` | the looked-up address is accepted this cycle |

## 5. Open points for integration (to be discussed)

* Which fetch requests get looked up (sequential path only, or redirect targets too).
* Carrying the prediction through `fetch.sv` (two requests in flight), `if_id.sv` and `id_ex.sv`.
* Redirect and flush on `mispredict_out`, with `ex_br_target` or `ex_pc + 4`, in `rv32i_core.sv` and
  `hazard_unit.sv`.
* Timing: the forwarding paths run from EX results to the lookup in one cycle. If 50 MHz fails, look there first;
  the fallback is a lower clock.
* Telemetry counters for predictions and mispredicts.

## 6. Tests

`python3 tests/run_all.py --suite predictor` builds the predictor alone (default and a small configuration) and runs
directed checks plus 100,000 random cycles each against a C++ model.

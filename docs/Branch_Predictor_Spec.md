# Zenith Core branch predictor

**Status:** `src/design/predictor/` is the riscVia predictor with the changes listed in section 9, tested on its own.
**It is not instantiated yet**, so the CPU behaves (and times) exactly as before. Integration is still to be discussed.

## 1. Overview

A two-level local direction predictor (a BHT of per-PC histories indexing a PHT of 2-bit counters) plus a 4-way BTB
with tree PLRU. It is looked up with an **address** before the instruction arrives; a BTB hit means "a branch or jump
lives here". EX checks every prediction, so a wrong, stale or aliased entry costs cycles and never correctness.

```
 IF:   pc ─┬─> BTB (tag match) ───────────────────> hit, jump?, target ─┐
           └─> BHT (history of this PC) ─> PHT (2-bit counter) ─────────┴─> taken? next pc = target : pc + 4

 EX:   outcome ─> misprediction unit ─> BHT / PHT / BTB updates
```

### Branch predictor parts

1. Branch History Table
2. Branch History Register
3. Pattern History Table
4. Saturating Counters
5. Branch Target Buffer
6. Branch Evaluator
7. Misprediction Unit

| Part | Where it lives |
|---|---|
| BHT and BHRs | `bht.sv` |
| PHT and saturating counters | `pht.sv` |
| BTB | `btb.sv` |
| Branch Evaluator | `branch_eval.sv` |
| Misprediction Unit | `branch_predictor.sv`, which also wires the others together |

## 2. Constants

| Name | Meaning | Value | In `rv32i.sv` |
|---|---|---|---|
| I | Number of PC Index Bits | 8 | `PC_IDX_BIT_C` |
| J | Number of PC Index Bits for the BTB | 5 | `BTB_IDX_BIT_C` |
| N | Number of History Bits per entry of BHT (I = 8) | 8 | `HISTORY_BIT_C` |
| P | Number of PHT entries (2^N) | 256 | `PHT_ENTRY_C` |
| C | Number of Bits for PHT entry for confidence | 2 | |
| W | Number of ways per set in BTB | 4 (fixed) | `BTB_WAYS_C` |
| B | Number of Entries in the BTB (W*(2^J)) | 128 | |
| S | Number of sets in the BTB (B/W => 2^J) | 32 | `BTB_SET_C` |

Addresses are stored up to `ADDR_BIT_C` = 18 bits (`$clog2(RAM_END)`), since no code exists above `RAM_END`.

## 3. Components

### 3.1 Branch History Table (Local History Predictor)

- Keeps track of the branch prediction histories, indexed by I bits of PC[9:2]
- Every entry in the BHT has N bits, with the histories of the previous 8 branch predictions pertaining to that address.
- The entries in the table utilize SIPO shifting logic, shifting an outcome in whenever there is a prediction made to
  that address.
- The newest outcome enters at the top bit.
- A lookup shifts only if it hits a conditional entry and `predict_valid` is high. A branch that missed the BTB is
  not known to be a branch at lookup time, so its actual outcome is shifted in at EX.

### 3.2 Branch History Register

- There are 2^I BHRs as there are 2^I entries in the BHT.
- BHRs comprise the entire BHT, with there being 2^I of them within the Table.
- Described as above in (3.1).

### 3.3 Pattern History Table

- Keeps track of the confidence level corresponding to the history bits corresponding to the select BHR via cascaded
  indexing.
- Contains P entries.
- Uses C bits for confidence, hence there are 4 confidence levels - 00, 01, 10, 11 from lowest to highest.
- If the MSB of the corresponding PHT entry is 1, output is branch taken. Otherwise, branch not taken.
- Employs an internal data forwarding bypass MUX to resolve read/write structural hazards when the IF stage reads a
  history pattern that the EX stage is writing to.
- If the 8-bit read history matches the active 8-bit write history from EX, the bypass intercepts the memory readout
  and forwards the newly calculated next-state confidence level directly to the prediction logic.
- The entry trained is the one indexed by the history carried with the instruction. If the branch missed the BTB,
  it is the history currently stored in the BHT for that PC.

### 3.4 Saturating Counters

- P total counters, one of each entry of the PHT.
- C bits each, saturating meaning does not wrap around after reaching 11 or going down to 00.
- Up-Down counters, direction it counts in depends on whether it branch was taken (up) or not taken (down).
- All start at strongly not taken (00). Only conditional branches train them.

### 3.5 Branch Target Buffer

- Contains B entries in total, each is 29-bit (16 for target address, 11 for PC tag bits PC[17:7], 1 for checking slot
  validity, and 1 marking a jump), arranged as an W-way set associative cache.
- Contains S sets in total, being indexed by the J PC[6:2] bits.
- Based on the set selected, uses a combination of XNOR, AND, and OR to compare with the upper tag bits [17:7] of the
  PC address to the tag bits of the BTB set and check if its a cache hit within that set. (NOTE: MUST EVALUATE IN
  SINGLE CLOCK CYCLE.)
- Based on the slot where the hit came from, index the 16 target address bits and send for branching.
- Uses PLRU cache replacement policy.
- Integrates internal write-first forwarding logic to bypass structural conflicts caused by simultaneous IF-stage
  reads and EX-stage writes to the same set and way.
- When a read-set match occurs during a write cycle, the bypass MUX routes the fresh tag, target, and valid data
  directly to the tag comparators, preventing stale-data lookups.
- A write first checks whether the set already holds the tag. If so, that way is updated in place and the PLRU bits are
  left alone, so a set never holds the same tag twice.
- An entry can be invalidated, which is done when it hits on an instruction that is not a branch or jump. An
  invalidate is forwarded like a write.
- The PLRU bits move on read hits and on allocations. The victim choice does not look at the valid bits, so an
  allocation can evict a live entry while an invalidated way is empty.

### 3.6 Branch Evaluator

- Evaluates the final branch prediction based on the confidence level of the corresponding PHT entry, and the cache
  hit/miss within the BTB.
  - If there is a miss within the BTB, assumes that the instruction is not a branch, the predictor is deactivated, and
    PC increments by 4.
  - If there is a hit within the BTB and the branch prediction is taken, agrees with BTB hit and updates PC to take
    branch prematurely.
  - If there is a hit within the BTB and the branch prediction is not taken, continues control flow as normal,
    incrementing PC by 4.
  - If the entry that hit is marked as a jump (JAL/JALR), it is always taken, whatever the PHT says.

### 3.7 Misprediction Unit

- Deals with branch mispredictions, using data from the branch unit in the EX stage (which finally verifies if the
  branch prediction was right or wrong).
- Uses branch history from the pipeline registers
- A misprediction is a predicted direction that differs from the actual one, or both taken with different targets.
- Upon a misprediction, the following is done -
  - PC updated to correct value (rolled back or jump), while IF/ID and ID/EX is flushed.
  - Index the BHT with the I bits from PC[9:2] and update the history with the old 'correct' history from the pipeline
    register, with the actual outcome shifted in.
  - Indexing using the old 'correct' history bits in the PHT and updates its confidence value (increments if branch was
    meant to be taken but predicted not taken, decrements if branch was not meant to be taken but predicted taken).
  - Updates BTB by indexing using the J bits from PC[6:2], and updates with new PC address using respective
    replacement policy.
- The PC redirect and flush happen outside the module (section 8); it only raises `mispredict_out`.

## 4. On prediction and on verification

- On prediction:
  - Update branch history (clk posedge) via shifting
  - Leave PHT untouched
  - Leave BTB untouched (only the PLRU bits move on a hit)
- On verification:
  - Overwrite branch history to old correct one (do this ONLY if it was a misprediction), with the actual outcome
    shifted in
  - Update PHT confidence value to reflect branch outcome
  - Update BTB with new address from the pipeline register (on a misprediction)

| Resolved in EX | BHT | PHT | BTB |
|---|---|---|---|
| Branch, BTB hit, predicted right | nothing (already shifted at lookup) | count | nothing |
| Branch, BTB hit, mispredicted | carried history + actual outcome | count | rewrite the entry |
| Branch, BTB miss, not taken | shift in the actual outcome | count | nothing |
| Branch, BTB miss, taken | shift in the actual outcome | count | allocate |
| Jump, mispredicted (miss or wrong target) | nothing | nothing | allocate or rewrite |
| Not a branch or jump, but BTB hit | nothing | nothing | invalidate |

The BHT has one write port: a repair, or the shift of a branch that missed the BTB, beats a lookup's shift in the same
cycle.

**Update timing:** the decisions above are made while the instruction is in EX, registered, and written into the BHT,
PHT and BTB on the next cycle. The branch outcome arrives too late in the cycle to also travel through the tables.

- `mispredict_out` is not delayed, so the redirect and its penalty are unchanged.
- The speculative history shift of a lookup is delayed by a cycle in the same way.
- The PHT and BTB forwarding paths now run from the registered write into the lookup of the cycle it is written in. A
  lookup in the same cycle as EX resolves does not see that result yet.
- The BHT has no forwarding, so looking up the same PC in two consecutive cycles (a branch to itself) sees the history
  without the first shift.

Known limits, affecting accuracy only: a shift that loses that port is not replayed, and wrong-path shifts are only
undone for the entry being repaired.

## 5. Module interface (`branch_predictor`)

| Port | Direction | Meaning |
|---|---|---|
| `clk`, `rst_n` | in | reset clears the BHT, PHT, PLRU and BTB valid bits |
| `pc` | in | address being looked up |
| `predict_valid` | in | that address is accepted this cycle, so the history may shift |
| `ex_pc` | in | address of the instruction in EX |
| `ex_is_branch`, `ex_is_jump` | in | conditional branch; JAL or JALR |
| `ex_br_taken_predict`, `ex_br_target_predict` | in | `branch_taken` and `pc_addr` from its lookup |
| `ex_br_taken_actual`, `ex_br_target` | in | actual outcome and actual target (all 32 bits) |
| `ex_br_history`, `ex_btb_hit` | in | `br_history_out` and `btb_hit_out` from its lookup |
| `branch_taken` | out | predicted taken |
| `pc_addr` | out | next PC: the target if predicted taken, else `pc + 4` |
| `is_branch_out` | out | hit on a conditional entry |
| `br_history_out` | out | history used for this lookup |
| `btb_hit_out` | out | BTB hit |
| `mispredict_out` | out | the instruction in EX was mispredicted |

Rules for driving it:

- The `ex_*` inputs describe the instruction leaving EX for **one** cycle, and are all zeros for bubbles and while
  stalled.
- An instruction that was not looked up carries zeros for its history, hit and predicted direction.

## 6. Storage

| Structure | Size | Bits |
|---|---|---|
| BHT | 256 x 8-bit history | 2048 |
| PHT | 256 x 2-bit counter | 512 |
| BTB | 32 sets x 4 ways x 29 | 3712 |
| PLRU | 32 sets x 3 | 96 |

All of it is flip-flops, about 6.4 kbit (riscVia's was about 57.6 kbit). Targets or PCs at or above `0x40000` are not
filtered; they are truncated, and EX catches the wrong prediction.

## 7. Tests

`python3 tests/run_all.py --suite predictor` builds the predictor alone, in the default and a small configuration, and
runs directed checks plus 100,000 random cycles each against a C++ model. The directed checks cover no duplicate tags,
history repair, false hits, wrong targets, a jump entry on a branch, and learning a loop.

## 8. Integration (to be updated to current design, to be discussed)

- Add branch prediction unit to if stage itself, and integrate with PC.
- Widen IF/ID and ID/EX registers to accommodate extra bits for PC[9:2] (for ID/EX only, full PC is already a field in
  IF/ID), is branch (classify if branch instruction or not), branch prediction result (for branch instructions only),
  and branch history (corresponding to the PC address for the instruction, used for flushing) + btb hit metadata.
- ID/EX already carries the full PC (`i_pc`), so no extra PC bits are needed there.
- The predicted target has to be carried too, for the wrong-target check.

| File | Change |
|---|---|
| `fetch.sv` | take `pc_addr` as the next PC; carry the prediction with each request in flight |
| `if_id.sv`, `id_ex.sv` | carry the prediction fields |
| `rv32i_core.sv` | instantiate; redirect to `ex_br_target` or `ex_pc + 4` on `mispredict_out` |
| `hazard_unit.sv` | flush on `mispredict_out` instead of `branch_taken` |
| telemetry | count predictions and mispredicts |

Points to keep in mind:

- Which fetch requests get looked up (sequential path only, or redirect targets too) is still open.
- `fetch.sv` allows two requests in flight. Those issued before a predicted-taken redirect are still on the right path
  and must not be marked stale.
- Table writes are registered (section 4) because writing and forwarding in the EX cycle did not meet 50 MHz. The
  fallback is a lower clock.

## 9. Changes from riscVia

| riscVia | Here |
|---|---|
| Looked up at decode, `OP_B` only | Looked up by address; branches and JAL/JALR |
| Mispredict on direction | Also on a wrong target |
| 256 BTB sets, 53-bit entries (30-bit target, 22-bit tag) | 32 sets, 29-bit entries (16-bit target, 11-bit tag) |
| Every write takes a new way | A tag already in the set is updated in place |
| No invalidation | False hits are invalidated |
| Tables written in the EX cycle | Written one cycle later |
| History repair restores the old history | Old history plus the actual outcome |
| Every branch shifts its history at lookup | Only BTB hits do; a miss shifts at EX |

Unchanged: speculative history, the PHT and BTB forwarding, PLRU, counter reset values and reset of the tables.
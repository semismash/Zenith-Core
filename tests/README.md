# Zenith Core tests

Run everything from the repo root (MSYS2 UCRT64 on Windows, any shell on Linux):

```
make regress                                        # every suite, builds the Verilator harness first
make regress ARGS="--suite random --seeds 200"      # only random programs, more seeds
python3 tests/run_all.py --help
```

Artifacts land in `build/test/` (git-ignored). Failing cases are always kept; each failure prints a command that
regenerates it.

## Layout

| Path | What |
|---|---|
| `run_all.py` | Entry point: builds the harness, runs the suites, prints a summary, exit code 0 only if all pass |
| `harness/test_main.cpp` | Quiet Verilator testbench. Runs a ROM image until STOP/HALT/limit and writes a result file (registers, RAM window, cycle count, telemetry). `src/rtl_sim/sim_main.cpp` is untouched |
| `harness/bp_test.cpp`, `harness/bp_tb.sv` | Branch predictor on its own: directed checks plus a random comparison with a C++ model |
| `tools/rv32.py` | RV32I encoder + reference instruction-set simulator (ISS), result-file format |
| `tools/asm.py` | Tiny label-resolving assembler used by the directed / stress programs |
| `tools/gen_directed.py` | Builds every directed and stress program (`python3 tests/tools/gen_directed.py` prints the inventory) |
| `tools/gen_random.py` | Random program generator (hazard-heavy, fault-free, forward-only control flow) |
| `tools/iss_harness.py` | Stand-in for the harness that runs the ISS (exercises the runner without Verilator) |
| `tools/test_rv32.py`, `tools/test_directed.py` | Self-tests for the Python tools |
| `golden/lint_baseline.json` | Lint warning counts (ratchet) |
| `golden/cycles.json` | Cycle-exact goldens, created with `--update-goldens` |
| `../.github/workflows/ci.yml` | GitHub Actions: pinned Verilator built from source (cached), then all suites |

## Suites

* **unit** - Python self-tests of the encoder, assembler, ISS and generators. Building the directed programs also
  checks every one of them against the ISS and against hand-computed values, so a wrong *test* is caught here.
* **predictor** - builds `src/design/predictor/` alone in six configurations (the `BP_*` localparams of `rv32i.sv`
  overridden in a copy under `build/test/predictor/`) and runs `harness/bp_test.cpp`. See
  `docs/Branch_Predictor_Spec.md`.
* **lint** - `verilator --lint-only -Wall`. Warnings are not failures by themselves: the count per warning type is
  compared with `golden/lint_baseline.json` and the suite fails only if a type gets *worse*. The first run records the
  baseline; `--update-baseline` re-records it (do this deliberately, in its own commit).
* **directed** - ~130 small programs, each compared with the ISS on x1-x31, a RAM window and the exact LED value:
  * `alu_*`: every R/I-type op x 11 operand values (including 0, -1, INT_MIN/MAX, shift amounts >= 32), LUI/AUIPC/li,
    every register as rd / rs1 / rs2 / load rd. Expected values are computed independently in Python (not by the ISS).
  * `mem_*`: byte/half/word loads and stores at every lane, neighbours untouched, +-2 KiB offsets, first/last RAM
    byte, ROM data reads, back-to-back store/load sequences.
  * `branch_*`: all six branches x 36 operand pairs, loops with every branch as back edge, branch-to-branch chains,
    +-4 KiB range. `jump_*`: JAL/JALR links, odd targets, rd == rs1, negative offsets, call/return, jump tables.
  * `hazard_*`: producer (7 kinds) x distance 0-3 x consumer (11 kinds: ALU rs1/rs2, store data/base, load base,
    three branch forms) = 308 cases; JALR with a freshly produced base; WAW and load-shadow ordering; long chains.
  * `x0_*`: writes to x0 (ALU, load, LUI, AUIPC, JAL) are never forwarded or visible.
  * `fault_*` / `illegal_*`: misaligned, ROM-store, unmapped accesses, ~20 illegal encodings, fetch faults. The
    faulting instruction must have no effect, and the instructions behind it must not run.
  * `stop_*` / `shadow_*`: ecall/ebreak semantics, and that illegal / faulting / stopping instructions in the
    *shadow of a taken branch or jump* (never architecturally executed) do nothing. `precise_*`: an older fault or
    STOP wins over a younger illegal instruction.
  A program with `known_gap` set (a documented RTL difference, e.g. imprecise fault ordering) is listed as
  `KNOWN GAP` but does not fail the run; if it starts passing the runner tells you to remove the marker.
* **stress** - nine real programs with independent oracles (Python `sorted`, `zlib.crc32`, `math.gcd`, a prime
  sieve...): bubble sort, Fibonacci (iterative and recursive), Collatz, sieve with byte stores, CRC32, memcpy +
  unaligned byte copy, 4x4 matrix multiply with a call/return multiplier, gcd. They also enable the telemetry
  counters.
* **golden** - cycle count (and, for the stress programs, the telemetry counters) of every directed and stress
  program, compared with `golden/cycles.json`. Any change in CPI shows up here as a per-program delta. A change that
  must not alter timing (RTL cleanup) has to keep this suite green; a deliberate one (branch predictor, cache) is
  reviewed and then re-recorded with `--update-goldens`, in the same commit as the RTL change. A golden entry also
  stores a hash of the program, so editing a test is reported as "program changed", not as a timing regression.
* **random** - each seed generates a program (about 450 words, fits the 8 KiB ROM), the ISS computes the expected final
  registers x1-x31 and a 256-byte RAM window, and the RTL result must match exactly.

Recording goldens the first time (on a design you trust, with a real Verilator, no filter):

```
make regress ARGS="--suite directed --suite stress --suite golden --update-goldens"
git add tests/golden/cycles.json
```

Useful options: `--filter hazard` (substring of a program name), `--keep` (keep artifacts of passing programs),
`--jobs N`, `--no-build` (reuse the last Verilator build).

## How a test program ends

Programs run from the ROM at address 0 (no BIOS) and end with `ecall`. STOP is raised only when the `ecall`
reaches write-back, so every older instruction has retired when the harness reads the registers. Fault programs end
in HALT with exactly one fault LED set; the harness result file records the LED value and the runner compares it.

## Known simplifications

* Zenith allows a halfword at byte offset 0, 1 or 2 of a word (it must not cross a word boundary); words must be
  4-aligned. The ISS and the lane tests follow that rule (`lsu.sv`), which is stricter than nothing and looser than
  the usual "naturally aligned" convention.
* The ISS does not model MMIO. Programs that touch only the telemetry enable register (`stress_*`) run the ISS with
  the first 16 KiB of the MMIO region as scratch memory. Real MMIO / UART behaviour belongs to the system tests.
* Addresses with bit 31 set are MMIO in the RTL (`rv32i::region_of`), so "unmapped" fault tests use addresses in
  0x22000-0x7FFFFFFF only.
* CSR instructions (opcode 0x73 other than ecall/ebreak) currently *stop* the core silently (the decoder treats the
  whole SYSTEM opcode as STOP). They are not tested; this changes when Zicsr is added.

## Not covered yet

The official `riscv-tests` rv32ui suite (needs a RISC-V toolchain and a custom env without CSRs), BIOS / bridge
system tests (UART protocol, MMIO), and RVFI-style retire tracing.

# Zenith Core tests

Run everything from the repo root (MSYS2 UCRT64 on Windows, any shell on Linux):

```
make regress                                        # unit + lint + random, builds the Verilator harness first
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
| `tools/rv32.py` | RV32I encoder + reference instruction-set simulator, result-file format |
| `tools/gen_random.py` | Random program generator (hazard-heavy, fault-free, forward-only control flow) |
| `tools/iss_harness.py` | Stand-in for the harness that runs the ISS (exercises the runner without Verilator) |
| `tools/test_rv32.py` | Self-tests for the Python tools |
| `golden/` | Recorded baselines (lint warning counts now; cycle-exact goldens in a later stage) |
| `directed/` | Hand-written Zenith-specific tests (added in the next stage) |

## Suites (current)

* **unit** - Python self-tests of the encoder, ISS and generator.
* **lint** - `verilator --lint-only -Wall`. Warnings are not failures by themselves: the count per warning type is
  compared with `golden/lint_baseline.json` and the suite fails only if a type gets *worse*. The first run records the
  baseline; `--update-baseline` re-records it (do this deliberately, in its own commit).
* **random** - each seed generates a program (about 450 words, fits the 8 KiB ROM), the ISS computes the expected final
  registers x1-x31 and a 256-byte RAM window, and the RTL result must match exactly.

## How a test program ends

Programs run from the ROM at address 0 (no BIOS) and end with `ecall`. STOP is raised only when the `ecall`
reaches write-back, so every older instruction has retired when the harness reads the registers. A HALT (fault or
illegal instruction) or a fault LED counts as a failure for the random suite.

## Not covered yet

Directed Zenith tests (forwarding matrix, faults, MMIO), the official `riscv-tests` rv32ui suite, BIOS/bridge system
tests, cycle-exact goldens, and the GitHub Actions workflow. See the plan in the project chat.

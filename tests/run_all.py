#!/usr/bin/env python3
"""Zenith Core test runner.

  python3 tests/run_all.py                    # unit + lint + random, builds the Verilator harness first
  python3 tests/run_all.py --suite random --seeds 200
  python3 tests/run_all.py --harness iss      # no Verilator: use the ISS stand-in (tests the runner itself)

Suites: unit (Python self-tests), predictor (branch predictor on its own, several configurations), lint (Verilator warnings ratchet), directed (hand-written Zenith tests: ALU,
memory lanes, branches, jumps, hazards, x0, faults, ecall/ebreak), stress (small real programs: sorting, CRC32,
sieve, recursion, matmul...), golden (cycle-exact + telemetry counts of every directed / stress program), random
(random programs vs the reference ISS). Exit code 0 only if everything passed.

  python3 tests/run_all.py --suite directed --filter hazard      # only cases whose name contains "hazard"
  python3 tests/run_all.py --suite golden --update-goldens        # re-record tests/golden/cycles.json (deliberately!)
Artifacts go to build/test/ (failing cases are always kept, passing ones only with --keep).
"""
import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(ROOT, "tests")
DESIGN = os.path.join(ROOT, "src", "design")
BUILD = os.path.join(ROOT, "build", "test")
sys.path.insert(0, os.path.join(TESTS, "tools"))
import gen_directed  # noqa: E402
import gen_random   # noqa: E402
import rv32         # noqa: E402

LINT_BASELINE = os.path.join(TESTS, "golden", "lint_baseline.json")
GOLDEN = os.path.join(TESTS, "golden", "cycles.json")
FAULT_LEDS = 0xE


# ------------------------------------------------------------------------------------------------ helpers
def sv_sources():
    """Packages first (same rule as the makefile / build.tcl), then every other .sv under src/design.
    Paths are relative to the repo root (commands run with cwd=ROOT), like the makefile does, so a Perl-based
    Verilator on Windows never sees C:/ paths."""
    pkgs = [os.path.join(DESIGN, "rv32i.sv"), os.path.join(DESIGN, "uart.sv")]
    found = []
    for d, _, files in os.walk(DESIGN):
        found += [os.path.join(d, f) for f in files if f.endswith(".sv")]
    srcs = pkgs + sorted(f for f in found if f not in pkgs)
    return [rel(f) for f in srcs]


def rel(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def wrap_for_windows(cmd):
    """On Windows (MSYS2) tools like `verilator` are Perl/shell scripts, which CreateProcess cannot start
    directly, and shutil.which() does not even find them (no .exe extension): run anything that is not a
    known .exe through sh."""
    if os.name != "nt":
        return cmd
    exe = shutil.which(cmd[0])
    if exe is not None and exe.lower().endswith((".exe", ".com", ".bat", ".cmd")):
        return cmd
    sh_path = shutil.which("sh") or next((p for p in ("C:/msys64/usr/bin/sh.exe", "C:/msys64/bin/sh.exe")
                                          if os.path.exists(p)), None)
    if sh_path is None:
        return cmd
    return [sh_path, "-c", " ".join(shlex.quote(c) for c in cmd)]


def sh(cmd, cwd=None, timeout=None):
    p = subprocess.run(wrap_for_windows(cmd), cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                       timeout=timeout)
    return p.returncode, p.stdout


class Results:
    def __init__(self):
        self.rows = []

    def add(self, suite, name, ok, detail=""):
        self.rows.append((suite, name, ok, detail))
        if not ok:
            print(f"  FAIL [{suite}] {name}\n{detail}")

    def summary(self):
        suites = {}
        for s, _, ok, _ in self.rows:
            p, t = suites.get(s, (0, 0))
            suites[s] = (p + ok, t + 1)
        print("\n==================== SUMMARY ====================")
        for s, (p, t) in suites.items():
            print(f"  {s:<10} {p}/{t} passed" + ("" if p == t else "   <-- FAILURES"))
        bad = sum(1 for r in self.rows if not r[2])
        print("  RESULT:", "PASS" if bad == 0 else f"FAIL ({bad} failing)")
        return bad == 0


# ----------------------------------------------------------------------------------------------- harness
def harness_command(args):
    """Returns the argv prefix that runs one harness invocation (builds Verilator unless told otherwise)."""
    h = args.harness or os.environ.get("ZENITH_HARNESS")
    if h == "iss":
        return [sys.executable, os.path.join(TESTS, "tools", "iss_harness.py")]
    if h:
        return shlex.split(h)
    obj = os.path.join(BUILD, "obj")
    exe = os.path.join(obj, "Vtop.exe" if os.name == "nt" or os.path.exists(os.path.join(obj, "Vtop.exe")) else "Vtop")
    if not args.no_build:
        print("[build] Verilator harness (log: build/test/build.log)")
        os.makedirs(obj, exist_ok=True)
        cmd = [args.verilator, "--cc", "--exe", "--build", "-j", str(args.jobs), "-Wall", "-Wno-fatal",
               "--trace", "--public-flat-rw", f"-I{rel(DESIGN)}", "--Mdir", rel(obj), "-CFLAGS", "-O2", "-LDFLAGS", "-O2",
               *sv_sources(), rel(os.path.join(TESTS, "harness", "test_main.cpp")), "--top-module", "top"]
        t0 = time.time()
        rc, out = sh(cmd, cwd=ROOT)
        with open(os.path.join(BUILD, "build.log"), "w") as f:
            f.write(out)
        if rc != 0:
            print("\n".join(out.splitlines()[-40:]))
            sys.exit("[build] FAILED")
        print(f"[build] done in {time.time() - t0:.0f}s")
    if not os.path.exists(exe):
        sys.exit(f"[build] harness executable not found: {exe} (run without --no-build)")
    return [exe]


# ------------------------------------------------------------------------------------------------ suites
def suite_unit(res, args):
    print("[unit] Python self-tests")
    for t in ("test_rv32.py", "test_directed.py"):
        rc, out = sh([sys.executable, os.path.join(TESTS, "tools", t)], timeout=600)
        res.add("unit", t, rc == 0, "\n".join(out.splitlines()[-20:]) if rc else "")


# --------------------------------------------------------------------------------------------- predictor
# NEW: the branch predictor is tested on its own, in several configurations (package localparams overridden)
BP_CONFIGS = {
    "default":  {},
    "fwd":      {"BP_FWD": 1},
    "spec":     {"BP_SPEC_HIST": 1},
    "spec_fwd": {"BP_FWD": 1, "BP_SPEC_HIST": 1},
    "small":    {"BP_BHT_IDX_BITS": 3, "BP_HIST_BITS": 4, "BP_BTB_SETS_LOG2": 1, "BP_BTB_WAYS": 2},
    "wide":     {"BP_HIST_BITS": 6, "BP_BTB_SETS_LOG2": 2, "BP_BTB_WAYS": 8},
}
BP_MACROS = ("BP_BHT_IDX_BITS", "BP_HIST_BITS", "BP_BTB_SETS_LOG2", "BP_BTB_WAYS", "BP_FWD", "BP_SPEC_HIST")


def suite_predictor(res, args):
    print(f"[predictor] {len(BP_CONFIGS)} configurations")
    with open(os.path.join(DESIGN, "rv32i.sv"), encoding="utf-8") as f:
        package = f.read()
    sources = sorted(os.path.join(DESIGN, "predictor", n) for n in os.listdir(os.path.join(DESIGN, "predictor"))
                     if n.endswith(".sv"))
    for name, overrides in BP_CONFIGS.items():
        d = os.path.join(BUILD, "predictor", name)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
        text, values = package, {}
        for key in BP_MACROS:
            pattern = rf"(localparam\s+(?:bit\s+)?{key}\s*=\s*)(\d+'b[01]+|\d+)"
            m = re.search(pattern, text)
            if not m:
                res.add("predictor", name, False, f"      {key} not found in rv32i.sv")
                return
            values[key] = overrides.get(key, int(m.group(2).split("b")[-1], 2 if "b" in m.group(2) else 10))
            text = re.sub(pattern, lambda mm: mm.group(1) + str(values[key]), text, count=1)
        with open(os.path.join(d, "rv32i.sv"), "w", encoding="utf-8") as f:
            f.write(text)
        obj = os.path.join(d, "obj")
        cmd = [args.verilator, "--cc", "--exe", "--build", "-j", str(args.jobs), "-Wno-fatal", "--Mdir", rel(obj),
               "--top-module", "bp_tb", "-CFLAGS", " ".join(f"-D{k}={v}" for k, v in values.items()),
               rel(os.path.join(d, "rv32i.sv")), *[rel(s) for s in sources],
               rel(os.path.join(TESTS, "harness", "bp_tb.sv")), rel(os.path.join(TESTS, "harness", "bp_test.cpp"))]
        rc, out = sh(cmd, cwd=ROOT)
        with open(os.path.join(d, "build.log"), "w") as f:
            f.write(out)
        if rc != 0:
            res.add("predictor", name, False, "\n".join(out.splitlines()[-20:]))
            continue
        exe = os.path.join(obj, "Vbp_tb.exe" if os.path.exists(os.path.join(obj, "Vbp_tb.exe")) else "Vbp_tb")
        rc, out = sh([exe], cwd=d, timeout=300)
        res.add("predictor", name, rc == 0, "\n".join(out.splitlines()[-20:]) if rc else "")


def suite_lint(res, args):
    print("[lint] verilator --lint-only -Wall")
    rc, out = sh([args.verilator, "--lint-only", "-Wall", "-Wno-fatal", f"-I{rel(DESIGN)}", *sv_sources(),
                  "--top-module", "top"], cwd=ROOT)
    os.makedirs(BUILD, exist_ok=True)
    with open(os.path.join(BUILD, "lint.log"), "w") as f:
        f.write(out)
    errors = [l for l in out.splitlines() if l.startswith("%Error")]
    # Verilator exits non-zero for errors or when it can't be launched (e.g. not on PATH).
    # Without this check, "no output" would be read as "zero warnings".
    if rc != 0 and not errors:
        res.add("lint", "verilator ran", False,
                f"verilator exited {rc} with no %Error lines (not on PATH?). Run from the MSYS2 UCRT64 shell.\n"
                + out.strip()[-300:])
        return
    counts = {}
    for l in out.splitlines():
        m = re.match(r"%Warning-([A-Z0-9_]+):", l)
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    if errors:
        res.add("lint", "no errors", False, "\n".join(errors[:10]))
        return
    if not counts and not any(l.startswith("%Warning") for l in out.splitlines()) and args.update_baseline:
        res.add("lint", "refusing to write an empty baseline", False,
                "verilator reported no warnings at all; that is almost certainly a tool problem. See build/test/lint.log")
        return
    if args.update_baseline or not os.path.exists(LINT_BASELINE):
        os.makedirs(os.path.dirname(LINT_BASELINE), exist_ok=True)
        with open(LINT_BASELINE, "w") as f:
            json.dump(dict(sorted(counts.items())), f, indent=2)
            f.write("\n")
        print(f"[lint] baseline written: {sum(counts.values())} warnings in {len(counts)} categories")
        res.add("lint", "baseline recorded", True)
        return
    with open(LINT_BASELINE) as f:
        base = json.load(f)
    worse = {k: (base.get(k, 0), v) for k, v in counts.items() if v > base.get(k, 0)}
    detail = "\n".join(f"    {k}: {b} -> {n}" for k, (b, n) in sorted(worse.items()))
    res.add("lint", "no new warnings vs baseline", not worse, detail + "\n    see build/test/lint.log")
    better = {k: (base[k], counts.get(k, 0)) for k in base if counts.get(k, 0) < base[k]}
    if better:
        print("[lint] warnings went down (run with --update-baseline to lock it in):",
              ", ".join(f"{k} {b}->{n}" for k, (b, n) in better.items()))


def compare(expected, actual, want_led=rv32.LED_STOP):
    """-> list of mismatch strings (empty = pass). The LED value must match exactly (1 = clean STOP)."""
    es, er, em = rv32.parse_result(expected)
    as_, ar, am = rv32.parse_result(actual)
    bad = []
    want_status = "stop" if want_led == rv32.LED_STOP else "halt"
    got_led = int(as_.get("led", "0"), 0)
    if as_.get("status") != want_status:
        bad.append(f"status is {as_.get('status')!r}, expected {want_status!r} (led={as_.get('led')})")
    if got_led != want_led:
        bad.append(f"LED {got_led:#x}, expected {want_led:#x}")
    for i in range(1, 32):
        if er.get(i) != ar.get(i):
            bad.append(f"x{i}: expected {er.get(i):#010x}, RTL {ar.get(i, 0):#010x}" if i in ar else f"x{i} missing")
    for a in sorted(em):
        if em[a] != am.get(a):
            bad.append(f"mem[{a:#010x}]: expected {em[a]:#010x}, RTL {am.get(a, 0):#010x}" if a in am
                       else f"mem[{a:#010x}] missing")
    return bad


def run_random_case(seed, args, hcmd):
    d = os.path.join(BUILD, "random", f"seed_{seed}")
    shutil.rmtree(d, ignore_errors=True)
    status, _, _ = gen_random.write_case(seed, args.blocks, d)
    if status != "stop":
        return seed, False, f"generator produced an unsound program (ISS: {status}); this is a test bug", d
    cmd = hcmd + [f"+ROM_HEX={os.path.join(d, 'prog.hex')}", f"+RESULT={os.path.join(d, 'actual.txt')}",
                  "+MAX_CYCLES=50000", f"+DUMP_WORDS={gen_random.WIN_WORDS}"]
    try:
        rc, out = sh(cmd, cwd=d, timeout=120)
    except subprocess.TimeoutExpired:
        return seed, False, "harness timed out", d
    if not os.path.exists(os.path.join(d, "actual.txt")):
        return seed, False, f"no result file (exit {rc}): {out.strip()[-300:]}", d
    with open(os.path.join(d, "expected.txt")) as f:
        exp = f.read()
    with open(os.path.join(d, "actual.txt")) as f:
        act = f.read()
    bad = compare(exp, act)
    if bad:
        return seed, False, "\n".join("      " + b for b in bad[:8]) + (f"\n      ... {len(bad) - 8} more" if len(bad) > 8 else ""), d
    return seed, True, "", d


def suite_random(res, args, hcmd):
    seeds = range(args.first_seed, args.first_seed + args.seeds)
    print(f"[random] {len(seeds)} seeds from {args.first_seed}, {args.blocks} blocks each")
    with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for seed, ok, detail, d in ex.map(lambda s: run_random_case(s, args, hcmd), seeds):
            res.add("random", f"seed {seed}", ok,
                    f"{detail}\n      reproduce: python3 tests/tools/gen_random.py --seed {seed} --blocks {args.blocks} --out {d}"
                    if not ok else "")
            if ok and not args.keep:
                shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------------- directed / stress / golden
RUNS = {}          # case name -> parsed scalars of its RTL run (shared with the golden suite within one invocation)


def case_hash(case):
    return hashlib.sha1(b"".join(w.to_bytes(4, "little") for w in case.words)).hexdigest()[:12]


def expected_text(case):
    iss = case.iss
    mem = [iss.ram_word(rv32.RAM_BASE + 4 * i) for i in range(case.dump)]
    status = "stop" if iss.status == "stop" else "halt"
    return rv32.format_result(status, iss.regs, mem, rv32.RAM_BASE, {"led": f"{iss.led():#x}"})


def run_case(case, tag, hcmd):
    """Runs one case on the RTL harness. -> (ok_to_compare, actual_text_or_error, dir)"""
    d = os.path.join(BUILD, tag, case.name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
    rv32.write_hex(os.path.join(d, "prog.hex"), case.words)
    with open(os.path.join(d, "expected.txt"), "w") as f:
        f.write(expected_text(case))
    cmd = hcmd + [f"+ROM_HEX={os.path.join(d, 'prog.hex')}", f"+RESULT={os.path.join(d, 'actual.txt')}",
                  f"+MAX_CYCLES={case.max_cycles}", f"+DUMP_WORDS={case.dump}"]
    try:
        rc, out = sh(cmd, cwd=d, timeout=300)
    except subprocess.TimeoutExpired:
        return False, "harness timed out", d
    if not os.path.exists(os.path.join(d, "actual.txt")):
        return False, f"no result file (exit {rc}): {out.strip()[-300:]}", d
    with open(os.path.join(d, "actual.txt")) as f:
        return True, f.read(), d


def select(cases, groups, flt):
    return [c for c in cases if c.group in groups and (not flt or flt in c.name)]


def suite_cases(res, args, hcmd, suite, cases):
    print(f"[{suite}] {len(cases)} programs")

    def one(c):
        ok, text, d = run_case(c, suite, hcmd)
        if not ok:
            return c, False, text, d
        RUNS[c.name] = rv32.parse_result(text)[0]
        bad = compare(expected_text(c), text, c.led)
        detail = "\n".join("      " + b for b in bad[:8]) + (f"\n      ... {len(bad) - 8} more" if len(bad) > 8 else "")
        return c, not bad, detail, d

    with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for c, ok, detail, d in ex.map(one, cases):
            if c.known_gap:
                if ok:
                    print(f"  NOTE [{suite}] {c.name} now passes: remove its known_gap")
                else:
                    print(f"  KNOWN GAP [{suite}] {c.name}: {c.known_gap}")
                res.add(suite, c.name, True)
                continue
            note = f"\n      note: {c.note}" if c.note and not ok else ""
            res.add(suite, c.name, ok, f"{detail}{note}\n      files: {rel(d)}" if not ok else "")
            if ok and not args.keep:
                shutil.rmtree(d, ignore_errors=True)


GOLDEN_KEYS = ("cycles", "tele_instr", "tele_stall", "tele_luse", "tele_flush")


def suite_golden(res, args, hcmd, cases):
    path = args.golden_file or (os.path.join(BUILD, "golden_iss.json") if args.harness == "iss" else GOLDEN)
    todo = [c for c in cases if c.name not in RUNS]
    if todo:
        print(f"[golden] running {len(todo)} programs that no earlier suite ran")
        with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
            for c, (ok, text, d) in zip(todo, ex.map(lambda c: run_case(c, "golden", hcmd), todo)):
                if ok:
                    RUNS[c.name] = rv32.parse_result(text)[0]
                    shutil.rmtree(d, ignore_errors=True)
                else:
                    res.add("golden", c.name, False, f"      {text}")
    new = {}
    for c in cases:
        r = RUNS.get(c.name)
        if r is None:
            continue
        entry = {"hash": case_hash(c), "cycles": int(r["cycles"])}
        if c.mmio:
            entry.update({k: int(r[k]) for k in GOLDEN_KEYS[1:]})
            if entry["tele_instr"] == 0 and args.harness != "iss":
                res.add("golden", c.name, False, "      telemetry counters stayed 0 (enable write did not take effect?)")
        new[c.name] = entry
    if args.update_goldens:
        if args.filter or any(not r[2] for r in res.rows):
            print("[golden] NOT updated: needs an unfiltered run in which every other suite passed")
            res.add("golden", "update", False, "      refusing to record goldens from a filtered or failing run")
            return
        old = {}
        if os.path.exists(path):
            with open(path) as f:
                old = json.load(f).get("cases", {})
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"_note": "cycle-exact goldens, written by tests/run_all.py --update-goldens (see tests/README.md)",
                       "cases": dict(sorted(new.items()))}, f, indent=1)
            f.write("\n")
        changed = [n for n in new if old.get(n, {}).get("cycles") != new[n]["cycles"]]
        tot_o = sum(v["cycles"] for v in old.values())
        tot_n = sum(v["cycles"] for v in new.values())
        print(f"[golden] wrote {rel(path)}: {len(new)} programs, {len(changed)} changed, total cycles {tot_o} -> {tot_n}")
        res.add("golden", "recorded", True)
        return
    if not os.path.exists(path):
        res.add("golden", "golden file", False,
                f"      {rel(path)} does not exist yet: run  python3 tests/run_all.py --suite golden --update-goldens"
                " once on a known-good design and commit the file")
        return
    with open(path) as f:
        gold = json.load(f)["cases"]
    n_bad = 0
    for name, got in new.items():
        want = gold.get(name)
        if want is None:
            res.add("golden", name, False, "      no golden recorded for this program (new test? run --update-goldens)")
            n_bad += 1
        elif want["hash"] != got["hash"]:
            res.add("golden", name, False, "      the PROGRAM changed since the golden was recorded (test edit?): "
                    "re-record with --update-goldens in its own commit")
            n_bad += 1
        else:
            diffs = [f"{k}: {want[k]} -> {got[k]} ({got[k] - want[k]:+d})" for k in GOLDEN_KEYS
                     if k in want and want[k] != got.get(k)]
            if diffs:
                res.add("golden", name, False, "      " + "\n      ".join(diffs))
                n_bad += 1
    gone = sorted(set(gold) - set(new)) if not args.filter else []
    if gone:
        print(f"[golden] note: {len(gone)} recorded programs no longer exist: {', '.join(gone[:5])}")
    if n_bad == 0:
        res.add("golden", f"{len(new)} programs cycle-exact", True)
    else:
        print(f"[golden] {n_bad} of {len(new)} programs differ. If the change is intended (e.g. the branch predictor),"
              " review the deltas above, then re-record with --update-goldens in the same commit.")


# ---------------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", action="append", choices=["unit", "predictor", "lint", "directed", "stress", "golden", "random"],
                    help="repeatable; default: all")
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--first-seed", type=int, default=0)
    ap.add_argument("--blocks", type=int, default=300)
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2)))
    ap.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    ap.add_argument("--harness", help="'iss' or a command to use instead of building the Verilator harness")
    ap.add_argument("--no-build", action="store_true", help="reuse build/test/obj from an earlier run")
    ap.add_argument("--update-baseline", action="store_true", help="rewrite tests/golden/lint_baseline.json")
    ap.add_argument("--filter", help="only run directed/stress/golden programs whose name contains this text")
    ap.add_argument("--update-goldens", action="store_true", help="re-record tests/golden/cycles.json")
    ap.add_argument("--golden-file", help="golden file to use instead of tests/golden/cycles.json")
    ap.add_argument("--keep", action="store_true", help="keep artifacts of passing cases too")
    args = ap.parse_args()
    suites = args.suite or ["unit", "predictor", "lint", "directed", "stress", "golden", "random"]

    os.makedirs(BUILD, exist_ok=True)
    res = Results()
    if "unit" in suites:
        suite_unit(res, args)
    if "predictor" in suites and args.harness != "iss":
        suite_predictor(res, args)
    if "lint" in suites:
        suite_lint(res, args)
    needs_rtl = {"directed", "stress", "golden", "random"} & set(suites)
    hcmd = harness_command(args) if needs_rtl else None
    if needs_rtl - {"random"}:
        cases = gen_directed.build_all()
        for c in cases:
            c.iss = gen_directed.check_case(c)
        flt = args.filter
        if "directed" in suites:
            suite_cases(res, args, hcmd, "directed", select(cases, {"alu", "mem", "branch", "jump", "hazard", "x0", "fault", "stop"}, flt))
        if "stress" in suites:
            suite_cases(res, args, hcmd, "stress", select(cases, {"stress"}, flt))
        if "golden" in suites:
            suite_golden(res, args, hcmd, select(cases, {"alu", "mem", "branch", "jump", "hazard", "x0", "fault", "stop", "stress"}, flt))
    if "random" in suites:
        suite_random(res, args, hcmd)
    sys.exit(0 if res.summary() else 1)


if __name__ == "__main__":
    main()

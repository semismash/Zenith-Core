#!/usr/bin/env python3
"""Zenith Core test runner.

  python3 tests/run_all.py                    # unit + lint + random, builds the Verilator harness first
  python3 tests/run_all.py --suite random --seeds 200
  python3 tests/run_all.py --harness iss      # no Verilator: use the ISS stand-in (tests the runner itself)

Suites: unit (Python self-tests), lint (Verilator warnings ratchet), random (random programs vs the reference ISS).
More suites (directed, isa, golden, system) are added in later stages. Exit code 0 only if everything passed.
Artifacts go to build/test/ (failing cases are always kept, passing ones only with --keep).
"""
import argparse
import concurrent.futures as cf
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
import gen_random   # noqa: E402
import rv32         # noqa: E402

LINT_BASELINE = os.path.join(TESTS, "golden", "lint_baseline.json")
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
    rc, out = sh([sys.executable, os.path.join(TESTS, "tools", "test_rv32.py")], timeout=300)
    res.add("unit", "test_rv32.py", rc == 0, "\n".join(out.splitlines()[-20:]) if rc else "")


def suite_lint(res, args):
    print("[lint] verilator --lint-only -Wall")
    rc, out = sh([args.verilator, "--lint-only", "-Wall", "-Wno-fatal", f"-I{rel(DESIGN)}", *sv_sources(),
                  "--top-module", "top"], cwd=ROOT)
    os.makedirs(BUILD, exist_ok=True)
    with open(os.path.join(BUILD, "lint.log"), "w") as f:
        f.write(out)
    errors = [l for l in out.splitlines() if l.startswith("%Error")]
    counts = {}
    for l in out.splitlines():
        m = re.match(r"%Warning-([A-Z0-9_]+):", l)
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    if errors:
        res.add("lint", "no errors", False, "\n".join(errors[:10]))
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


def compare(expected, actual):
    """-> list of mismatch strings (empty = pass)."""
    es, er, em = rv32.parse_result(expected)
    as_, ar, am = rv32.parse_result(actual)
    bad = []
    if as_.get("status") != "stop":
        bad.append(f"status is {as_.get('status')!r}, expected 'stop' (led={as_.get('led')})")
    elif int(as_.get("led", "0"), 0) & FAULT_LEDS:
        bad.append(f"fault LED set: {as_.get('led')}")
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


# ---------------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", action="append", choices=["unit", "lint", "random"], help="repeatable; default: all")
    ap.add_argument("--seeds", type=int, default=50)
    ap.add_argument("--first-seed", type=int, default=0)
    ap.add_argument("--blocks", type=int, default=300)
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2)))
    ap.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    ap.add_argument("--harness", help="'iss' or a command to use instead of building the Verilator harness")
    ap.add_argument("--no-build", action="store_true", help="reuse build/test/obj from an earlier run")
    ap.add_argument("--update-baseline", action="store_true", help="rewrite tests/golden/lint_baseline.json")
    ap.add_argument("--keep", action="store_true", help="keep artifacts of passing cases too")
    args = ap.parse_args()
    suites = args.suite or ["unit", "lint", "random"]

    os.makedirs(BUILD, exist_ok=True)
    res = Results()
    if "unit" in suites:
        suite_unit(res, args)
    if "lint" in suites:
        suite_lint(res, args)
    if "random" in suites:
        suite_random(res, args, harness_command(args))
    sys.exit(0 if res.summary() else 1)


if __name__ == "__main__":
    main()

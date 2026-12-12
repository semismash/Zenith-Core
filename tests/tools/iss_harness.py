#!/usr/bin/env python3
"""Stand-in for the Verilator harness: runs the reference ISS and writes the same result file.

It exists to exercise the runner and the comparison code on machines without Verilator (it compares the ISS
with itself, so it proves nothing about the RTL). Same plusargs as the real harness; +INJECT_BUG flips one
register in the output so the runner's failure path can be tested.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rv32 as R   # noqa: E402


def main():
    args = {}
    for a in sys.argv[1:]:
        if a.startswith("+"):
            k, _, v = a[1:].partition("=")
            args[k] = v
    words = R.read_hex(args["ROM_HEX"])
    iss = R.Iss(words, mmio_sink=True)
    status = iss.run(int(args.get("MAX_CYCLES", "1000000")))
    base = int(args.get("DUMP_BASE", "0x2000"), 0)
    n = int(args.get("DUMP_WORDS", "64"))
    regs = list(iss.regs)
    if "INJECT_BUG" in args:
        regs[5] ^= 1
    text = R.format_result("stop" if status == "stop" else "halt", regs,
                           [iss.ram_word(base + 4 * i) for i in range(n)], base,
                           {"led": f"{iss.led():#x}", "cycles": iss.retired,
                                                    "tele_instr": iss.retired, "tele_stall": 0, "tele_luse": 0,
                                                    "tele_flush": 0})
    with open(args["RESULT"], "w") as f:
        f.write(text)
    return 0 if status == "stop" else 1


if __name__ == "__main__":
    sys.exit(main())

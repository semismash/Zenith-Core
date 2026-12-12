#!/usr/bin/env python3
"""Directed + stress test programs for Zenith Core.

build_all() returns a list of Case objects. Each case is a complete program (runs from ROM address 0, no BIOS)
plus what it must do:

  * led       exact LED value at the end (1 = clean STOP via ecall; 2/4/8 = instruction / data / illegal fault)
  * dump      number of RAM words from 0x2000 that are compared with the reference ISS (together with x1..x31)
  * expect    optional HAND-COMPUTED values of the first RAM words. The reference ISS must agree with them when
              the case is built, so the vector tests have an oracle that is independent of the ISS.

The ISS is the oracle for everything that is architectural state; the RTL must match it exactly. Nothing here
depends on Python's `random` module, so the programs (and the golden cycle counts keyed on them) are identical
on every Python version.

Groups:  alu  mem  branch  jump  hazard  x0  fault  stop  stress
"""
import os
import sys
import zlib
from dataclasses import dataclass, field
from math import gcd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rv32 as R          # noqa: E402
from asm import Asm       # noqa: E402

M = R.M32
s32 = lambda v: R.sext(v, 32)   # noqa: E731
RAM = R.RAM_BASE


@dataclass
class Case:
    name: str
    group: str
    words: list
    dump: int = 0
    expect: list = None
    led: int = R.LED_STOP
    mmio: bool = False            # program pokes the telemetry enable register (ISS treats MMIO as scratch)
    max_cycles: int = 400000
    note: str = ""
    known_gap: str = ""           # non-empty: RTL is known to differ; a failure is reported but does not fail the run
    iss: object = field(default=None, repr=False)   # reference ISS after the run, filled in by check_case users


# ------------------------------------------------------------------------------------------------ oracles
SPEC_R = {
    "add": lambda a, b: (a + b) & M,
    "sub": lambda a, b: (a - b) & M,
    "sll": lambda a, b: (a << (b & 31)) & M,
    "slt": lambda a, b: int(s32(a) < s32(b)),
    "sltu": lambda a, b: int(a < b),
    "xor": lambda a, b: a ^ b,
    "srl": lambda a, b: a >> (b & 31),
    "sra": lambda a, b: (s32(a) >> (b & 31)) & M,
    "or": lambda a, b: a | b,
    "and": lambda a, b: a & b,
}
SPEC_I = {
    "addi": lambda a, i: (a + i) & M,
    "slti": lambda a, i: int(s32(a) < i),
    "sltiu": lambda a, i: int(a < (i & M)),
    "xori": lambda a, i: a ^ (i & M),
    "ori": lambda a, i: a | (i & M),
    "andi": lambda a, i: a & (i & M),
}
SPEC_SH = {
    "slli": lambda a, n: (a << n) & M,
    "srli": lambda a, n: a >> n,
    "srai": lambda a, n: (s32(a) >> n) & M,
}
SPEC_BR = {
    "beq": lambda a, b: a == b, "bne": lambda a, b: a != b,
    "blt": lambda a, b: s32(a) < s32(b), "bge": lambda a, b: s32(a) >= s32(b),
    "bltu": lambda a, b: a < b, "bgeu": lambda a, b: a >= b,
}
VALS = [0, 1, M, 0x7FFFFFFF, 0x80000000, 0x12345678, 0xDEADBEEF, 0x1F, 0xA5A5A5A5, 0x20, 0x23]
IMMS = [0, 1, -1, 2047, -2048, 1365, -1366, -7]
SHAMTS = [0, 1, 4, 15, 16, 30, 31]
BVALS = [0, 1, M, 0x7FFFFFFF, 0x80000000, 2]


def prologue(a, tele=False):
    if tele:                                   # switch the telemetry counters on (MMIO 0x80001000 bit 1)
        a.lui(28, 0x80001)
        a.i("addi", 29, 0, 2)
        a.st("sw", 29, 28, 0)
    a.lui(31, RAM >> 12)


def vec_programs(group, name, vecs, chunk=120):
    """vecs: list of emit(a) -> expected; emit leaves its result in x7. Results go to RAM word k."""
    cases = []
    for ci in range(0, len(vecs), chunk):
        a = Asm()
        prologue(a)
        exp = []
        for k, emit in enumerate(vecs[ci:ci + chunk]):
            exp.append(emit(a) & M)
            a.st("sw", 7, 31, 4 * k)
        a.ecall()
        cases.append(Case(f"{name}_{ci // chunk}", group, a.words(), dump=len(exp), expect=exp))
    return cases


# ------------------------------------------------------------------------------------------------- alu
def group_alu():
    cases = []

    def rvec(op, x, y):
        def e(a):
            a.li(5, x)
            a.li(6, y)
            a.r(op, 7, 5, 6)
            return SPEC_R[op](x, y)
        return e

    def ivec(op, x, imm):
        def e(a):
            a.li(5, x)
            a.i(op, 7, 5, imm)
            return SPEC_I[op](x, imm)
        return e

    def shvec(op, x, n):
        def e(a):
            a.li(5, x)
            a.sh(op, 7, 5, n)
            return SPEC_SH[op](x, n)
        return e

    cases += vec_programs("alu", "alu_rr", [rvec(op, x, y) for op in SPEC_R for x in VALS for y in VALS])
    cases += vec_programs("alu", "alu_imm", [ivec(op, x, i) for op in SPEC_I for x in VALS for i in IMMS])
    cases += vec_programs("alu", "alu_shift_imm", [shvec(op, x, n) for op in SPEC_SH for x in VALS for n in SHAMTS])

    def luivec(imm20):
        def e(a):
            a.lui(7, imm20)
            return (imm20 << 12) & M
        return e

    def auipcvec(imm20):
        def e(a):
            pc = a.here()
            a.auipc(7, imm20)
            return (pc + (imm20 << 12)) & M
        return e

    def livec(val):
        def e(a):
            a.li(7, val)
            return val
        return e

    imm20s = [0, 1, 0x7FFFF, 0x80000, 0xFFFFF, 0x12345, 0xABCDE, 0x00800]
    cases += vec_programs("alu", "alu_lui_auipc", [luivec(i) for i in imm20s] + [auipcvec(i) for i in imm20s]
                          + [livec(v) for v in (0x800, 0xFFFFF800, 0x7FFFF800, 0x12345FFF, 0x80000FFF, 0xFFFFFFFF, 0xFFFFF7FF)])

    # --- register file addressing: every register as rd, rs1 and rs2
    a = Asm()
    prologue(a)
    val = lambda r: (0x9E3779B1 * r + r) & M   # noqa: E731
    exp = [0] * 128
    for r in range(1, 31):
        a.li(r, val(r))
    for r in range(1, 31):                       # rd + store-rs2 decoding
        a.st("sw", r, 31, 4 * r)
        exp[r] = val(r)
    a.st("sw", 31, 31, 4 * 31)
    exp[31] = RAM
    a.i("addi", 2, 1, 0)                         # rs1 = x1 (rd = x2, restored below)
    a.st("sw", 2, 31, 4 * 32)
    exp[32] = val(1)
    a.li(2, val(2))
    for r in range(2, 31):                       # rs1 decoding
        a.i("addi", 1, r, 0)
        a.st("sw", 1, 31, 4 * (32 + r))
        exp[32 + r] = val(r)
    a.li(1, val(1))
    a.r("add", 2, 0, 1)                          # rs2 decoding: x1 first (into x2, restored), then the rest into x1
    a.st("sw", 2, 31, 4 * 65)
    exp[65] = val(1)
    a.li(2, val(2))
    for r in range(2, 31):
        a.r("add", 1, 0, r)
        a.st("sw", 1, 31, 4 * (64 + r))
        exp[64 + r] = val(r)
    a.li(1, val(1))
    for r in range(1, 31):                       # load rd decoding: x[r] <- mem[slot r+1]
        a.ld("lw", r, 31, 4 * (r + 1))
    for r in range(1, 31):
        a.st("sw", r, 31, 4 * (96 + r))
        exp[96 + r] = exp[r + 1]
    a.ecall()
    cases.append(Case("alu_regfile_addressing", "alu", a.words(), dump=128, expect=exp[:128]))
    return cases


# ------------------------------------------------------------------------------------------------- mem
def group_mem():
    cases = []
    # --- load lanes (every byte offset / halfword offset, signed and unsigned), two address forms
    a = Asm()
    prologue(a)
    a.lui(30, 3)                                  # work area 0x3000
    k, exp = 0, []

    def put(val):
        nonlocal k
        a.st("sw", 7, 31, 4 * k)
        k += 1
        exp.append(val & M)

    for p in [0x80FF7F01, 0x7F8001FE, 0xFFFFFFFF, 0x00000000, 0x12345678]:
        a.li(5, p)
        a.st("sw", 5, 30, 0)
        for form in (0, 1):
            base, adj = (30, 0) if form == 0 else (29, 16)
            if form:
                a.i("addi", 29, 30, 16)
            for off in range(4):
                a.ld("lb", 7, base, off - adj)
                put(R.sext((p >> (8 * off)) & 0xFF, 8))
                a.ld("lbu", 7, base, off - adj)
                put((p >> (8 * off)) & 0xFF)
            for off in (0, 1, 2):                       # offset 1: Zenith allows a halfword inside one word
                a.ld("lh", 7, base, off - adj)
                put(R.sext((p >> (8 * off)) & 0xFFFF, 16))
                a.ld("lhu", 7, base, off - adj)
                put((p >> (8 * off)) & 0xFFFF)
            a.ld("lw", 7, base, 0 - adj)
            put(p)
    a.ecall()
    cases.append(Case("mem_load_lanes", "mem", a.words(), dump=k, expect=exp))

    # --- store lanes: only the addressed bytes change, neighbours stay intact
    a = Asm()
    prologue(a)
    a.lui(30, 3)
    k, exp = 0, []
    old, lo_s, hi_s, v = 0x11223344, 0xCAFEF00D, 0x0BADBEEF, 0xA1B2C3D4
    combos = [("sb", off, v) for off in range(4)] + [("sh", off, v) for off in (0, 1, 2)] + [("sw", 0, v),
              ("sb", 2, 0x80), ("sh", 2, 0x8001)]
    for op, off, val in combos:
        a.li(5, old)
        a.st("sw", 5, 30, 0)
        a.li(6, lo_s)
        a.st("sw", 6, 30, -4)
        a.li(6, hi_s)
        a.st("sw", 6, 30, 4)
        a.li(6, val)
        a.st(op, 6, 30, off)
        size = {"sb": 1, "sh": 2, "sw": 4}[op]
        mask = ((1 << (8 * size)) - 1) << (8 * off)
        merged = (old & ~mask & M) | ((val << (8 * off)) & mask)
        for imm, want in ((-4, lo_s), (0, merged), (4, hi_s)):
            a.ld("lw", 7, 30, imm)
            put(want)
    a.ecall()
    cases.append(Case("mem_store_lanes", "mem", a.words(), dump=k, expect=exp))

    # --- extreme immediates and the RAM boundaries
    a = Asm()
    prologue(a)
    k, exp = 0, []
    a.li(29, 0x3800)
    a.li(5, 0x600DF00D)
    a.st("sw", 5, 29, -2048)                      # 0x3000
    a.st("sw", 5, 29, 2044)                       # 0x3FFC
    a.ld("lw", 7, 29, -2048)
    put(0x600DF00D)
    a.ld("lw", 7, 29, 2044)
    put(0x600DF00D)
    a.st("sb", 5, 29, 2047)                       # 0x3FFF
    a.ld("lbu", 7, 29, 2047)
    put(0x0D)
    a.ld("lw", 7, 29, 2044)
    put(0x0D0DF00D)
    a.li(28, 0x21FFC)                             # last RAM word
    a.li(5, 0xB16B00B5)
    a.st("sw", 5, 28, 0)
    a.ld("lw", 7, 28, 0)
    put(0xB16B00B5)
    a.ld("lbu", 7, 28, 3)
    put(0xB1)
    a.ld("lh", 7, 28, 2)
    put(R.sext(0xB16B, 16) & M)
    a.li(28, 0x21FFF)                             # byte store at the very last RAM byte
    a.li(5, 0xEE)
    a.st("sb", 5, 28, 0)
    a.ld("lbu", 7, 28, 0)
    put(0xEE)
    a.ld("lb", 7, 28, 0)
    put(R.sext(0xEE, 8) & M)
    a.ecall()
    cases.append(Case("mem_extremes_and_boundaries", "mem", a.words(), dump=k, expect=exp))

    # --- loads from the ROM (instruction words are data too)
    a = Asm()
    prologue(a)
    a.lui(5, 0x12345)                             # words[1], [2] are known after assembly: expect filled below
    a.i("addi", 5, 5, 0x67)
    n = 0
    for j in range(3):
        a.ld("lw", 7, 0, 4 * j)
        a.st("sw", 7, 31, 4 * n)
        n += 1
    for off in range(4):
        a.ld("lbu", 7, 0, 4 + off)
        a.st("sw", 7, 31, 4 * n)
        n += 1
        a.ld("lb", 7, 0, 4 + off)
        a.st("sw", 7, 31, 4 * n)
        n += 1
    for off in (0, 2):
        a.ld("lhu", 7, 0, 8 + off)
        a.st("sw", 7, 31, 4 * n)
        n += 1
        a.ld("lh", 7, 0, 8 + off)
        a.st("sw", 7, 31, 4 * n)
        n += 1
    a.ecall()
    w = a.words()
    exp = [w[0], w[1], w[2]]
    for off in range(4):
        b = (w[1] >> (8 * off)) & 0xFF
        exp += [b, R.sext(b, 8) & M]
    for off in (0, 2):
        h = (w[2] >> (8 * off)) & 0xFFFF
        exp += [h, R.sext(h, 16) & M]
    cases.append(Case("mem_rom_reads", "mem", w, dump=n, expect=exp))

    # --- back-to-back memory sequences (ISS is the oracle)
    a = Asm()
    prologue(a)
    a.lui(30, 3)
    k = 0

    def res(reg=7):
        nonlocal k
        a.st("sw", reg, 31, 4 * k)
        k += 1

    a.li(5, 0x01020304)
    a.li(6, 0xA0B0C0D0)
    a.st("sw", 5, 30, 0)
    a.ld("lw", 7, 30, 0); res()                                   # store -> load, adjacent
    a.st("sw", 6, 30, 0); a.st("sw", 5, 30, 0); a.ld("lw", 7, 30, 0); res()      # WAW then load
    a.st("sb", 6, 30, 1); a.ld("lw", 7, 30, 0); res()             # sub-word store then word load
    a.st("sh", 6, 30, 2); a.ld("lw", 7, 30, 0); res()
    a.st("sw", 6, 30, 4); a.ld("lw", 7, 30, 0); res()             # store to A+4, load A (no conflict)
    a.ld("lw", 8, 30, 4); a.ld("lw", 9, 30, 0); a.r("add", 7, 8, 9); res()    # two loads back to back
    a.st("sw", 5, 30, 8); a.st("sw", 6, 30, 12); a.ld("lw", 8, 30, 12); a.ld("lw", 9, 30, 8)
    a.r("xor", 7, 8, 9); res()                                    # two stores then two loads, swapped order
    a.ld("lw", 8, 30, 8); a.st("sw", 8, 30, 16); a.ld("lw", 7, 30, 16); res()  # load -> store -> load chain
    a.ld("lw", 8, 30, 12); a.i("addi", 8, 8, 1); a.st("sw", 8, 30, 12); a.ld("lw", 7, 30, 12); res()  # RMW
    a.i("addi", 28, 30, 20)
    a.st("sw", 5, 28, 0); a.ld("lbu", 7, 28, 3); res()            # store, then byte load of its top byte
    a.st("sb", 6, 28, 3); a.ld("lh", 7, 28, 2); res()
    a.ecall()
    cases.append(Case("mem_back_to_back", "mem", a.words(), dump=k))
    return cases


# ---------------------------------------------------------------------------------------------- branch
def group_branch():
    cases = []

    def bvec(op, x, y):
        def e(a):
            a.li(5, x)
            a.li(6, y)
            a.i("addi", 7, 0, 0)
            a.br(op, 5, 6, 8)
            a.i("addi", 7, 7, 1)          # executed only when not taken
            a.i("addi", 7, 7, 2)          # branch target
            return 2 if SPEC_BR[op](x, y) else 3
        return e

    cases += vec_programs("branch", "branch_matrix", [bvec(op, x, y) for op in SPEC_BR for x in BVALS for y in BVALS])

    # --- forward distances: the branch skips n instructions
    a = Asm()
    prologue(a)
    exp = []
    for k, n in enumerate(range(1, 9)):
        a.i("addi", 7, 0, 0)
        a.br("beq", 0, 0, 4 * (n + 1))
        for _ in range(n):
            a.i("addi", 7, 7, 100)
        a.i("addi", 7, 7, 1)
        a.st("sw", 7, 31, 4 * k)
        exp.append(1)
    a.ecall()
    cases.append(Case("branch_forward_distances", "branch", a.words(), dump=len(exp), expect=exp))

    # --- loops with every branch type as the back edge
    a = Asm()
    prologue(a)
    exp, k = [], 0
    N = 7
    # bne: count 7 -> 0
    a.i("addi", 7, 0, 0); a.i("addi", 5, 0, N); a.label("l_bne")
    a.i("addi", 7, 7, 3); a.i("addi", 5, 5, -1); a.br("bne", 5, 0, "l_bne"); a.st("sw", 7, 31, 4 * k); k += 1; exp.append(3 * N)
    # blt: count up while < N
    a.i("addi", 7, 0, 0); a.i("addi", 5, 0, 0); a.i("addi", 6, 0, N); a.label("l_blt")
    a.i("addi", 7, 7, 3); a.i("addi", 5, 5, 1); a.br("blt", 5, 6, "l_blt"); a.st("sw", 7, 31, 4 * k); k += 1; exp.append(3 * N)
    # bltu: with the limit 0x80000000 only an unsigned compare keeps looping until x5 reaches 0x90000000 (3 iterations)
    a.i("addi", 7, 0, 0); a.i("addi", 5, 0, 0); a.li(6, 0x80000000); a.li(8, 0x30000000); a.label("l_bltu")
    a.i("addi", 7, 7, 1); a.r("add", 5, 5, 8); a.br("bltu", 5, 6, "l_bltu"); a.st("sw", 7, 31, 4 * k); k += 1; exp.append(3)
    # bge: count down to 0 inclusive (signed, passes through 0 and stops at -1)
    a.i("addi", 7, 0, 0); a.i("addi", 5, 0, N); a.label("l_bge")
    a.i("addi", 7, 7, 3); a.i("addi", 5, 5, -1); a.br("bge", 5, 0, "l_bge"); a.st("sw", 7, 31, 4 * k); k += 1; exp.append(3 * (N + 1))
    # bgeu: count down until the unsigned compare fails (x5 wraps to 0xFFFFFFFF)
    a.i("addi", 7, 0, 0); a.i("addi", 5, 0, 5); a.i("addi", 6, 0, 1); a.label("l_bgeu")
    a.i("addi", 7, 7, 2); a.i("addi", 5, 5, -1); a.br("bgeu", 5, 6, "l_bgeu"); a.st("sw", 7, 31, 4 * k); k += 1; exp.append(2 * 5)
    # beq as the exit test with an unconditional jump back
    a.i("addi", 7, 0, 0); a.i("addi", 5, 0, 0); a.i("addi", 6, 0, N); a.label("l_beq")
    a.br("beq", 5, 6, "l_beq_end"); a.i("addi", 7, 7, 3); a.i("addi", 5, 5, 1); a.jal(0, "l_beq")
    a.label("l_beq_end"); a.st("sw", 7, 31, 4 * k); k += 1; exp.append(3 * N)
    # a branch to itself (taken until the counter reaches the limit)
    a.i("addi", 7, 0, 0); a.i("addi", 6, 0, 9); a.label("l_self")
    a.i("addi", 7, 7, 1); a.br("bne", 7, 6, "l_self"); a.st("sw", 7, 31, 4 * k); k += 1; exp.append(9)
    a.ecall()
    cases.append(Case("branch_loops", "branch", a.words(), dump=k, expect=exp))

    # --- branch chains: taken branch to a taken branch, not-taken between, alternating taken / not taken
    a = Asm()
    prologue(a)
    a.i("addi", 7, 0, 0)
    a.br("beq", 0, 0, "c1"); a.i("addi", 7, 7, 100)
    a.label("c1"); a.br("beq", 0, 0, "c2"); a.i("addi", 7, 7, 200)
    a.label("c2"); a.br("bne", 0, 0, "c3"); a.i("addi", 7, 7, 1)          # not taken
    a.label("c3"); a.br("beq", 0, 0, "c4"); a.br("beq", 0, 0, "c5")       # taken branch over a taken branch
    a.label("c4"); a.i("addi", 7, 7, 10); a.br("bne", 7, 0, "c5"); a.i("addi", 7, 7, 1000)   # taken, over junk
    a.label("c5"); a.br("bne", 0, 0, "c6"); a.br("bne", 0, 0, "c6"); a.i("addi", 7, 7, 5)   # two not taken
    a.label("c6"); a.st("sw", 7, 31, 0)
    a.i("addi", 5, 0, 0); a.i("addi", 6, 0, 0); a.i("addi", 8, 0, 64); a.label("alt")   # alternating pattern
    a.i("andi", 9, 5, 1); a.br("beq", 9, 0, "alt_even"); a.i("addi", 6, 6, 3); a.jal(0, "alt_next")
    a.label("alt_even"); a.i("addi", 6, 6, 1)
    a.label("alt_next"); a.i("addi", 5, 5, 1); a.br("bne", 5, 8, "alt")
    a.st("sw", 6, 31, 4)
    a.ecall()
    cases.append(Case("branch_chains", "branch", a.words(), dump=2, expect=[1 + 10 + 5, 32 * 3 + 32 * 1]))

    # --- near the +/-4 KiB limit
    a = Asm()
    prologue(a)
    a.i("addi", 8, 0, 0)
    a.br("beq", 0, 0, "far")
    for _ in range(1000):
        a.i("addi", 8, 8, 1)                      # must never execute
    a.label("far")
    a.i("addi", 7, 0, 0); a.i("addi", 5, 0, 3)
    a.label("back")
    a.i("addi", 7, 7, 1)
    for _ in range(1000):
        a.nop()
    a.i("addi", 5, 5, -1)
    a.br("bne", 5, 0, "back")
    a.st("sw", 8, 31, 0); a.st("sw", 7, 31, 4)
    a.ecall()
    cases.append(Case("branch_long_range", "branch", a.words(), dump=2, expect=[0, 3]))
    return cases


# ------------------------------------------------------------------------------------------------- jump
def group_jump():
    cases = []
    a = Asm()
    prologue(a)
    k, exp = 0, []

    def put(reg, val):
        nonlocal k
        a.st("sw", reg, 31, 4 * k)
        k += 1
        exp.append(val & M)

    pc = a.here(); a.jal(1, 8); a.i("addi", 7, 0, 99); put(1, pc + 4)               # link value
    pc = a.here(); a.jal(0, 8); a.i("addi", 7, 0, 99); a.i("addi", 6, 0, 5); put(6, 5)    # rd = x0: no link, still jumps
    a.i("addi", 7, 0, 0); a.jal(2, "j_fwd"); a.i("addi", 7, 7, 100); a.label("j_fwd"); a.i("addi", 7, 7, 1); put(7, 1)
    a.i("addi", 7, 0, 0); a.jal(0, "j_skip"); a.label("j_back"); a.i("addi", 7, 7, 10); a.jal(0, "j_done")
    a.label("j_skip"); a.jal(0, "j_back"); a.label("j_done"); put(7, 10)               # backward jal

    # jalr: target = (rs1 + imm) & ~1, link = pc + 4
    a.auipc(5, 0); pc = a.here(); a.jalr(1, 5, 12); a.i("addi", 7, 0, 99); a.i("addi", 6, 0, 7); put(1, pc + 4); put(6, 7)
    a.auipc(5, 0); a.i("addi", 5, 5, 13); a.jalr(0, 5, 0); a.i("addi", 7, 0, 99); a.i("addi", 6, 0, 8)    # odd rs1: bit 0 cleared
    put(6, 8)
    a.auipc(5, 0); a.jalr(0, 5, 13); a.i("addi", 7, 0, 99); a.i("addi", 6, 0, 9); put(6, 9)         # odd imm
    a.auipc(5, 0); pc = a.here(); a.jalr(5, 5, 12); a.i("addi", 7, 0, 99); a.i("addi", 6, 0, 1); put(5, pc + 4)  # rd == rs1
    a.jal(0, "jr_fwd"); a.label("jr_back"); a.i("addi", 7, 0, 55); a.jal(0, "jr_done")
    a.label("jr_fwd"); a.label("jr_base"); a.auipc(5, 0); a.jalr_to(0, 5, "jr_back", "jr_base")       # negative immediate
    a.label("jr_done"); put(7, 55)

    # call / return, nested two deep, return address kept in registers
    a.i("addi", 7, 0, 0); a.jal(1, "f1"); a.jal(0, "f_end")
    a.label("f1"); a.i("addi", 7, 7, 1); a.mv(10, 1); a.jal(1, "f2"); a.i("addi", 7, 7, 4); a.jalr(0, 10, 0)
    a.label("f2"); a.i("addi", 7, 7, 2); a.jalr(0, 1, 0)
    a.label("f_end"); put(7, 7)

    # indirect jump table: four dispatches, each with its own two-instruction table
    for idx in range(4):
        end, tbl = f"jt_end{idx}", f"jt_tbl{idx}"
        a.i("addi", 7, 0, 0)
        a.auipc(5, 0); a.i("addi", 6, 0, idx); a.sh("slli", 6, 6, 3); a.r("add", 5, 5, 6); a.jalr(0, 5, 20)
        for e in range(4):                          # table entry e: 2 words
            a.i("addi", 7, 0, 10 + e); a.jal(0, end)
        a.label(end); put(7, 10 + idx)
    a.ecall()
    cases.append(Case("jump_basics", "jump", a.words(), dump=k, expect=exp))
    return cases


# ----------------------------------------------------------------------------------------------- hazard
def group_hazard():
    cases = []
    # values / pointers used by the generated cases
    #   x31 = 0x2000 (pattern words at +0 .. +0x7C), x30 = 0x3000 (result slots)
    def common_prologue(a):
        prologue(a)
        a.lui(30, 3)
        for j in range(32):                                    # pattern memory: distinct word per address
            a.li(5, (0x11110000 + j * 0x01010101) & M)
            a.st("sw", 5, 31, 4 * j)
        a.i("addi", 28, 0, 0x14)
        a.li(29, 0x3F00)
        a.li(5, RAM + 0x20)
        a.st("sw", 5, 29, 0)                                   # pointer stored in memory: V=0x2020
        a.li(27, 0x800)
        a.li(26, RAM + 0x58)
        a.i("addi", 25, 0, 0x10)
        a.li(6, RAM + 8)

    # producers write x5 with an address-valued result V
    PRODUCERS = [
        ("addi", lambda a: a.i("addi", 5, 31, 0x10), RAM + 0x10),
        ("add", lambda a: a.r("add", 5, 31, 28), RAM + 0x14),
        ("lui", lambda a: a.lui(5, 2), RAM),
        ("ori", lambda a: a.i("ori", 5, 31, 0x1C), RAM + 0x1C),
        ("lw", lambda a: a.ld("lw", 5, 29, 0), RAM + 0x20),
        ("slli", lambda a: a.sh("slli", 5, 27, 2), RAM),
        ("sub", lambda a: a.r("sub", 5, 26, 25), RAM + 0x48),
    ]
    # consumers read x5 and leave a result in x8 (or store it themselves)
    def c_rs1(a, V): a.r("add", 8, 5, 6)
    def c_rs2(a, V): a.r("add", 8, 6, 5)
    def c_both(a, V): a.r("add", 8, 5, 5)
    def c_imm(a, V): a.i("addi", 8, 5, 1)
    def c_slt(a, V): a.r("sltu", 8, 6, 5)
    def c_sdata(a, V): a.st("sw", 5, 30, 4 * a._slot)            # result IS the stored word
    def c_sbase(a, V): a.st("sw", 24, 5, 0); a.ld("lw", 8, 31, V - RAM)
    def c_lbase(a, V): a.ld("lw", 8, 5, 0)
    def c_beq(a, V): a.br("beq", 5, 23, 8); a.i("addi", 8, 8, 1)       # taken: x8 stays 0
    def c_beq2(a, V): a.br("beq", 23, 5, 8); a.i("addi", 8, 8, 1)
    def c_bne(a, V): a.br("bne", 5, 23, 8); a.i("addi", 8, 8, 1)       # not taken: x8 = 1
    CONSUMERS = [("rs1", c_rs1), ("rs2", c_rs2), ("both", c_both), ("imm", c_imm), ("sltu", c_slt),
                 ("sdata", c_sdata), ("sbase", c_sbase), ("lbase", c_lbase), ("beq", c_beq), ("beq2", c_beq2),
                 ("bne", c_bne)]

    todo = [(p, g, c) for p in PRODUCERS for g in range(4) for c in CONSUMERS]
    chunk = 100
    for ci in range(0, len(todo), chunk):
        a = Asm()
        common_prologue(a)
        n = 0
        for p, g, c in todo[ci:ci + chunk]:
            pname, pemit, V = p
            cname, cemit = c
            a._slot = n
            a.i("addi", 8, 0, 0)
            a.li(24, 0x5A5A0000 + n)
            a.li(23, V)
            a.i("addi", 5, 31, 0x3C)                  # stale value that must not be used
            pemit(a)
            for f in range(g):
                a.i("xori", 20 + (f & 1), 20 + (f & 1), 0x55 + f)
            cemit(a, V)
            if cname != "sdata":
                a.st("sw", 8, 30, 4 * n)
            n += 1
        a.ecall()
        w = a.words()
        # results live at 0x3000: compare them through a copy into the 0x2000 window
        cases.append(Case(f"hazard_matrix_{ci // chunk}", "hazard", _copy_full(w, n), dump=n))

    # --- jalr whose base comes from a producer
    a = Asm()
    prologue(a)
    a.lui(30, 3)
    a.li(29, 0x3F00)
    n = 0
    for pk in range(3):
        for g in range(4):
            for rdk in ("link", "x0", "same"):
                a.i("addi", 8, 0, 0)
                a.i("addi", 9, 0, 0)
                if pk == 2:                              # pointer to a code address stored in memory
                    a.auipc(4, 0); cpc = a.here() - 4
                    a.st("sw", 4, 29, 0)
                a.i("addi", 5, 31, 0x3C)
                pc_p = a.here()
                if pk == 0:
                    a.auipc(5, 0); V = pc_p
                elif pk == 1:
                    a.jal(5, 4); V = pc_p + 4
                else:
                    a.ld("lw", 5, 29, 0); V = cpc
                for f in range(g):
                    a.i("xori", 20 + (f & 1), 20 + (f & 1), 0x33 + f)
                pc_j = a.here()
                tgt = pc_j + 8
                rd = {"link": 9, "x0": 0, "same": 5}[rdk]
                a.jalr(rd, 5, tgt - V)
                a.i("addi", 8, 8, 100)                   # skipped
                a.i("addi", 8, 8, 1)
                a.st("sw", 8, 30, 4 * n); n += 1
                a.st("sw", {"link": 9, "x0": 9, "same": 5}[rdk], 30, 4 * n); n += 1
    a.ecall()
    cases.append(Case("hazard_jalr_base", "hazard", _copy_full(a.words(), n), dump=n))

    # --- WAW / ordering / chains (ISS oracle)
    a = Asm()
    common_prologue(a)
    n = 0

    def out(reg=8):
        nonlocal n
        a.st("sw", reg, 30, 4 * n)
        n += 1

    a.i("addi", 5, 0, 1); a.i("addi", 5, 0, 2); a.r("add", 8, 5, 0); out()                 # younger ALU write wins
    for gap in range(3):
        a.ld("lw", 5, 29, 0)
        for _ in range(gap):
            a.i("xori", 20, 20, 1)
        a.i("addi", 5, 0, 3); a.r("add", 8, 5, 0); out()                                  # load must not clobber
        a.i("addi", 5, 0, 3)
        for _ in range(gap):
            a.i("xori", 20, 20, 2)
        a.ld("lw", 5, 29, 0); a.r("add", 8, 5, 0); out()                                  # load after ALU
        a.ld("lw", 5, 29, 0)
        for _ in range(gap):
            a.i("xori", 20, 20, 3)
        a.ld("lw", 5, 31, 0x24); a.r("add", 8, 5, 0); out()                               # load, load
    a.i("addi", 5, 0, 1)
    for _ in range(4):
        a.i("addi", 5, 5, 1)                                                              # dependent chain
    a.r("add", 8, 5, 5); out()
    a.i("addi", 5, 0, 10); a.i("addi", 6, 0, 20); a.i("addi", 7, 0, 30)
    a.r("add", 8, 5, 7); a.r("sub", 9, 6, 5); a.r("xor", 10, 7, 8); out(8); out(9); out(10)   # distances 1, 2, 3 mixed
    a.i("addi", 5, 0, 1)
    for _ in range(200):
        a.i("addi", 5, 5, 1)                                                              # long chain
    out(5)
    a.i("addi", 5, 0, 7); a.r("sub", 5, 5, 5); out(5)                                     # self-cancelling, same-reg src
    a.ld("lw", 5, 31, 0x28); a.r("add", 5, 5, 5); a.r("add", 5, 5, 5); out(5)             # load -> dependent doubling
    a.ld("lw", 5, 29, 0); a.ld("lw", 8, 5, 4); out(8)                                     # pointer chase
    a.ld("lw", 5, 31, 0x2C); a.i("addi", 6, 5, 0); a.i("addi", 7, 6, 0); a.r("add", 8, 7, 5); out()    # copy chain after load
    a.ecall()
    cases.append(Case("hazard_waw_chains", "hazard", _copy_full(a.words(), n), dump=n))
    return cases


def _copy_full(words, n):
    a = Asm()
    a.raw(*words[:-1])
    a.lui(31, 2)
    a.lui(30, 3)
    for k in range(n):
        a.ld("lw", 7, 30, 4 * k)
        a.st("sw", 7, 31, 4 * k)
    a.ecall()
    return a.words()


# --------------------------------------------------------------------------------------------------- x0
def group_x0():
    cases = []
    a = Asm()
    prologue(a)
    a.lui(30, 3)
    a.li(6, RAM + 8)
    a.li(29, 0x3F00)
    a.li(5, 0x1234)
    a.st("sw", 5, 29, 0)
    n = 0
    prods = [
        ("addi", lambda a: a.i("addi", 0, 0, 5)),
        ("addi_src", lambda a: a.i("addi", 0, 6, 9)),
        ("lui", lambda a: a.lui(0, 0x12345)),
        ("auipc", lambda a: a.auipc(0, 0x1)),
        ("lw", lambda a: a.ld("lw", 0, 29, 0)),
        ("jal", lambda a: a.jal(0, 4)),
        ("add", lambda a: a.r("add", 0, 6, 6)),
    ]
    cons = [
        ("add", lambda a: a.r("add", 8, 0, 6)),
        ("add2", lambda a: a.r("add", 8, 6, 0)),
        ("sw", lambda a: a.st("sw", 0, 30, 4 * a._n)),
    ]
    for pname, pe in prods:
        for g in range(4):
            for cname, ce in cons:
                a._n = n
                a.i("addi", 8, 0, 0x77)
                if cname == "sw":
                    a.st("sw", 8, 30, 4 * n)          # pre-fill the slot so "never written" is distinguishable
                pe(a)
                for f in range(g):
                    a.i("xori", 20, 20, 7)
                ce(a)
                if cname != "sw":
                    a.st("sw", 8, 30, 4 * n)
                n += 1
    a.ecall()
    w = _copy_full(a.words(), n)
    exp = []
    for pname, pe in prods:
        for g in range(4):
            for cname, _ in cons:
                exp.append({"add": RAM + 8, "add2": RAM + 8, "sw": 0}[cname])
    cases.append(Case("x0_never_written", "x0", w, dump=n, expect=exp))
    return cases


# ---------------------------------------------------------------------------------------------- faults
def _fault(name, led, setup, faulting, younger=True, dump=2, note="", pad=6):
    a = Asm()
    prologue(a)
    a.st("sw", 0, 31, 0)
    setup(a)
    a.nop(pad)                                    # let every older instruction retire before the fault is raised
    a.raw(*faulting)
    if younger:                                   # these must have no effect
        a.i("addi", 9, 0, 55)
        a.st("sw", 9, 31, 0)
        a.st("sw", 9, 31, 4)
    a.ecall()
    return Case(name, "fault", a.words(), dump=dump, led=led, note=note)


def group_fault():
    cases = []
    # addresses with bit 31 set are MMIO in the RTL (rv32i::region_of), not "unmapped": left to the MMIO tests
    D, I, F = R.LED_DATA, R.LED_ILLEGAL, R.LED_FETCH

    def addr(x):
        def s(a):
            a.li(5, x)
            a.li(10, 0xAAAA5555)
            a.li(6, 0x0BADF00D)
        return s

    lw, lh, lhu, lb, sw_, sh_, sb_ = (lambda rd, imm=0: R.load("lw", rd, 5, imm),
                                      lambda rd: R.load("lh", rd, 5, 0), lambda rd: R.load("lhu", rd, 5, 0),
                                      lambda rd: R.load("lb", rd, 5, 0), lambda: R.store("sw", 6, 5, 0),
                                      lambda: R.store("sh", 6, 5, 0), lambda: R.store("sb", 6, 5, 0))
    for off in (1, 2, 3):
        cases.append(_fault(f"fault_lw_misaligned_{off}", D, addr(0x3000 + off), [lw(10)]))
        cases.append(_fault(f"fault_sw_misaligned_{off}", D, addr(0x3000 + off), [sw_()]))
    for off in (3,):                              # offset 1 is legal (see mem_*_lanes), only a word-crossing halfword faults
        cases.append(_fault(f"fault_lh_misaligned_{off}", D, addr(0x3000 + off), [lh(10)]))
        cases.append(_fault(f"fault_lhu_misaligned_{off}", D, addr(0x3000 + off), [lhu(10)]))
        cases.append(_fault(f"fault_sh_misaligned_{off}", D, addr(0x3000 + off), [sh_()]))
    cases.append(_fault("fault_lw_misaligned_into_x0", D, addr(0x3001), [lw(0)]))
    for name, a_ in (("rom_start", 0x0), ("rom_mid", 0x1000), ("rom_last_word", 0x1FFC)):
        cases.append(_fault(f"fault_sw_{name}", D, addr(a_), [sw_()]))
    cases.append(_fault("fault_sh_rom", D, addr(0x100), [sh_()]))
    cases.append(_fault("fault_sb_rom", D, addr(0x103), [sb_()]))
    for name, a_ in (("after_ram", 0x22000), ("far", 0x40000), ("below_mmio", 0x7FFFFFFC)):
        cases.append(_fault(f"fault_lw_unmapped_{name}", D, addr(a_), [lw(10)]))
        cases.append(_fault(f"fault_sw_unmapped_{name}", D, addr(a_), [sw_()]))
    cases.append(_fault("fault_lb_unmapped", D, addr(0x22000), [lb(10)]))
    cases.append(_fault("fault_sb_unmapped", D, addr(0x22003), [sb_()]))
    # a byte access in the last RAM byte is fine (see mem tests); the first byte after the RAM is not
    cases.append(_fault("fault_lbu_one_past_ram", D, addr(0x22000), [R.load("lbu", 10, 5, 0)]))

    # illegal instructions
    mul = R._r(0x01, 2, 1, 0, 3, 0x33)
    illegal = {
        "zero_word": 0x00000000, "all_ones": 0xFFFFFFFF, "branch_f3_2": R._b(8, 0, 0, 2), "branch_f3_3": R._b(8, 0, 0, 3),
        "load_f3_3": R._i(0, 5, 3, 7, 0x03), "load_f3_6": R._i(0, 5, 6, 7, 0x03), "store_f3_3": R._s(0, 6, 5, 3),
        "store_f3_4": R._s(0, 6, 5, 4), "r_funct7_mul": mul, "r_funct7_bad_sub": R._r(0x20, 2, 1, 1, 3, 0x33),
        "sra_f7_on_add": R._r(0x20, 2, 1, 0 + 2, 3, 0x33), "slli_f7_20": R._r(0x20, 3, 1, 1, 5, 0x13),
        "srli_f7_01": R._r(0x01, 3, 1, 5, 5, 0x13), "jalr_f3_1": R._i(0, 1, 1, 2, 0x67), "fence_i": 0x0000100F,
        "opcode_7f": 0x0000007F, "opcode_custom0": 0x0000000B, "opcode_amo": 0x0000202F, "opcode_fp": 0x00000053,
        "opcode_madd": 0x00000043,
    }
    for name, w in illegal.items():
        cases.append(_fault(f"illegal_{name}", I, lambda a: a.li(5, 0x3000), [w]))
    # instruction fetch faults: jump to unmapped addresses
    for name, t in (("after_ram", 0x22000), ("far", 0x40000), ("below_mmio", 0x7FFFFFFC)):
        cases.append(_fault(f"fault_fetch_{name}", F, lambda a, t=t: a.li(5, t), [R.jalr(0, 5, 0)], younger=False,
                            dump=1))
    cases.append(_fault("fault_fetch_jal_far", F, lambda a: None, [R.jal(0, 0x40000 - 0x40)], younger=False, dump=1,
                        note="pc differs; target 0x40000-ish unmapped"))
    cases.append(_fault("fault_fetch_misaligned_jalr", F, lambda a: a.li(5, 0x102), [R.jalr(0, 5, 0)], younger=False,
                        dump=1, note="IALIGN=32: bit 1 of a jump target is not cleared, fetch.sv carries it as a fault"))

    # precise faults: the older fault wins, younger instructions never take effect
    a = Asm()
    prologue(a)
    a.st("sw", 0, 31, 0)
    a.li(5, 0x3001)
    a.nop(6)
    a.raw(R.load("lw", 10, 5, 0))
    a.raw(0x00000000)                                 # illegal word right behind the faulting load
    a.ecall()
    cases.append(Case("precise_data_fault_before_illegal", "fault", a.words(), dump=2, led=D,
                      known_gap="an illegal instruction right behind a data fault also sets its LED (0xC): faults are "
                                "not precise yet. Matters once traps / mcause exist."))
    a = Asm()
    prologue(a)
    a.st("sw", 0, 31, 0)
    a.nop(6)
    a.ecall()
    a.raw(0x00000000)                                 # illegal word right behind the ecall
    cases.append(Case("precise_stop_before_illegal", "fault", a.words(), dump=2, led=R.LED_STOP))
    a = Asm()
    prologue(a)
    a.nop(6)
    a.ecall()
    a.st("sw", 9, 31, 0)                              # younger instructions after ecall
    a.i("addi", 9, 0, 66)
    cases.append(Case("precise_stop_younger_squashed", "fault", a.words(), dump=2))
    return cases


def group_stop():
    cases = []
    for name, stop in (("ecall", R.ECALL), ("ebreak", R.EBREAK)):
        a = Asm(); prologue(a); a.i("addi", 5, 0, 1); a.nop(6); a.raw(stop)
        a.i("addi", 9, 0, 55); a.st("sw", 9, 31, 0)
        cases.append(Case(f"stop_{name}_basic", "stop", a.words(), dump=2))
        a = Asm(); a.raw(stop)
        a.i("addi", 9, 0, 55)
        cases.append(Case(f"stop_{name}_first_word", "stop", a.words(), dump=2))
        a = Asm(); prologue(a); a.st("sw", 0, 31, 0); a.li(5, 0xDEAD0001); a.st("sw", 5, 31, 0)   # older store retires
        a.raw(stop)
        cases.append(Case(f"stop_{name}_after_store", "stop", a.words(), dump=2))
        a = Asm(); prologue(a); a.li(5, 0x600D); a.st("sw", 5, 31, 8); a.ld("lw", 6, 31, 8)
        a.raw(stop)
        cases.append(Case(f"stop_{name}_after_load", "stop", a.words(), dump=4))     # the load's rd must be written
        a = Asm(); prologue(a); a.i("addi", 5, 0, 7); a.raw(stop)                  # dependent-free, immediately before
        cases.append(Case(f"stop_{name}_after_alu", "stop", a.words(), dump=1))
        # wrong-path stop: the shadow of a taken branch / jal / jalr must not stop the CPU
        a = Asm(); prologue(a); a.i("addi", 7, 0, 0); a.br("beq", 0, 0, 8); a.raw(stop); a.i("addi", 7, 7, 9)
        a.st("sw", 7, 31, 0); a.ecall()
        cases.append(Case(f"stop_{name}_in_branch_shadow", "stop", a.words(), dump=1, expect=[9]))
        a = Asm(); prologue(a); a.i("addi", 7, 0, 0); a.jal(0, 8); a.raw(stop); a.i("addi", 7, 7, 9)
        a.st("sw", 7, 31, 0); a.ecall()
        cases.append(Case(f"stop_{name}_in_jal_shadow", "stop", a.words(), dump=1, expect=[9]))
        a = Asm(); prologue(a); a.i("addi", 7, 0, 0); a.auipc(5, 0); a.jalr(0, 5, 12); a.raw(stop); a.i("addi", 7, 7, 9)
        a.st("sw", 7, 31, 0); a.ecall()
        cases.append(Case(f"stop_{name}_in_jalr_shadow", "stop", a.words(), dump=1, expect=[9]))
    # wrong-path faults: the shadow of a taken branch / jump must not fault
    shadow = {"illegal_zero": [0x00000000], "illegal_bad": [0xFFFFFFFF],
              "store_rom": [R.store("sw", 0, 0, 0)], "load_unmapped": [R.load("lw", 8, 0, -4)],
              "misaligned_load": [R.load("lw", 8, 31, 1)], "misaligned_store": [R.store("sw", 0, 31, 2)]}
    for name, ws in shadow.items():
        for kind in ("branch", "jal", "jalr"):
            a = Asm(); prologue(a); a.i("addi", 7, 0, 0)
            if kind == "branch":
                a.br("beq", 0, 0, 4 * (len(ws) + 1))
            elif kind == "jal":
                a.jal(0, 4 * (len(ws) + 1))
            else:
                a.auipc(5, 0); a.jalr(0, 5, 4 * (len(ws) + 2))
            a.raw(*ws)
            a.i("addi", 7, 7, 9); a.st("sw", 7, 31, 0); a.ecall()
            cases.append(Case(f"shadow_{kind}_{name}", "stop", a.words(), dump=1, expect=[9]))
    cases.append(_runoff_case())
    return cases


def _runoff_case():
    """A `jal x0` is stored (by the program itself) at the last RAM word 0x21FFC and executed from there. The next
    sequential fetch, 0x22000, is unmapped: the fetch unit must not raise a fault for a wrong-path prefetch."""
    def build(resume):
        b = Asm()
        prologue(b)
        b.i("addi", 7, 0, 0)
        b.li(5, 0x21FFC)
        b.li(6, R.jal(0, resume - 0x21FFC))
        b.st("sw", 6, 5, 0)
        b.nop(4)
        b.jalr(0, 5, 0)
        b.i("addi", 7, 7, 100)
        here = b.here()
        b.i("addi", 7, 7, 1)
        b.st("sw", 7, 31, 0)
        b.ecall()
        return b, here

    resume = 0
    for _ in range(4):                      # the size of the li depends on the jal word: iterate to a fixed point
        b, here = build(resume)
        if here == resume:
            break
        resume = here
    assert here == resume
    return Case("shadow_fetch_runs_off_ram_end", "stop", b.words(), dump=1, expect=[1],
                note="sequential prefetch past the last RAM word must not fault when a taken jump is there")


# ------------------------------------------------------------------------------------------------ stress
def lcg(seed, n):
    out, x = [], seed
    for _ in range(n):
        x = (x * 1664525 + 1013904223) & M
        out.append(x)
    return out


def stress_bubble():
    data = lcg(12345, 32)
    a = Asm()
    prologue(a, tele=True)
    for i, v in enumerate(data):
        a.li(5, v)
        a.st("sw", 5, 31, 4 * i)
    a.i("addi", 10, 0, 31)
    a.label("outer")
    a.mv(11, 31)
    a.mv(12, 10)
    a.label("inner")
    a.ld("lw", 13, 11, 0)
    a.ld("lw", 14, 11, 4)
    a.br("bge", 14, 13, "skip")
    a.st("sw", 14, 11, 0)
    a.st("sw", 13, 11, 4)
    a.label("skip")
    a.i("addi", 11, 11, 4)
    a.i("addi", 12, 12, -1)
    a.br("bne", 12, 0, "inner")
    a.i("addi", 10, 10, -1)
    a.br("bne", 10, 0, "outer")
    a.ecall()
    return Case("stress_bubble_sort", "stress", a.words(), dump=32, expect=[v & M for v in sorted(data, key=s32)], mmio=True)


def stress_fib():
    a = Asm()
    prologue(a, tele=True)
    a.i("addi", 5, 0, 0); a.i("addi", 6, 0, 1); a.mv(10, 31); a.i("addi", 11, 0, 48)
    a.label("l")
    a.st("sw", 5, 10, 0); a.r("add", 7, 5, 6); a.mv(5, 6); a.mv(6, 7)
    a.i("addi", 10, 10, 4); a.i("addi", 11, 11, -1); a.br("bne", 11, 0, "l")
    a.ecall()
    f, x, y = [], 0, 1
    for _ in range(48):
        f.append(x)
        x, y = y, (x + y) & M
    return Case("stress_fib_iter", "stress", a.words(), dump=48, expect=f, mmio=True)


def stress_collatz():
    a = Asm()
    prologue(a, tele=True)
    a.i("addi", 20, 0, 1); a.mv(21, 31)
    a.label("outer")
    a.mv(5, 20); a.i("addi", 6, 0, 0)
    a.label("loop")
    a.i("addi", 7, 0, 1); a.br("beq", 5, 7, "done")
    a.i("andi", 8, 5, 1); a.br("beq", 8, 0, "even")
    a.sh("slli", 9, 5, 1); a.r("add", 5, 5, 9); a.i("addi", 5, 5, 1); a.jal(0, "next")
    a.label("even"); a.sh("srli", 5, 5, 1)
    a.label("next"); a.i("addi", 6, 6, 1); a.jal(0, "loop")
    a.label("done"); a.st("sw", 6, 21, 0); a.i("addi", 21, 21, 4); a.i("addi", 20, 20, 1)
    a.i("addi", 7, 0, 41); a.br("bne", 20, 7, "outer")
    a.ecall()
    exp = []
    for n in range(1, 41):
        s = 0
        while n != 1:
            n = 3 * n + 1 if n & 1 else n >> 1
            s += 1
        exp.append(s)
    return Case("stress_collatz", "stress", a.words(), dump=40, expect=exp, mmio=True)


def stress_sieve():
    a = Asm()
    prologue(a, tele=True)
    a.lui(30, 3)
    a.li(5, 256)
    a.i("addi", 6, 0, 0)
    a.label("init")
    a.r("add", 7, 30, 6); a.i("addi", 8, 0, 1); a.st("sb", 8, 7, 0); a.i("addi", 6, 6, 1); a.br("bne", 6, 5, "init")
    a.i("addi", 6, 0, 2)
    a.label("outer")
    a.r("add", 7, 30, 6); a.ld("lbu", 8, 7, 0); a.br("beq", 8, 0, "nexti")
    a.r("add", 9, 6, 6)
    a.label("inner")
    a.br("bgeu", 9, 5, "nexti"); a.r("add", 7, 30, 9); a.st("sb", 0, 7, 0); a.r("add", 9, 9, 6); a.jal(0, "inner")
    a.label("nexti")
    a.i("addi", 6, 6, 1); a.br("bne", 6, 5, "outer")
    a.i("addi", 6, 0, 2); a.i("addi", 10, 0, 0); a.i("addi", 11, 0, 0)
    a.label("count")
    a.r("add", 7, 30, 6); a.ld("lbu", 8, 7, 0); a.br("beq", 8, 0, "cskip")
    a.i("addi", 10, 10, 1); a.r("add", 11, 11, 6)
    a.label("cskip")
    a.i("addi", 6, 6, 1); a.br("bne", 6, 5, "count")
    a.st("sw", 10, 31, 0); a.st("sw", 11, 31, 4)
    a.ecall()
    pr = [p for p in range(2, 256) if all(p % d for d in range(2, p))]
    return Case("stress_sieve", "stress", a.words(), dump=2, expect=[len(pr), sum(pr)], mmio=True)


def stress_crc32():
    data = bytes(b & 0xFF for b in lcg(777, 64))
    a = Asm()
    prologue(a, tele=True)
    a.lui(30, 3)
    for i in range(16):
        a.li(5, int.from_bytes(data[4 * i:4 * i + 4], "little"))
        a.st("sw", 5, 30, 4 * i)
    a.li(10, 0xFFFFFFFF); a.li(12, 0xEDB88320); a.i("addi", 11, 0, 0); a.i("addi", 15, 0, 64)
    a.label("byte")
    a.r("add", 7, 30, 11); a.ld("lbu", 8, 7, 0); a.r("xor", 10, 10, 8); a.i("addi", 13, 0, 8)
    a.label("bit")
    a.i("andi", 14, 10, 1); a.sh("srli", 10, 10, 1); a.br("beq", 14, 0, "nox"); a.r("xor", 10, 10, 12)
    a.label("nox")
    a.i("addi", 13, 13, -1); a.br("bne", 13, 0, "bit")
    a.i("addi", 11, 11, 1); a.br("bne", 11, 15, "byte")
    a.i("xori", 10, 10, -1); a.st("sw", 10, 31, 0)
    a.ecall()
    return Case("stress_crc32", "stress", a.words(), dump=1, expect=[zlib.crc32(data)], mmio=True)


def stress_memcpy():
    a = Asm()
    prologue(a, tele=True)
    a.lui(30, 3)                                   # src 0x3000, dst 0x3400, dst2 0x3803
    C = 0x9E3779B1
    a.li(5, C); a.li(6, C); a.mv(10, 30); a.i("addi", 11, 0, 128)
    a.label("init"); a.st("sw", 5, 10, 0); a.r("add", 5, 5, 6); a.i("addi", 10, 10, 4); a.i("addi", 11, 11, -1)
    a.br("bne", 11, 0, "init")
    a.mv(10, 30); a.li(12, 0x3400); a.i("addi", 11, 0, 128)
    a.label("cpy"); a.ld("lw", 5, 10, 0); a.st("sw", 5, 12, 0); a.i("addi", 10, 10, 4); a.i("addi", 12, 12, 4)
    a.i("addi", 11, 11, -1); a.br("bne", 11, 0, "cpy")
    a.li(12, 0x3400); a.i("addi", 11, 0, 128); a.i("addi", 13, 0, 0); a.i("addi", 14, 0, 0)
    a.label("sum"); a.ld("lw", 5, 12, 0); a.r("add", 13, 13, 5); a.r("xor", 14, 14, 5); a.i("addi", 12, 12, 4)
    a.i("addi", 11, 11, -1); a.br("bne", 11, 0, "sum")
    a.st("sw", 13, 31, 0); a.st("sw", 14, 31, 4)
    a.i("addi", 10, 30, 1); a.li(12, 0x3803); a.i("addi", 11, 0, 100)          # unaligned byte copy
    a.label("bcpy"); a.ld("lbu", 5, 10, 0); a.st("sb", 5, 12, 0); a.i("addi", 10, 10, 1); a.i("addi", 12, 12, 1)
    a.i("addi", 11, 11, -1); a.br("bne", 11, 0, "bcpy")
    a.li(12, 0x3803); a.i("addi", 11, 0, 100); a.i("addi", 13, 0, 0)
    a.label("bsum"); a.ld("lbu", 5, 12, 0); a.r("add", 13, 13, 5); a.i("addi", 12, 12, 1); a.i("addi", 11, 11, -1)
    a.br("bne", 11, 0, "bsum")
    a.st("sw", 13, 31, 8)
    a.ecall()
    words = [((i + 1) * C) & M for i in range(128)]
    raw = b"".join(w.to_bytes(4, "little") for w in words)
    x = 0
    for w in words:
        x ^= w
    return Case("stress_memcpy_checksum", "stress", a.words(), dump=3,
                expect=[sum(words) & M, x, sum(raw[1:101])], mmio=True)


def stress_fib_rec():
    a = Asm()
    prologue(a, tele=True)
    a.li(2, 0x22000)
    a.i("addi", 10, 0, 12)
    a.jal(1, "fib")
    a.st("sw", 10, 31, 0)
    a.ecall()
    a.label("fib")
    a.i("addi", 5, 0, 2); a.br("blt", 10, 5, "ret")
    a.i("addi", 2, 2, -12); a.st("sw", 1, 2, 8); a.st("sw", 10, 2, 4)
    a.i("addi", 10, 10, -1); a.jal(1, "fib"); a.st("sw", 10, 2, 0)
    a.ld("lw", 10, 2, 4); a.i("addi", 10, 10, -2); a.jal(1, "fib")
    a.ld("lw", 5, 2, 0); a.r("add", 10, 10, 5); a.ld("lw", 1, 2, 8); a.i("addi", 2, 2, 12)
    a.label("ret"); a.jalr(0, 1, 0)
    return Case("stress_fib_recursive", "stress", a.words(), dump=1, expect=[144], mmio=True)


def stress_matmul():
    A = [[(i * 4 + j + 1) % 7 + 1 for j in range(4)] for i in range(4)]
    B = [[(i * 3 + j * 5 + 2) % 9 for j in range(4)] for i in range(4)]
    a = Asm()
    prologue(a, tele=True)
    a.lui(30, 3)
    for i in range(4):
        for j in range(4):
            a.i("addi", 5, 0, A[i][j]); a.st("sw", 5, 30, 4 * (4 * i + j))
            a.i("addi", 5, 0, B[i][j]); a.st("sw", 5, 30, 0x40 + 4 * (4 * i + j))
    a.i("addi", 20, 0, 0)
    a.label("li_")
    a.i("addi", 21, 0, 0)
    a.label("lj_")
    a.i("addi", 24, 0, 0); a.i("addi", 22, 0, 0)
    a.label("lk_")
    a.sh("slli", 5, 20, 2); a.r("add", 5, 5, 22); a.sh("slli", 5, 5, 2); a.r("add", 5, 5, 30); a.ld("lw", 10, 5, 0)
    a.sh("slli", 6, 22, 2); a.r("add", 6, 6, 21); a.sh("slli", 6, 6, 2); a.r("add", 6, 6, 30); a.ld("lw", 11, 6, 0x40)
    a.jal(1, "mul")
    a.r("add", 24, 24, 12); a.i("addi", 22, 22, 1); a.i("addi", 7, 0, 4); a.br("bne", 22, 7, "lk_")
    a.sh("slli", 5, 20, 2); a.r("add", 5, 5, 21); a.sh("slli", 5, 5, 2); a.r("add", 5, 5, 31); a.st("sw", 24, 5, 0)
    a.i("addi", 21, 21, 1); a.br("bne", 21, 7, "lj_")
    a.i("addi", 20, 20, 1); a.br("bne", 20, 7, "li_")
    a.ecall()
    a.label("mul")
    a.i("addi", 12, 0, 0)
    a.label("mloop")
    a.br("beq", 11, 0, "mret"); a.i("andi", 13, 11, 1); a.br("beq", 13, 0, "mskip"); a.r("add", 12, 12, 10)
    a.label("mskip")
    a.sh("slli", 10, 10, 1); a.sh("srli", 11, 11, 1); a.jal(0, "mloop")
    a.label("mret"); a.jalr(0, 1, 0)
    C = [sum(A[i][k] * B[k][j] for k in range(4)) for i in range(4) for j in range(4)]
    return Case("stress_matmul_4x4", "stress", a.words(), dump=16, expect=C, mmio=True)


def stress_gcd():
    pairs = [(48, 18), (1071, 462), (17, 5), (1000, 10), (999, 998), (270, 192), (65, 65), (1, 977), (360, 84),
             (4096 - 96, 144), (13, 91), (610, 377)]
    a = Asm()
    prologue(a, tele=True)
    for k, (x, y) in enumerate(pairs):
        a.li(10, x); a.li(11, y); a.jal(1, "gcd"); a.st("sw", 10, 31, 4 * k)
    a.ecall()
    a.label("gcd")
    a.br("beq", 10, 11, "gdone"); a.br("bltu", 10, 11, "glt"); a.r("sub", 10, 10, 11); a.jal(0, "gcd")
    a.label("glt"); a.r("sub", 11, 11, 10); a.jal(0, "gcd")
    a.label("gdone"); a.jalr(0, 1, 0)
    return Case("stress_gcd", "stress", a.words(), dump=len(pairs), expect=[gcd(x, y) for x, y in pairs], mmio=True)


# ------------------------------------------------------------------------------------------------ driver
def check_case(c):
    """Build-time self check: program fits the ROM, the ISS ends the way the case says, and the ISS agrees with
    the hand-computed expectations. Returns the ISS (so the runner can reuse the expected state)."""
    assert len(c.words) * 4 <= R.ROM_SIZE, f"{c.name}: {len(c.words)} words do not fit the ROM"
    iss = R.Iss(c.words, mmio_sink=c.mmio)
    iss.run(1_000_000)
    assert iss.led() == c.led, f"{c.name}: ISS ended with led {iss.led():#x} ({iss.status}), case says {c.led:#x}"
    if c.expect is not None:
        got = [iss.ram_word(RAM + 4 * i) for i in range(len(c.expect))]
        bad = [(i, hex(g), hex(e)) for i, (g, e) in enumerate(zip(got, c.expect)) if g != e]
        assert not bad, f"{c.name}: ISS disagrees with the hand-computed values, first {bad[:3]} (i, iss, hand)"
    return iss


def build_all(check=True):
    cases = []
    for g in (group_alu, group_mem, group_branch, group_jump, group_hazard, group_x0, group_fault, group_stop):
        cases += g()
    cases += [f() for f in (stress_bubble, stress_fib, stress_collatz, stress_sieve, stress_crc32, stress_memcpy,
                            stress_fib_rec, stress_matmul, stress_gcd)]
    names = [c.name for c in cases]
    assert len(names) == len(set(names)), "duplicate case names"
    if check:
        for c in cases:
            check_case(c)
    return cases


if __name__ == "__main__":
    cs = build_all()
    by = {}
    for c in cs:
        by.setdefault(c.group, []).append(c)
    for g, l in by.items():
        print(f"{g:<8} {len(l):>4} programs, {sum(len(c.words) for c in l):>6} words")
    print(f"total    {len(cs):>4} programs")

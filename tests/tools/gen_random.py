#!/usr/bin/env python3
"""Random RV32I program generator for the Zenith Core test suite.

Writes <out>/prog.hex (one 32-bit word per line, loadable by +ROM_HEX) and <out>/expected.txt (final state
according to the reference ISS in rv32.py). The program only uses RV32I, never faults, ends in ECALL, and keeps
every memory access inside a small RAM window at 0x2000 that the prologue zeroes first (so the result does not
depend on how the simulator initialises RAM).

Hazard stress: sources are biased towards recently written registers, loads are often followed by an immediate
use, branches are forward-only (no infinite loops), and JALR targets come from an AUIPC+ADDI pair.
"""
import argparse
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rv32 as R   # noqa: E402

WIN_WORDS = 64                  # RAM window, in words, starting at RAM_BASE
WIN_BYTES = WIN_WORDS * 4
BASE_REG = 31                   # holds RAM_BASE, never written by the body
SPECIAL = [0, 1, 2, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0xFFFFFFFE, 0x0000FFFF, 0xFFFF0000, 0x55555555, 0xAAAAAAAA]


class Gen:
    def __init__(self, seed):
        self.rnd = random.Random(seed)
        self.recent = []

    # register selection ------------------------------------------------------------------------------------
    def src(self):
        r = self.rnd.random()
        if r < 0.05:
            return 0
        if self.recent and r < 0.65:
            return self.rnd.choice(self.recent)
        return self.rnd.randint(1, 30)

    def dst(self):
        d = 0 if self.rnd.random() < 0.03 else self.rnd.randint(1, 30)
        if d:
            self.recent = (self.recent + [d])[-4:]
        return d

    def imm12(self):
        r = self.rnd.random()
        if r < 0.3:
            return self.rnd.randint(-8, 8)
        if r < 0.4:
            return self.rnd.choice([-2048, 2047, -1, 0, 1])
        return self.rnd.randint(-2048, 2047)

    # blocks: each is a list of words, or a one-tuple-list resolved after layout -----------------------------
    def block(self):
        r = self.rnd.random() * 100
        rnd = self.rnd
        if r < 28:
            name = rnd.choice(list(R.R_OPS))
            return [R.r_type(name, self.dst(), self.src(), self.src())]
        if r < 50:
            if rnd.random() < 0.3:
                name = rnd.choice(list(R.SH_OPS))
                return [R.shift_imm(name, self.dst(), self.src(), rnd.randint(0, 31))]
            name = rnd.choice(list(R.I_OPS))
            return [R.i_type(name, self.dst(), self.src(), self.imm12())]
        if r < 53:
            return [R.lui(self.dst(), rnd.getrandbits(20))]
        if r < 56:
            return [R.auipc(self.dst(), rnd.getrandbits(20))]
        if r < 68:
            return self.load_block(use_next=rnd.random() < 0.4)
        if r < 78:
            name = rnd.choice(list(R.STORES))
            size = {"sb": 1, "sh": 2, "sw": 4}[name]
            off = rnd.randrange(0, WIN_BYTES, size)
            return [R.store(name, self.src(), BASE_REG, off)]
        if r < 90:
            return [("BR", rnd.choice(list(R.BRANCHES)), self.src(), self.src(), rnd.randint(0, 3))]
        if r < 95:
            return [("JAL", self.dst(), rnd.randint(0, 3))]
        return [("JALR", self.dst(), rnd.randint(1, 30), rnd.randint(0, 3))]

    def load_block(self, use_next):
        name = self.rnd.choice(list(R.LOADS))
        size = {"lb": 1, "lh": 2, "lw": 4, "lbu": 1, "lhu": 2}[name]
        off = self.rnd.randrange(0, WIN_BYTES, size)
        rd = self.dst()
        out = [R.load(name, rd, BASE_REG, off)]
        if use_next and rd:          # load-use hazard: consume the loaded value right away
            op = self.rnd.choice(list(R.R_OPS))
            out.append(R.r_type(op, self.dst(), rd, self.src()) if self.rnd.random() < 0.5
                       else R.r_type(op, self.dst(), self.src(), rd))
        return out


def _size(b):
    if isinstance(b[0], tuple):
        return 3 if b[0][0] == "JALR" else 1
    return len(b)


def build(seed, n_blocks):
    g = Gen(seed)
    pro = [R.lui(BASE_REG, R.RAM_BASE >> 12)]
    pro += [R.store("sw", 0, BASE_REG, 4 * i) for i in range(WIN_WORDS)]       # zero the window
    for r in range(1, 31):                                                     # random initial register values
        val = g.rnd.choice(SPECIAL) if g.rnd.random() < 0.25 else g.rnd.getrandbits(32)
        pro += R.li32(r, val)
    blocks = [g.block() for _ in range(n_blocks)]
    blocks.append([R.ECALL])

    starts, pos = [], len(pro)           # word index where each block starts
    for b in blocks:
        starts.append(pos)
        pos += _size(b)
    words = list(pro)
    last = len(blocks) - 1
    for i, b in enumerate(blocks):
        if not isinstance(b[0], tuple):
            words += b
            continue
        kind = b[0][0]
        tgt_blk = min(i + 1 + b[0][-1], last)
        here = starts[i]
        if kind == "BR":
            _, name, rs1, rs2, _k = b[0]
            words.append(R.branch(name, rs1, rs2, 4 * (starts[tgt_blk] - here)))
        elif kind == "JAL":
            _, rd, _k = b[0]
            words.append(R.jal(rd, 4 * (starts[tgt_blk] - here)))
        else:
            _, rd, tmp, _k = b[0]
            words += [R.auipc(tmp, 0), R.i_type("addi", tmp, tmp, 4 * (starts[tgt_blk] - here)),
                      R.jalr(rd, tmp, 0)]
    return words


def write_case(seed, n_blocks, out):
    """Generate one test case into directory `out`; returns the ISS status ("stop" when the program is sound)."""
    words = build(seed, n_blocks)
    os.makedirs(out, exist_ok=True)
    R.write_hex(os.path.join(out, "prog.hex"), words)
    iss = R.Iss(words)
    status = iss.run()
    mem = [iss.ram_word(R.RAM_BASE + 4 * i) for i in range(WIN_WORDS)]
    with open(os.path.join(out, "expected.txt"), "w") as f:
        f.write(R.format_result(status, iss.regs, mem, R.RAM_BASE))
    return status, len(words), iss.retired


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--blocks", type=int, default=300)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    status, n, retired = write_case(a.seed, a.blocks, a.out)
    print(f"seed {a.seed}: {n} words, ISS {status}, {retired} retired")
    return 0 if status == "stop" else 1


if __name__ == "__main__":
    sys.exit(main())

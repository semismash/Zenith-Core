"""Tiny label-resolving assembler on top of the rv32.py encoder (used by the directed and stress tests).

Every method appends exactly one word except li(), which appends one or two. Branch / jump targets are either a
label name (str) or an int, which is a byte offset relative to that instruction. Labels may be used before they are
defined; words() resolves everything.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rv32 as R   # noqa: E402

M32 = R.M32


class Asm:
    def __init__(self):
        self.items = []      # int (final word) or tuple (needs label resolution)
        self.labels = {}

    # -- position / labels
    def here(self):
        return 4 * len(self.items)

    def label(self, name):
        assert name not in self.labels, f"duplicate label {name}"
        self.labels[name] = self.here()

    def raw(self, *words):
        self.items.extend(w & M32 for w in words)

    # -- encoders (same names as rv32.py)
    def r(self, op, rd, rs1, rs2):
        self.items.append(R.r_type(op, rd, rs1, rs2))

    def i(self, op, rd, rs1, imm):
        self.items.append(R.i_type(op, rd, rs1, imm))

    def sh(self, op, rd, rs1, shamt):
        self.items.append(R.shift_imm(op, rd, rs1, shamt))

    def ld(self, op, rd, rs1, imm):
        self.items.append(R.load(op, rd, rs1, imm))

    def st(self, op, rs2, rs1, imm):
        self.items.append(R.store(op, rs2, rs1, imm))

    def lui(self, rd, imm20):
        self.items.append(R.lui(rd, imm20))

    def auipc(self, rd, imm20):
        self.items.append(R.auipc(rd, imm20))

    def li(self, rd, val):
        self.items.extend(R.li32(rd, val))

    def nop(self, n=1):
        self.items.extend([R.NOP] * n)

    def mv(self, rd, rs):
        self.i("addi", rd, rs, 0)

    def ecall(self):
        self.items.append(R.ECALL)

    def ebreak(self):
        self.items.append(R.EBREAK)

    # -- control flow with labels
    def br(self, op, rs1, rs2, target):
        self.items.append(("br", op, rs1, rs2, target))

    def jal(self, rd, target):
        self.items.append(("jal", rd, target))

    def jalr(self, rd, rs1, imm=0):
        self.items.append(R.jalr(rd, rs1, imm))

    def jalr_to(self, rd, rs1, target, base):
        """jalr whose immediate is addr(target) - addr(base): rs1 must hold the address of `base`
        (typically set by an `auipc rs1, 0` placed at label `base`)."""
        self.items.append(("jalr", rd, rs1, target, base))

    # -- resolution
    def words(self):
        out = []
        for idx, it in enumerate(self.items):
            pc = 4 * idx
            if isinstance(it, int):
                out.append(it)
                continue

            def rel(t):
                return (self.labels[t] - pc) if isinstance(t, str) else t

            if it[0] == "br":
                out.append(R.branch(it[1], it[2], it[3], rel(it[4])))
            elif it[0] == "jal":
                out.append(R.jal(it[1], rel(it[2])))
            elif it[0] == "jalr":
                tgt = self.labels[it[3]] if isinstance(it[3], str) else it[3]
                base = self.labels[it[4]] if isinstance(it[4], str) else it[4]
                out.append(R.jalr(it[1], it[2], tgt - base))
            else:
                raise AssertionError(it)
        return out

#!/usr/bin/env python3
"""Self-tests for the Python side of the suite (encoder, ISS, generator). Run: python3 tests/tools/test_rv32.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rv32 as R          # noqa: E402
import gen_random as G    # noqa: E402


def run(words, **kw):
    iss = R.Iss(words)
    iss.run(**kw)
    return iss


class Encoder(unittest.TestCase):
    def test_known_encodings(self):      # values taken from the RISC-V spec / common assembler output
        self.assertEqual(R.i_type("addi", 1, 0, 1), 0x00100093)
        self.assertEqual(R.r_type("add", 3, 1, 2), 0x002081B3)
        self.assertEqual(R.r_type("sub", 5, 6, 7), 0x407302B3)
        self.assertEqual(R.load("lw", 5, 6, 4), 0x00432283)
        self.assertEqual(R.store("sw", 5, 6, 4), 0x00532223)
        self.assertEqual(R.branch("beq", 1, 2, 8), 0x00208463)
        self.assertEqual(R.jal(0, 0), 0x0000006F)
        self.assertEqual(R.jalr(0, 1, 0), 0x00008067)          # ret
        self.assertEqual(R.lui(31, 2), 0x00002FB7)
        self.assertEqual(R.NOP, 0x00000013)
        self.assertEqual(R.ECALL, 0x00000073)
        self.assertEqual(R.EBREAK, 0x00100073)

    def test_li32_roundtrip(self):
        for v in [0, 1, 0x7FF, 0x800, 0xFFF, 0x1000, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0xDEADBEEF, 0x12345FFF]:
            iss = run(R.li32(5, v) + [R.ECALL])
            self.assertEqual(iss.regs[5], v, hex(v))


class IssSemantics(unittest.TestCase):
    def setUp(self):
        self.E = [R.ECALL]

    def test_arith_wraps_and_x0(self):
        p = R.li32(1, 0xFFFFFFFF) + [R.i_type("addi", 2, 1, 1), R.i_type("addi", 0, 1, 5)] + self.E
        iss = run(p)
        self.assertEqual(iss.regs[2], 0)
        self.assertEqual(iss.regs[0], 0)

    def test_shifts_and_compares(self):
        p = (R.li32(1, 0x80000000) + R.li32(2, 4) +
             [R.r_type("sra", 3, 1, 2), R.r_type("srl", 4, 1, 2), R.r_type("sll", 5, 2, 2),
              R.r_type("slt", 6, 1, 2), R.r_type("sltu", 7, 1, 2),
              R.shift_imm("srai", 8, 1, 31), R.i_type("sltiu", 9, 0, -1), R.i_type("slti", 10, 1, 0)] + self.E)
        iss = run(p)
        self.assertEqual(iss.regs[3], 0xF8000000)
        self.assertEqual(iss.regs[4], 0x08000000)
        self.assertEqual(iss.regs[5], 64)
        self.assertEqual((iss.regs[6], iss.regs[7]), (1, 0))
        self.assertEqual(iss.regs[8], 0xFFFFFFFF)
        self.assertEqual(iss.regs[9], 1)          # 0 < 0xFFFFFFFF unsigned
        self.assertEqual(iss.regs[10], 1)         # INT_MIN < 0 signed

    def test_loads_stores(self):
        p = (R.li32(1, R.RAM_BASE) + R.li32(2, 0x8081F2F3) +
             [R.store("sw", 2, 1, 0), R.load("lb", 3, 1, 0), R.load("lbu", 4, 1, 0), R.load("lh", 5, 1, 2),
              R.load("lhu", 6, 1, 2), R.load("lw", 7, 1, 0), R.store("sb", 0, 1, 1), R.load("lw", 8, 1, 0),
              R.store("sh", 0, 1, 2), R.load("lw", 9, 1, 0)] + self.E)
        iss = run(p)
        self.assertEqual(iss.regs[3], 0xFFFFFFF3)
        self.assertEqual(iss.regs[4], 0xF3)
        self.assertEqual(iss.regs[5], 0xFFFF8081)
        self.assertEqual(iss.regs[6], 0x8081)
        self.assertEqual(iss.regs[7], 0x8081F2F3)
        self.assertEqual(iss.regs[8], 0x8081 << 16 | 0x00F3)
        self.assertEqual(iss.regs[9], 0x000000F3)

    def test_branches(self):
        for name, a, b, taken in [("beq", 1, 1, 1), ("beq", 1, 2, 0), ("bne", 1, 2, 1), ("blt", -1, 1, 1),
                                  ("bltu", -1, 1, 0), ("bge", -1, 1, 0), ("bgeu", -1, 1, 1), ("bge", 3, 3, 1)]:
            p = R.li32(1, a) + R.li32(2, b) + [R.branch(name, 1, 2, 8), R.i_type("addi", 3, 0, 1), R.ECALL]
            iss = run(p)
            self.assertEqual(iss.regs[3], 0 if taken else 1, (name, a, b))

    def test_jalr_clears_bit0_and_links(self):
        p = [R.jal(1, 8), R.NOP, R.i_type("addi", 2, 0, 21), R.jalr(3, 2, 0), R.NOP, R.NOP, R.ECALL]
        iss = run(p)                                # 8: addi x2=21 ; 12: jalr -> 20 ; 20: ecall
        self.assertEqual(iss.status, "stop")
        self.assertEqual(iss.regs[1], 4)
        self.assertEqual(iss.regs[3], 16)

    def test_faults(self):
        self.assertIn("illegal", run([0x00000000]).status)
        self.assertIn("illegal", run([0x02208033]).status)                       # MUL is not RV32I
        self.assertIn("misaligned", run(R.li32(1, R.RAM_BASE + 2) + [R.load("lw", 2, 1, 0)]).status)
        self.assertIn("ROM", run([R.store("sw", 0, 0, 0)]).status)
        self.assertIn("unmapped", run(R.li32(1, 0x80000000) + [R.load("lw", 2, 1, 0)]).status)
        self.assertIn("misaligned fetch", run([R.jal(0, 2)]).status)

    def test_fence_is_nop(self):
        self.assertEqual(run([0x0FF0000F, R.ECALL]).status, "stop")


class Generator(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(G.build(7, 300), G.build(7, 300))
        self.assertNotEqual(G.build(7, 300), G.build(8, 300))

    def test_many_seeds_run_clean_and_fit_rom(self):
        kinds = set()
        for seed in range(400):
            words = G.build(seed, 300)
            self.assertLessEqual(len(words) * 4, R.ROM_SIZE, seed)
            iss = run(words)
            self.assertEqual(iss.status, "stop", (seed, iss.status))
            for w in words:
                kinds.add(w & 0x7F)
        # LUI AUIPC JAL JALR BRANCH LOAD STORE OP-IMM OP SYSTEM
        self.assertTrue({0x37, 0x17, 0x6F, 0x67, 0x63, 0x03, 0x23, 0x13, 0x33, 0x73} <= kinds)

    def test_result_roundtrip(self):
        iss = run(G.build(3, 100))
        mem = [iss.ram_word(R.RAM_BASE + 4 * i) for i in range(G.WIN_WORDS)]
        text = R.format_result("stop", iss.regs, mem, R.RAM_BASE)
        sc, regs, m = R.parse_result(text)
        self.assertEqual(sc["status"], "stop")
        self.assertEqual([regs[i] for i in range(1, 32)], iss.regs[1:])
        self.assertEqual(len(m), G.WIN_WORDS)


if __name__ == "__main__":
    unittest.main(verbosity=1)

#!/usr/bin/env python3
"""Self-tests for asm.py and gen_directed.py (no RTL involved)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_directed as G   # noqa: E402
import rv32 as R           # noqa: E402
from asm import Asm        # noqa: E402


class AsmTests(unittest.TestCase):
    def test_labels_forward_and_backward(self):
        a = Asm()
        a.label("top")
        a.br("beq", 0, 0, "end")        # +8
        a.jal(0, "top")                 # -4
        a.label("end")
        a.ecall()
        w = a.words()
        self.assertEqual(w[0], R.branch("beq", 0, 0, 8))
        self.assertEqual(w[1], R.jal(0, -4))

    def test_jalr_to(self):
        a = Asm()
        a.label("base")
        a.auipc(5, 0)
        a.jalr_to(0, 5, "tgt", "base")
        a.nop()
        a.label("tgt")
        a.ecall()
        self.assertEqual(a.words()[1], R.jalr(0, 5, 12))

    def test_runs_on_iss(self):
        a = Asm()
        a.i("addi", 5, 0, 3)
        a.label("l")
        a.i("addi", 5, 5, -1)
        a.br("bne", 5, 0, "l")
        a.ecall()
        iss = R.Iss(a.words())
        self.assertEqual(iss.run(), "stop")
        self.assertEqual(iss.regs[5], 0)


class IssFaultTests(unittest.TestCase):
    def run_words(self, words, **kw):
        iss = R.Iss(words, **kw)
        iss.run()
        return iss

    def test_fault_kinds(self):
        self.assertEqual(self.run_words([0]).led(), R.LED_ILLEGAL)
        self.assertEqual(self.run_words([R.load("lw", 5, 0, 1)]).led(), R.LED_DATA)
        self.assertEqual(self.run_words([R.store("sw", 0, 0, 0)]).led(), R.LED_DATA)
        self.assertEqual(self.run_words(R.li32(5, 0x40000) + [R.jalr(0, 5, 0)]).led(), R.LED_FETCH)
        self.assertEqual(self.run_words([R.ECALL]).led(), R.LED_STOP)

    def test_halfword_rule(self):
        # Zenith: a halfword may sit at byte offset 0, 1, 2 of a word; offset 3 would cross the word and faults
        for off, led in ((0, R.LED_STOP), (1, R.LED_STOP), (2, R.LED_STOP), (3, R.LED_DATA)):
            w = R.li32(5, R.RAM_BASE + off) + [R.load("lhu", 6, 5, 0), R.ECALL]
            self.assertEqual(self.run_words(w).led(), led, off)
        self.assertEqual(self.run_words(R.li32(5, R.RAM_BASE + 1) + [R.load("lw", 6, 5, 0), R.ECALL]).led(), R.LED_DATA)

    def test_mmio_sink(self):
        w = [R.lui(5, 0x80001), R.i_type("addi", 6, 0, 2), R.store("sw", 6, 5, 0), R.load("lw", 7, 5, 0), R.ECALL]
        self.assertEqual(self.run_words(w, mmio_sink=True).regs[7], 2)
        self.assertEqual(self.run_words(w).led(), R.LED_DATA)


class DirectedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = G.build_all()          # build_all() already cross-checks every case with the ISS

    def test_names_unique_and_portable(self):
        names = [c.name for c in self.cases]
        self.assertEqual(len(names), len(set(names)))
        for n in names:
            self.assertRegex(n, r"^[A-Za-z0-9_]+$")

    def test_fit_rom_and_window(self):
        for c in self.cases:
            self.assertLessEqual(len(c.words) * 4, R.ROM_SIZE, c.name)
            self.assertTrue(0 < c.dump <= 512, c.name)

    def test_deterministic(self):
        again = G.build_all(check=False)
        self.assertEqual([c.words for c in self.cases], [c.words for c in again])

    def test_every_group_present(self):
        groups = {c.group for c in self.cases}
        self.assertEqual(groups, {"alu", "mem", "branch", "jump", "hazard", "x0", "fault", "stop", "stress"})

    def test_hand_oracle_catches_a_wrong_iss(self):
        c = next(c for c in self.cases if c.name == "alu_rr_0")
        bad = G.Case(c.name, c.group, c.words, dump=c.dump, expect=[0] * len(c.expect))
        with self.assertRaises(AssertionError):
            G.check_case(bad)


if __name__ == "__main__":
    unittest.main(verbosity=1)

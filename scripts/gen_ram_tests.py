#!/usr/bin/env python3
"""Generates two RAM tile-boundary tests for Zenith Core (see usage in the chat).
  ram_pat.s       data test: word k = hash(k), word 0 is `ret`. Tests the D-port write/read path.
  ram_straight.s  fetch test: straight-line addi chain with position-dependent immediates. Tests the I-port path.
Writes the files into the output dir given as argv[1] and prints the expected values."""
import sys, os
M = 0xFFFFFFFF
out = sys.argv[1]
os.makedirs(out, exist_ok=True)
RAM_BASE = 0x2000
MAX_WORDS = (126968 - 8) // 4          # leave room for the 8-byte jump-back tail

# ---- data pattern ----
NW = int(sys.argv[2]) if len(sys.argv) > 2 else MAX_WORDS
NW = min(NW, MAX_WORDS)
def w(k): return (k * 0x9E3779B1 + 0x7F4A7C15) & M
with open(os.path.join(out, "ram_pat.s"), "w") as f:
    f.write(".text\n.global _start\n_start:\n\tret\n")
    for k in range(1, NW):
        f.write(f"\t.word 0x{w(k):08X}\n")
print(f"ram_pat.s: {NW} words ({NW*4} bytes). Expected words around each 4 KiB boundary (address: value):")
for b in range(RAM_BASE + 0x1000, RAM_BASE + NW * 4, 0x1000):
    for a in (b - 4, b):
        k = (a - RAM_BASE) // 4
        v = 0x00008067 if k == 0 else w(k)
        print(f"  0x{a:08X}: 0x{v:08X}")
    if b > RAM_BASE + 0x4000: print("  ... (only the first boundaries are listed)"); break

# ---- straight-line fetch test ----
NI = int(sys.argv[3]) if len(sys.argv) > 3 else 31000
NI = min(NI, MAX_WORDS - 1)
tot = 0
with open(os.path.join(out, "ram_straight.s"), "w") as f:
    f.write(".text\n.global _start\n_start:\n\tmv x5, x0\n")
    for k in range(NI):
        imm = (k * 37) % 2000 + 1              # 1..2000, fits addi's 12-bit signed immediate, changes every instruction
        tot = (tot + imm) & M
        f.write(f"\taddi x5, x5, {imm}\n")
    f.write("\tret\n")
print(f"ram_straight.s: {NI} instructions, expected x5 (t0) in the register dump = 0x{tot:08X}")

"""RV32I encoder and reference instruction-set simulator (ISS) for the Zenith Core test suite.

Memory map modelled (matches src/design/rv32i.sv):
  ROM  0x00000000 - 0x00001FFF  read-only (a store here is a data fault)
  RAM  0x00002000 - 0x00021FFF
Everything else is "unmapped" (MMIO is not modelled; tests that touch it are system tests, not ISS tests).

Zenith specifics mirrored here: a word access that is not 4-aligned and a halfword at byte offset 3 fault, a word of zeros is an illegal
instruction, ECALL/EBREAK stop the CPU, and FENCE is a no-op. Faults end the run with a reason string.
"""

M32 = 0xFFFFFFFF
ROM_BASE, ROM_SIZE = 0x0000_0000, 0x2000
RAM_BASE, RAM_SIZE = 0x0000_2000, 0x2_0000


def sext(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


# ----------------------------------------------------------------------------------------------- encoder
def _r(f7, rs2, rs1, f3, rd, op):
    return ((f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op) & M32


def _i(imm, rs1, f3, rd, op):
    assert -2048 <= imm <= 2047, f"I-imm out of range: {imm}"
    return (((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op) & M32


def _s(imm, rs2, rs1, f3, op=0x23):
    assert -2048 <= imm <= 2047, f"S-imm out of range: {imm}"
    imm &= 0xFFF
    return (((imm >> 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | ((imm & 0x1F) << 7) | op) & M32


def _b(imm, rs2, rs1, f3):
    assert imm % 2 == 0 and -4096 <= imm <= 4094, f"B-imm out of range: {imm}"
    imm &= 0x1FFF
    return (((imm >> 12) << 31) | (((imm >> 5) & 0x3F) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12)
            | (((imm >> 1) & 0xF) << 8) | (((imm >> 11) & 1) << 7) | 0x63) & M32


def _u(imm20, rd, op):
    return (((imm20 & 0xFFFFF) << 12) | (rd << 7) | op) & M32


def _j(imm, rd):
    assert imm % 2 == 0 and -(1 << 20) <= imm < (1 << 20), f"J-imm out of range: {imm}"
    imm &= 0x1FFFFF
    return (((imm >> 20) << 31) | (((imm >> 1) & 0x3FF) << 21) | (((imm >> 11) & 1) << 20)
            | (((imm >> 12) & 0xFF) << 12) | (rd << 7) | 0x6F) & M32


R_OPS = {  # name: (funct7, funct3)
    "add": (0x00, 0), "sub": (0x20, 0), "sll": (0x00, 1), "slt": (0x00, 2), "sltu": (0x00, 3),
    "xor": (0x00, 4), "srl": (0x00, 5), "sra": (0x20, 5), "or": (0x00, 6), "and": (0x00, 7),
}
I_OPS = {"addi": 0, "slti": 2, "sltiu": 3, "xori": 4, "ori": 6, "andi": 7}
SH_OPS = {"slli": (0x00, 1), "srli": (0x00, 5), "srai": (0x20, 5)}
LOADS = {"lb": 0, "lh": 1, "lw": 2, "lbu": 4, "lhu": 5}
STORES = {"sb": 0, "sh": 1, "sw": 2}
BRANCHES = {"beq": 0, "bne": 1, "blt": 4, "bge": 5, "bltu": 6, "bgeu": 7}

NOP = 0x00000013
ECALL = 0x00000073
EBREAK = 0x00100073


def r_type(name, rd, rs1, rs2):
    f7, f3 = R_OPS[name]
    return _r(f7, rs2, rs1, f3, rd, 0x33)


def i_type(name, rd, rs1, imm):
    return _i(imm, rs1, I_OPS[name], rd, 0x13)


def shift_imm(name, rd, rs1, shamt):
    f7, f3 = SH_OPS[name]
    assert 0 <= shamt < 32
    return _r(f7, shamt, rs1, f3, rd, 0x13)


def load(name, rd, rs1, imm):
    return _i(imm, rs1, LOADS[name], rd, 0x03)


def store(name, rs2, rs1, imm):
    return _s(imm, rs2, rs1, STORES[name])


def branch(name, rs1, rs2, imm):
    return _b(imm, rs2, rs1, BRANCHES[name])


def lui(rd, imm20):
    return _u(imm20, rd, 0x37)


def auipc(rd, imm20):
    return _u(imm20, rd, 0x17)


def jal(rd, imm):
    return _j(imm, rd)


def jalr(rd, rs1, imm):
    return _i(imm, rs1, 0, rd, 0x67)


def li32(rd, val):
    """lui + addi sequence that loads any 32-bit constant (a single addi when it fits 12 bits)."""
    val &= M32
    if -2048 <= sext(val, 32) <= 2047:
        return [i_type("addi", rd, 0, sext(val, 32))]
    lo = sext(val & 0xFFF, 12)
    hi = ((val - lo) & M32) >> 12
    out = [lui(rd, hi)]
    if lo:
        out.append(i_type("addi", rd, rd, lo))
    return out


# --------------------------------------------------------------------------------------------------- ISS
class Fault(Exception):
    """kind: 'fetch' | 'data' | 'illegal' (matches LED bits 1, 2, 3 of top.sv)."""

    def __init__(self, msg, kind="illegal"):
        super().__init__(msg)
        self.kind = kind


LED_STOP, LED_FETCH, LED_DATA, LED_ILLEGAL = 0x1, 0x2, 0x4, 0x8
MMIO_BASE, MMIO_SIZE = 0x8000_0000, 0x4000


class Iss:
    """Executes a program image placed at address 0 (ROM). Run with run()."""

    def __init__(self, words, mmio_sink=False):
        """mmio_sink: treat the first 16 KiB of the MMIO region as plain scratch memory (for programs that only
        poke the telemetry enable register; real MMIO behaviour is not modelled)."""
        if len(words) * 4 > ROM_SIZE:
            raise ValueError("program larger than ROM")
        self.mmio_sink = mmio_sink
        self.mmio = bytearray(MMIO_SIZE)
        self.fault_kind = None
        self.rom = bytearray(ROM_SIZE)
        for i, w in enumerate(words):
            self.rom[4 * i:4 * i + 4] = (w & M32).to_bytes(4, "little")
        self.ram = bytearray(RAM_SIZE)
        self.regs = [0] * 32
        self.pc = 0
        self.retired = 0
        self.status = "running"      # "stop" | "fault: <reason>" | "timeout"

    # -- memory
    def _region(self, addr, size, write):
        # Zenith: words must be 4-aligned; a halfword may sit at byte offset 0, 1 or 2 of a word (it just must not
        # cross a word boundary, i.e. offset 3 faults) - see lsu.sv
        if (size == 4 and addr & 3) or (size == 2 and addr & 3 == 3):
            raise Fault(f"misaligned {size}-byte access at {addr:#010x}", "data")
        if self.mmio_sink and MMIO_BASE <= addr and addr + size <= MMIO_BASE + MMIO_SIZE:
            return self.mmio, addr - MMIO_BASE
        if ROM_BASE <= addr and addr + size <= ROM_BASE + ROM_SIZE:
            if write:
                raise Fault(f"store to ROM at {addr:#010x}", "data")
            return self.rom, addr - ROM_BASE
        if RAM_BASE <= addr and addr + size <= RAM_BASE + RAM_SIZE:
            return self.ram, addr - RAM_BASE
        raise Fault(f"unmapped address {addr:#010x}", "data")

    def _read(self, addr, size):
        mem, off = self._region(addr, size, False)
        return int.from_bytes(mem[off:off + size], "little")

    def _write(self, addr, size, val):
        mem, off = self._region(addr, size, True)
        mem[off:off + size] = (val & ((1 << (8 * size)) - 1)).to_bytes(size, "little")

    def ram_word(self, addr):
        return int.from_bytes(self.ram[addr - RAM_BASE:addr - RAM_BASE + 4], "little")

    # -- execution
    def _set(self, rd, val):
        if rd:
            self.regs[rd] = val & M32

    def step(self):
        pc = self.pc
        if pc & 3:
            raise Fault(f"misaligned fetch at {pc:#010x}", "fetch")
        try:
            instr = self._read(pc, 4)
        except Fault:
            raise Fault(f"fetch fault at {pc:#010x}", "fetch")
        op = instr & 0x7F
        rd, f3 = (instr >> 7) & 0x1F, (instr >> 12) & 7
        rs1, rs2, f7 = (instr >> 15) & 0x1F, (instr >> 20) & 0x1F, instr >> 25
        a, b = self.regs[rs1], self.regs[rs2]
        sa, sb = sext(a, 32), sext(b, 32)
        nxt = (pc + 4) & M32
        i_imm = sext(instr >> 20, 12)

        if instr == 0:
            raise Fault("illegal instruction (zero word)")
        if op == 0x37:                                   # LUI
            self._set(rd, instr & 0xFFFFF000)
        elif op == 0x17:                                 # AUIPC
            self._set(rd, pc + (instr & 0xFFFFF000))
        elif op == 0x6F:                                 # JAL
            imm = sext(((instr >> 31) << 20) | (((instr >> 12) & 0xFF) << 12)
                       | (((instr >> 20) & 1) << 11) | (((instr >> 21) & 0x3FF) << 1), 21)
            self._set(rd, nxt)
            nxt = (pc + imm) & M32
        elif op == 0x67 and f3 == 0:                     # JALR
            tgt = (a + i_imm) & M32 & ~1
            self._set(rd, nxt)
            nxt = tgt
        elif op == 0x63 and f3 in (0, 1, 4, 5, 6, 7):    # branches
            imm = sext(((instr >> 31) << 12) | (((instr >> 7) & 1) << 11)
                       | (((instr >> 25) & 0x3F) << 5) | (((instr >> 8) & 0xF) << 1), 13)
            taken = {0: a == b, 1: a != b, 4: sa < sb, 5: sa >= sb, 6: a < b, 7: a >= b}[f3]
            if taken:
                nxt = (pc + imm) & M32
        elif op == 0x03 and f3 in (0, 1, 2, 4, 5):       # loads
            addr = (a + i_imm) & M32
            size = {0: 1, 1: 2, 2: 4, 4: 1, 5: 2}[f3]
            v = self._read(addr, size)
            if f3 in (0, 1):
                v = sext(v, 8 * size)
            self._set(rd, v)
        elif op == 0x23 and f3 in (0, 1, 2):             # stores
            imm = sext(((instr >> 25) << 5) | ((instr >> 7) & 0x1F), 12)
            self._write((a + imm) & M32, {0: 1, 1: 2, 2: 4}[f3], b)
        elif op == 0x13:                                 # OP-IMM
            if f3 == 0:
                r = a + i_imm
            elif f3 == 2:
                r = int(sa < i_imm)
            elif f3 == 3:
                r = int(a < (i_imm & M32))
            elif f3 == 4:
                r = a ^ (i_imm & M32)
            elif f3 == 6:
                r = a | (i_imm & M32)
            elif f3 == 7:
                r = a & (i_imm & M32)
            elif f3 == 1 and f7 == 0x00:
                r = a << rs2
            elif f3 == 5 and f7 == 0x00:
                r = a >> rs2
            elif f3 == 5 and f7 == 0x20:
                r = sa >> rs2
            else:
                raise Fault(f"illegal instruction {instr:#010x}")
            self._set(rd, r)
        elif op == 0x33 and (f7 == 0x00 or (f7 == 0x20 and f3 in (0, 5))):   # OP
            sh = b & 31
            if f3 == 0:
                r = a - b if f7 == 0x20 else a + b
            elif f3 == 1:
                r = a << sh
            elif f3 == 2:
                r = int(sa < sb)
            elif f3 == 3:
                r = int(a < b)
            elif f3 == 4:
                r = a ^ b
            elif f3 == 5:
                r = (sa >> sh) if f7 == 0x20 else (a >> sh)
            elif f3 == 6:
                r = a | b
            else:
                r = a & b
            self._set(rd, r)
        elif op == 0x0F and f3 == 0:                     # FENCE (no-op)
            pass
        elif instr in (ECALL, EBREAK):
            self.retired += 1
            self.status = "stop"
            return
        else:
            raise Fault(f"illegal instruction {instr:#010x}")
        self.pc = nxt
        self.retired += 1

    def run(self, max_steps=1_000_000):
        try:
            while self.status == "running":
                if self.retired >= max_steps:
                    self.status = "timeout"
                    break
                self.step()
        except Fault as e:
            self.status = f"fault: {e}"
            self.fault_kind = e.kind
        return self.status

    def led(self):
        """LED value the RTL shows at the end of the run (0 while running / timed out)."""
        if self.status == "stop":
            return LED_STOP
        return {"fetch": LED_FETCH, "data": LED_DATA, "illegal": LED_ILLEGAL}.get(self.fault_kind, 0)


# ----------------------------------------------------------------------------- result-file format (shared)
def format_result(status, regs, mem_words, base, extra=None):
    """Same text format the C++ harness writes, so expected and actual results can be compared line by line."""
    lines = [f"status {status}"]
    for k, v in (extra or {}).items():
        lines.append(f"{k} {v}")
    for i in range(1, 32):
        lines.append(f"x{i} {regs[i]:#010x}")
    for i, w in enumerate(mem_words):
        lines.append(f"m {base + 4 * i:#010x} {w:#010x}")
    return "\n".join(lines) + "\n"


def parse_result(text):
    """-> (dict of scalars, regs{1..31}, mem{addr: word})"""
    scalars, regs, mem = {}, {}, {}
    for line in text.splitlines():
        p = line.split()
        if not p:
            continue
        if p[0] == "m" and len(p) == 3:
            mem[int(p[1], 0)] = int(p[2], 0)
        elif p[0][0] == "x" and p[0][1:].isdigit() and len(p) == 2:
            regs[int(p[0][1:])] = int(p[1], 0)
        elif len(p) >= 2:
            scalars[p[0]] = " ".join(p[1:])
    return scalars, regs, mem


def read_hex(path):
    with open(path) as f:
        return [int(tok, 16) for line in f for tok in line.split("//")[0].split() if not tok.startswith("@")]


def write_hex(path, words):
    with open(path, "w") as f:
        f.write("".join(f"{w & M32:08x}\n" for w in words))

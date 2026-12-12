// Zenith Core - quiet, scriptable Verilator test harness (used by tests/run_all.py)
//
// Runs one program from the ROM (address 0) until STOP / HALT / cycle limit and writes a machine-readable
// result file. Unlike src/rtl_sim/sim_main.cpp it prints no per-cycle log and writes no waveform unless asked.
//
// Plusargs:
//   +ROM_HEX=<file>      program image, one 32-bit hex word per line (read by rom.sv through $readmemh)
//   +RESULT=<file>       result file to write (default: stdout)
//   +MAX_CYCLES=<n>      cycle limit (default 200000)
//   +DUMP_BASE=<addr>    first RAM address to dump (default 0x2000)
//   +DUMP_WORDS=<n>      number of RAM words to dump (default 64)
//   +TRACE=<file.vcd>    optional waveform
//
// Result file (same format as tests/tools/rv32.py): "key value" lines, then x1..x31, then "m <addr> <word>".
// Exit code: 0 clean STOP, 1 HALT or any fault LED, 2 cycle limit, 3 usage / load error.
//
// Internal signals are reached through DUT->rootp->top__DOT__<name> (needs --public-flat-rw, as in the makefile).

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <vector>
#include <verilated.h>
#include <verilated_vcd_c.h>
#include "Vtop.h"
#include "Vtop___024root.h"

constexpr size_t   ROM_SIZE_BYTES = 8192;      // must match rv32i.sv / rom.sv
constexpr uint32_t RAM_BASE       = 0x2000;
constexpr size_t   RAM_WORDS      = 131072 / 4;
constexpr unsigned RESET_CYCLES   = 4;

double sc_time_stamp() { return 0; }

#if defined(_WIN32)
// same workaround as src/rtl_sim/sim_main.cpp (MSYS2 link issue)
namespace std { namespace __cxx11 { template class basic_string<char>; } }
#endif

static std::string plusarg(const char* name) {
    const char* m = Verilated::commandArgsPlusMatch(name);   // returns "+NAME=value", buffer is reused: copy now
    if (!m || !m[0]) return "";
    const std::string s(m);
    const auto eq = s.find('=');
    return eq == std::string::npos ? std::string("1") : s.substr(eq + 1);
}

static uint64_t plusarg_u64(const char* name, uint64_t def) {
    const std::string v = plusarg(name);
    return v.empty() ? def : std::stoull(v, nullptr, 0);
}

static bool load_hex_words(const std::string& path, std::vector<uint32_t>& words) {
    std::ifstream f(path);
    if (!f.is_open()) return false;
    std::string line;
    while (std::getline(f, line)) {
        const auto c = line.find("//");
        if (c != std::string::npos) line.erase(c);
        std::istringstream ss(line);
        std::string tok;
        while (ss >> tok) {
            if (tok[0] == '@') continue;
            words.push_back(static_cast<uint32_t>(std::stoul(tok, nullptr, 16)));
        }
    }
    return true;
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);

    const std::string hex_path    = plusarg("ROM_HEX");
    const std::string result_path = plusarg("RESULT");
    const std::string trace_path  = plusarg("TRACE");
    const uint64_t    max_cycles  = plusarg_u64("MAX_CYCLES", 200000);
    const uint32_t    dump_base   = static_cast<uint32_t>(plusarg_u64("DUMP_BASE", RAM_BASE));
    const uint32_t    dump_words  = static_cast<uint32_t>(plusarg_u64("DUMP_WORDS", 64));

    if (hex_path.empty()) {
        std::cerr << "[HARNESS] usage: +ROM_HEX=<file> [+RESULT=<file> +MAX_CYCLES=n +DUMP_BASE=a +DUMP_WORDS=n +TRACE=f]\n";
        return 3;
    }
    std::vector<uint32_t> words;
    if (!load_hex_words(hex_path, words)) { std::cerr << "[HARNESS] cannot open " << hex_path << "\n"; return 3; }
    if (words.size() * 4 > ROM_SIZE_BYTES) { std::cerr << "[HARNESS] program larger than the ROM\n"; return 3; }
    if (dump_base < RAM_BASE || (dump_base - RAM_BASE) / 4 + dump_words > RAM_WORDS || (dump_base & 3)) {
        std::cerr << "[HARNESS] dump window outside RAM or unaligned\n";
        return 3;
    }

    if (!trace_path.empty()) Verilated::traceEverOn(true);   // must precede model construction
    auto DUT = std::make_unique<Vtop>();
    std::unique_ptr<VerilatedVcdC> trace;
    if (!trace_path.empty()) {
        trace = std::make_unique<VerilatedVcdC>();
        DUT->trace(trace.get(), 99);
        trace->open(trace_path.c_str());
    }
    Vtop___024root& r = *DUT->rootp;

    uint64_t sim_time = 0;
    auto tick = [&]() {                  // one clock period, leaves clk high
        DUT->clk = 0; DUT->eval(); if (trace) trace->dump(sim_time++);
        DUT->clk = 1; DUT->eval(); if (trace) trace->dump(sim_time++);
    };

    DUT->i_rx  = 1;                      // UART idles high
    DUT->rst_n = 0;
    DUT->clk   = 0;
    DUT->eval();                         // runs the initial blocks ($readmemh in rom.sv)
    if (trace) trace->dump(sim_time++);
    for (unsigned i = 0; i < RESET_CYCLES; ++i) tick();
    DUT->rst_n = 1;
    for (unsigned guard = 0; !r.top__DOT__core_rst_n && guard < 16; ++guard) tick();
    if (!r.top__DOT__core_rst_n) { std::cerr << "[HARNESS] core_rst_n never released\n"; return 3; }

    uint64_t cycles = 0;
    bool timed_out = false;
    while (!Verilated::gotFinish() && !r.top__DOT__halt && !r.top__DOT__stop) {
        if (cycles >= max_cycles) { timed_out = true; break; }
        tick();
        cycles++;
    }

    const bool halted  = r.top__DOT__halt;
    const bool stopped = r.top__DOT__stop;
    const unsigned led = DUT->led;                       // [0] stop, [1] instr fault, [2] data fault, [3] illegal
    const bool any_fault = (led & 0xE) != 0;
    const char* status = halted ? "halt" : stopped ? "stop" : timed_out ? "timeout" : "finished";

    std::ostringstream o;
    char buf[64];
    auto hex = [&](uint32_t v) { std::snprintf(buf, sizeof buf, "0x%08x", static_cast<unsigned>(v)); return std::string(buf); };
    o << "status " << status << "\n";
    o << "led " << hex(led) << "\n";
    o << "cycles " << std::dec << cycles << "\n";
    o << "last_fetch " << hex(r.top__DOT__if_araddr) << "\n";
    // telemetry counters only count while the program switched them on (MMIO 0x80001000 bit 1)
    o << "tele_instr " << r.top__DOT__u_cpu__DOT__meta_instr_count << "\n";
    o << "tele_stall " << r.top__DOT__u_cpu__DOT__meta_stall_count << "\n";
    o << "tele_luse " << r.top__DOT__u_cpu__DOT__meta_l_use_count << "\n";
    o << "tele_flush " << r.top__DOT__u_cpu__DOT__meta_br_flush_count << "\n";
    for (int i = 1; i < 32; ++i) o << "x" << i << " " << hex(r.top__DOT__u_cpu__DOT__u_reg_file__DOT__registers[i]) << "\n";
    for (uint32_t i = 0; i < dump_words; ++i) {
        const uint32_t addr = dump_base + 4 * i;
        o << "m " << hex(addr) << " " << hex(r.top__DOT__u_mem__DOT__u_ram__DOT__container[(addr - RAM_BASE) / 4]) << "\n";
    }

    if (result_path.empty()) std::cout << o.str();
    else {
        std::ofstream f(result_path);
        if (!f.is_open()) { std::cerr << "[HARNESS] cannot write " << result_path << "\n"; return 3; }
        f << o.str();
    }

    if (trace) trace->close();
    DUT->final();
    if (halted || any_fault) return 1;
    if (timed_out) return 2;
    return 0;
}

// AUTO-GENERATED from messages.toml by embed_messages.py. DO NOT EDIT.
#pragma once
#include <string_view>

namespace messages_embed {

inline constexpr std::string_view messages_toml = R"zmsg0(# Zenith Core BIOS CLI - every string the shell prints.
# Embedded into the binary at build time (scripts/embed_messages.py), parsed with toml++ at startup.
# {} placeholders follow std::format rules ({:02X} = 2 digit hex, {:.2f} = 2 decimals ...).
# Keep the number of {} the same when editing, a message whose arguments don't fit is printed raw.

[prompt]
input = ">> "

[marker]
bios_state = "[BIOS STATE] "
from_bios = "[FROM BIOS] "

[word]
on = "on"
off = "off"
unknown = "unknown"

[state]
idle = "Idle"
message = "Message Display"
self_test = "Self Test"
telemetry = "Telemetry"
memory = "Memory Dump / Program Verify"
connection = "Connection Attempt"
program_load = "Program Load"
program_exec = "Program Execution"
program_done = "Program Execution Finished"
device_data = "Device Data Display"
error = "Error"
post_fail_idle = "Limited POST-fail Idle"
unknown = "Unknown (0x{:02X})"

[bios_error]
format = "[BIOS ERROR] 0x{:02X} 0x{:02X}: {}"
format_single = "[BIOS ERROR] 0x{:02X}: {}"
msg_get_too_big = "Message too big on receive (empty or above the 256 byte echo buffer)"
msg_put_too_big = "Message too big on transmit"
msg_unverified = "Message unverified (0x3D missing after 0x3A)"
self_test = "Self test error"
tele_unverified = "Telemetry unverified (closing 0x7A not received within 4 parameters)"
tele_param = "Invalid telemetry parameter"
tele_arg = "Invalid telemetry argument"
mem_bounds = "Memory access out of bounds"
conn_invalid = "Connection invalid (ACK not received)"
conn_timeout = "Connection timeout (no ACK in time)"
prg_unverified = "No validly loaded program"
prg_param = "Invalid program parameter (or offset outside program space, or size 0)"
prg_arg = "Invalid program argument"
prg_too_big = "Program too big"
prg_offset_unaligned = "Program offset not a multiple of 4"
prg_size_unaligned = "Program size not a multiple of 4"
device_data = "Device data error"
critical = "Critical BIOS error, the BIOS reset itself (telemetry off, program invalid)"
bios_timeout = "BIOS timeout (a byte expected mid-command did not arrive in time)"
bios_cmd_invalid = "Invalid command (unknown byte while idle)"
unknown = "Unknown error code"

[client]
cooldown_start = "BIOS cooling down..."
cooldown_end = "BIOS ready."
cooldown_fallback = "Warning: no ready signal from the BIOS, cooldown ended by timer"
timeout = "Error: no response from the BIOS (timed out)"
protocol_mismatch = "Error: unexpected byte 0x{:02X} from the BIOS, command aborted"
unsolicited = "Unexpected byte from the BIOS: 0x{:02X}"
reboot = "The BIOS rebooted, device state cleared. Run `connect` again."
link_lost = "Connection lost: {}"
raw_dropped = "Dropped {} queued byte(s) because of the error"
program_start = "Program running (only sendbyte, sendbytes and client commands until it finishes)"
program_done = "Program finished"
program_stuck = "The program is still running. If it is stuck, reset the CPU (board button on the FPGA, `reset` in sim)."
dump_progress = "[dump] {}/{} bytes"
load_progress = "Progress: {}%"
load_complete = "Program loaded: {} bytes at 0x{:08X}"
verify_pass = "Verify: PASS ({} bytes match)"
verify_fail = "Verify: MISMATCH, first difference at 0x{:08X}"
verify_size = "Verify: MISMATCH, read back {} bytes, expected {}"
telemetry_settings = "Telemetry: bios tracking {}, program tracking {}, program reset {}"
telemetry_applied = "Telemetry settings applied"

[post]
passed = "Self test PASSED"
failed = "Self test FAILED"
test_line = "  {:<14} {}"
pass = "PASS"
fail = "FAIL"
test_0 = "Registers"
test_1 = "ALU"
test_2 = "Control flow"
test_3 = "Memory"
test_4 = "Stack"
test_5 = "UART"

[dump]
row = "0x{:08X}  {} |{}|"

[device]
bios = "BIOS:           {}"
arch = "Architecture:   {}"
reg = "Registers:      {} GPRs, 32-bit"
rom = "ROM:            {} KiB  0x{:08X} - 0x{:08X}"
ram = "RAM:            {} KiB  0x{:08X} - 0x{:08X}"
mem = "Memory:         {} KiB  0x{:08X} - 0x{:08X}  (unmapped above, MMIO from 0x80000000)"
program = "Program space:  {} KiB  0x{:08X} - 0x{:08X}"
clk = "Clock:          {:g} MHz"
baud = "Baud:           {}"

[status]
cycles = "Clock cycles:        {}"
instr = "Instructions:        {}"
stall = "Stalls:              {}"
stallpcnt = "Stall percent:       {:.2f} %"
stallpcnt_na = "Stall percent:       n/a (no instructions counted)"
cpi = "CPI:                 {:.3f}"
cpi_na = "CPI:                 n/a (no instructions counted)"
loaduse = "Load-use stalls:     {}"
brflush = "Branch flushes:      {}"
brcount = "Branches:            {}"
mispred = "Mispredicts:         {}"
bracc = "Branch accuracy:     {:.2f} %"
bracc_na = "Branch accuracy:     n/a (no branches counted)"

[registers]
header = "Registers after the program:"
row = "  x{:<2} {:<4} 0x{:08X}  {}"

[config]
header = "{} profile settings:"
entry = "  {:<15} {}"
set = "{} = {}"

[scan]
header = "Available serial ports:"
entry = "  {}  {}"
entry_usb = "  {}  {} (USB {:04X}:{:04X})"
none = "No serial ports found"
hint = "(The Arty A7 shows two FTDI ports, the UART is usually the second one, e.g. /dev/ttyUSB1)"

[shell]
banner = "Zenith Core BIOS CLI ({} profile). Type `help` for the command list."
bye = "Exiting shell..."
connecting = "Connecting..."
connected = "Connected to the BIOS"
connected_limited = "Connected, but the BIOS is in the limited POST-fail state: only `connect` and `selftest` work"
connect_failed = "Connection failed"
connect_retry = "Retrying in {:.1f} s (Ctrl+C to stop)"
connect_stopped = "Retry stopped"
sync_ok = "Device state synced"
sync_failed = "Warning: device data could not be fetched, limits fall back to the built-in defaults"
net_ok = "Connected to the Verilator bridge at {}:{}, run `connect` next"
serial_ok = "Opened serial port {}"
switched = "Switched to the {} profile (disconnected)"
reset_ok = "CPU reset through the bridge side channel. Run `connect`."
reset_fpga = "Press the reset button on the board, then run `connect`"
monitor_status = "Monitor is {}"
log_status = "Log is {}"
raw_queued = "Queued {} byte(s)"
raw_pending = "{} byte(s) waiting to be sent: {}"
raw_pending_none = "No bytes waiting to be sent"

[about]
text = '''
Zenith Core BIOS CLI
Host console for the Zenith Core: a 5-stage pipelined RV32I core with forwarding, telemetry
counters and a hand-written UART BIOS, running in Verilator (sim profile, TCP) or on a
Digilent Arty A7-100T (FPGA profile, USB serial).
Designed and Implemented by @semismash
'''

[github]
url = "https://github.com/semismash/Zenith-Core"    # put the repository link here
text = "Check out the project on GitHub :D - {}"
none = "No GitHub link set yet (messages.toml, [github] url)"

[help]
general = '''
Zenith Core BIOS CLI commands (`help <command>` for details)

 profiles     switch <sim|fpga>, config [key] [value]
 link         net [host:port] (sim), scan (fpga), connect [port] --timeout=S --retry=S, reset (sim)
 program      load <file.bin|file.hex> -r -v --offset= --telemode= --telereset= --register=
              run, verify
 memory       hexdump --offset=ADDR --size=COUNT
 telemetry    telemetry --mode= --reset= -r, status [-t | --telemetry=[cycles, instr, stall, stallpcnt, cpi, loaduse, brflush, brcount, mispred, bracc]]
 device       deviceinfo [--info=[arch, reg, rom, ram, mem, clk, baud]], sync, selftest
 raw bytes    sendbyte <byte>, sendbytes --bytes=[b0, b1, ...] --interval=N, sendmsg "message" (program running only)
 display      monitor [on|off], log [on|off], echo "message" [-t], clear
 other        help, about, github, exit / quit

Numbers: decimal, 0x hex or 0b binary. Booleans: true/false/on/off/1/0.'''
unknown = "No help for '{}', try `help`"
config = '''
config                      Print all settings of the active profile
config <key>                Print one setting
config <key> <value>        Change it (kept per profile)
Keys: cooldown_ms (both), sim_time_scale, host, port, reset_port (sim), serial_port (fpga)
sim_time_scale = wall-clock seconds per simulated second (e.g. 20 for a 500 kHz simulation)'''
switch = '''
switch <sim | fpga>
Only while disconnected or idle. Closes the link, clears the cached device state and leaves
the console disconnected until `connect` (sim: `net` first).'''
reset = '''
reset
Sim: resets the CPU through the bridge side channel (RESET on the reset port), then run `connect`.
Also the way out of a program that never returns.
FPGA: press the reset button on the board instead.'''
net = '''
net [host:port]
Sim only. Opens the TCP link to the Verilator bridge (default 127.0.0.1:5555), then run `connect`.'''
scan = '''
scan
FPGA only. Lists the serial ports (the Arty A7 UART is usually the second FTDI port).'''
connect = '''
connect [PORT] --timeout=SECONDS --retry=SECONDS
Handshake with the BIOS (AA, AB, AC). FPGA: PORT opens that serial port (default: serial_port setting).
--timeout  How long to wait for the SYN-ACK, --retry  Retry every SECONDS after a failure (Ctrl+C stops it).
The first connection after a self test also prints the POST results.'''
load = '''
load <file.bin | file.hex> -r -v --offset=ADDR --telemode=BOOL --telereset=BOOL --register=BOOL
-r Run after load, -v Read the program back and compare it with the file
--offset Program start (default 0x2000, multiple of 4, inside program space)
--telemode Program telemetry (default true), --telereset Reset telemetry before running (default true)
--register Print the registers after the program finishes (default false)
.hex: $readmemh text, all 2 digit (bytes) or all 8 digit (32-bit words, stored little endian) tokens.'''
run = '''
run
Runs the loaded program again (same offset and settings as the last load).'''
verify = '''
verify
Reads the loaded program back, compared with the last loaded file when it is still the same program.'''
telemetry = '''
telemetry --mode=BOOL --reset=BOOL -r
No arguments: show the current settings
--mode   BIOS (continuous) telemetry tracking (0x70)
--reset  Reset telemetry every time a program starts (0x72)
-r       Reset the counters now (0x73)
Program telemetry tracking (0x71) is set by `load --telemode`, every load overwrites 0x71 and 0x72.'''
status = '''
status [-t | --telemetry=[cycles, instr, stall, stallpcnt, cpi, loaduse, brflush, brcount, mispred, bracc]]
Telemetry counters (all of them by default). Stallpcnt = stalls per 100 instructions, cpi = cycles per instruction,
bracc = correctly predicted branches in % (all three client side). Brcount, mispred and bracc cover conditional branches only.'''
monitor = '''
monitor [on | off]
Prints every byte coming from the BIOS as [FROM BIOS] 0xNN. No argument shows the current status.'''
log = '''
log [on | off]
Prints BIOS state changes as [BIOS STATE]. Client side only, the BIOS always sends them.'''
echo = '''
echo "message" [-t]
Sends the message to the BIOS (1 to 256 bytes), it is echoed back. -t Prints it locally without the BIOS.'''
sendmsg = '''
sendmsg "message"
Only while a program is running. Sends the message straight to the running program's UART RX as a
0x3D length-prefixed frame (no 0x3A prefix, no BIOS reply expected) - for testing string input/parsing
in your own program.'''
deviceinfo = '''
deviceinfo [--info=[arch, reg, rom, ram, mem, clk, baud]]
Device data from the BIOS, everything by default.'''
sync = '''
sync
Refreshes the cached device data and telemetry settings from the BIOS.'''
sendbyte = '''
sendbyte <byte>
Queues one raw byte for the CPU's UART receiver. Works whenever the prompt does (also while a program runs).'''
sendbytes = '''
sendbytes --bytes=[b0, b1, ...] --interval=N
Queues raw bytes, one every N byte-times (N x 10 baud ticks, default 1).
Without --bytes: Lists the bytes still waiting to be sent.'''
selftest = '''
selftest
Runs the POST again. Overwrites program space, so the loaded program becomes invalid.'''
hexdump = '''
hexdump --offset=ADDR --size=COUNT
Dumps memory, up to the end of BIOS data space (0x21FBF).'''
clear = "clear: Clears the terminal"
about = "about: Information about the project"
github = "github: The repository link"
exit = "exit / quit: Leaves the console (Ctrl+D works too)"
help = "help [command]: This list, or details about one command"

[parse_error]
unterminated_quote = "Error: unterminated quote"
unterminated_bracket = "Error: unbalanced [ ] in: {}"
syntax = "Error: {}"
invalid_number = "Error: not a number: {}"
number_range = "Error: number out of range: {}"
invalid_bool = "Error: expected true/false/on/off/1/0, got: {}"
invalid_toggle = "Error: expected on/off/true/false, got: {}"
invalid_profile = "Error: unknown profile '{}' (sim or fpga)"
invalid_info = "Error: unknown --info item '{}' (arch, reg, rom, ram, mem, clk, baud)"
invalid_telemetry = "Error: unknown --telemetry item '{}' (cycles, instr, stall, stallpcnt, cpi, loaduse, brflush, brcount, mispred, bracc)"
invalid_bytes = "Error: not a byte (0 to 255): {}"
invalid_hostport = "Error: expected host, host:port or :port, got: {}"
invalid_seconds = "Error: expected a positive number of seconds, got: {}"
conflicting_flags = "Error: these flags can't be used together: {}"
too_many_args = "Error: too many arguments, usage: {}"
unknown = "Error: could not parse the command"

[sema_error]
not_connected = "Error: not connected to the BIOS, run `connect` first"
no_transport = "Error: no link open {}"
transport_open = "Error: the link is already open (use `switch` to start over)"
sim_only = "Error: `{}` is only available in the sim profile"
fpga_only = "Error: `{}` is only available in the fpga profile"
not_idle = "Error: the BIOS is busy"
program_running = "Error: a program is running, only sendbyte, sendbytes and client commands work until it finishes"
program_not_running = "Error: sendmsg only works while a program is running"
limited_state = "Error: the BIOS is in the limited POST-fail state, only `connect` and `selftest` work"
raw_pending = "Error: {} raw byte(s) are still waiting to be sent (`sendbytes` lists them)"
switch_not_allowed = "Error: `switch` only works while disconnected or idle"
file_not_found = "Error: file not found: {}"
file_read = "Error: could not read: {}"
file_extension = "Error: only .bin and .hex files can be loaded: {}"
hex_token = "Error: bad .hex token at {}"
hex_mixed = "Error: .hex file mixes byte and word tokens at {}"
program_empty = "Error: the program is empty: {}"
offset_unaligned = "Error: offset {} is not a multiple of 4"
offset_range = "Error: offset {}"
program_too_big = "Error: program too big: {}"
no_program = "Error: no validly loaded program (load one first)"
dump_zero = "Error: --size must be at least 1"
dump_bounds = "Error: dump out of bounds: {}"
echo_empty = "Error: empty message"
echo_long = "Error: message is {} bytes, the BIOS echo buffer holds 256"
interval_zero = "Error: --interval must be at least 1"
bytes_empty = "Error: --bytes is empty"
no_serial_port = "Error: no serial port given (connect <port>, or config serial_port <port>)"
config_key = "Error: unknown setting '{}'"
config_value = "Error: bad value: {}"
config_profile = "Error: '{}' is not a setting of the active profile"
unknown = "Error: command rejected"

[transport_error]
resolve = "Error: could not resolve {}"
connect = "Error: could not connect to {}"
socket = "Error: socket error: {}"
write = "Error: write failed: {}"
read = "Error: read failed: {}"
peer_closed = "The other side closed the connection {}"
tx_stalled = "Error: transmit stalled: {}"
serial_open = "Error: could not open serial port {}"
serial_config = "Error: could not configure serial port {}"
serial_io = "Error: serial port error: {}"
serial_scan = "Error: could not list serial ports: {}"
reset_channel = "Error: reset side channel: {}"
reset_rejected = "Error: the bridge did not accept the reset: {}"
unknown = "Error: transport error")zmsg0";

} // namespace messages_embed

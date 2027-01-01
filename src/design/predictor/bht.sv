// NOTE: Reworked using AI from the programmer's original riscVia predictor, following docs/Branch_Predictor_Spec.md.
// NEW: branch history table. A plain 2R1W RAM (distributed RAM on the FPGA), the shifting is done in branch_predictor.

module bht import rv32i::*; (
    // clock (no reset: the contents are only a hint, and a RAM cannot be reset)
    input logic clk,
    // INPUTS:
    input BHTIndex read_pc_index,           // lookup port
    input BHTIndex update_pc_index,         // resolving branch
    // writing history
    input logic write_enable,
    input BHTIndex write_pc_index,
    input BranchHistory write_history,
    // forwarding of a resolve-side write to the lookup port (only used when BP_FWD = 1)
    input logic fwd_enable,
    input BranchHistory fwd_history,        // value being written at update_pc_index
    // OUTPUTS:
    output BranchHistory bh_out,            // history of the looked-up PC
    output BranchHistory update_bh_out      // stored history of the resolving PC (never forwarded)
);

    BranchHistory bht_table [1 << BP_BHT_IDX_BITS];

    initial begin
        for (int i = 0; i < (1 << BP_BHT_IDX_BITS); i++) bht_table[i] = '0;
    end

    assign update_bh_out = bht_table[update_pc_index];
    assign bh_out        = (fwd_enable && (read_pc_index == update_pc_index)) ? fwd_history : bht_table[read_pc_index];

    always_ff @(posedge clk) begin
        if (write_enable) bht_table[write_pc_index] <= write_history;
    end

endmodule

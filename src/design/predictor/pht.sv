// NOTE: Reworked using AI from the programmer's original riscVia predictor, following docs/Branch_Predictor_Spec.md.
// NEW: counters live in distributed RAM and start weakly taken (a branch only enters the BTB once it has been taken).

module pht import rv32i::*; (
    // clock
    input logic clk,
    // INPUTS:
    // branch history
    input BranchHistory read_bh_in,      // ph indexed by branch history
    // update confidence
    input logic update_conf,            // if confidence is to be updated for the selected entry
    input logic inc_or_dec,             // if conf to be incremented (1) or decremented (0)
    input BranchHistory write_bh_in,    // index a entry in BHR to update confidence
    // OUTPUTS:
    output BranchConfidenceState conf_state      // confidence state for branch prediction, indexed by bh_in
);

    BranchConfidenceState pht_table [1 << BP_HIST_BITS];
    BranchConfidenceState cur_write_entry;
    BranchConfidenceState new_write_entry;

    initial begin
        for (int i = 0; i < (1 << BP_HIST_BITS); i++) pht_table[i] = WEAK_T;
    end

    assign cur_write_entry = pht_table[write_bh_in];

    always_comb begin
        if (inc_or_dec) begin
            new_write_entry = (cur_write_entry == STRONG_T) ? STRONG_T : BranchConfidenceState'(cur_write_entry + 1'b1);
        end else begin
            new_write_entry = (cur_write_entry == STRONG_NT) ? STRONG_NT : BranchConfidenceState'(cur_write_entry - 1'b1);
        end
        if (BP_FWD && update_conf && (read_bh_in == write_bh_in)) begin // forward new value if updation
            conf_state = new_write_entry;
        end else begin
            conf_state = pht_table[read_bh_in];
        end
    end

    always_ff @(posedge clk) begin
        if (update_conf) pht_table[write_bh_in] <= new_write_entry;
    end

endmodule

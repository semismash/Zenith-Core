// NOTE: Reworked using AI from the programmer's original riscVia predictor, following docs/Branch_Predictor_Spec.md.

module branch_eval import rv32i::*; ( // purely combinational
    // INPUTS:
    input BranchConfidenceState conf_state_in,  // from PHT
    input logic btb_hit,                        // from BTB
    input BTBEntry btb_entry,                   // from BTB
    // OUTPUTS:
    output logic take_branch,               // (0 = don't take, 1 = take)
    output BPTarget branch_addr             // update PC with target address
);

    always_comb begin
        take_branch = 1'b0;
        branch_addr = btb_entry.target_addr;
        // NEW: jumps (unconditional entries) do not consult the PHT
        if (btb_hit && (btb_entry.uncond || conf_state_in == STRONG_T || conf_state_in == WEAK_T)) take_branch = 1'b1;
    end

endmodule

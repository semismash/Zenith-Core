// NEW: flat-port wrapper around branch_predictor for tests/harness/bp_test.cpp (the C++ side never unpacks BPInfo).

module bp_tb import rv32i::*; (
    input logic clk,
    input logic rst_n,
    // lookup
    input Word lookup_pc,
    input logic lookup_fire,
    output logic pred_hit,
    output logic pred_uncond,
    output logic pred_taken,
    output Word pred_pc,
    output Word pred_history,
    // resolve
    input logic res_valid,
    input logic res_is_branch,
    input logic res_is_jump,
    input logic res_taken,
    input Word res_pc,
    input Word res_target,
    input logic res_looked_up,
    input logic res_hit,
    input logic res_uncond,
    input logic res_pred_taken,
    input Word res_history
);

    BPInfo pred_info, res_info;

    assign res_info = '{
        looked_up:   res_looked_up,
        hit:         res_hit,
        uncond:      res_uncond,
        taken:       res_pred_taken,
        target_addr: '0,
        history:     res_history[BP_HIST_BITS-1:0]
    };

    assign pred_hit     = pred_info.hit;
    assign pred_uncond  = pred_info.uncond;
    assign pred_taken   = pred_info.taken;
    assign pred_history = Word'(pred_info.history);

    branch_predictor u_dut (
        .clk           (clk),
        .rst_n         (rst_n),
        .lookup_pc     (lookup_pc),
        .lookup_fire   (lookup_fire),
        .res_valid     (res_valid),
        .res_is_branch (res_is_branch),
        .res_is_jump   (res_is_jump),
        .res_taken     (res_taken),
        .res_pc        (res_pc),
        .res_target    (res_target),
        .res_info      (res_info),
        .pred_info     (pred_info),
        .pred_pc       (pred_pc)
    );

endmodule

// [CHANGED] : wrapper around branch_predictor for tests/harness/bp_test.cpp (plain Word/logic ports, and unused
//             inputs tied off). Not part of the CPU.

module bp_tb import rv32i::*; (
    input logic clk,
    input logic rst_n,
    // lookup
    input Word pc,
    input logic predict_valid,
    output logic branch_taken,
    output Word pc_addr,
    output logic is_branch_out,
    output logic btb_hit_out,
    output Word br_history_out,
    // resolve
    input Word ex_pc,
    input logic ex_is_branch,
    input logic ex_is_jump,
    input logic ex_br_taken_predict,
    input logic ex_br_taken_actual,
    input Word ex_br_history,
    input logic ex_btb_hit,
    input Word ex_br_target,
    input Word ex_br_target_predict,
    output logic mispredict_out
);

    BranchHistory history;
    assign br_history_out = Word'(history);

    branch_predictor u_dut (
        .clk                  (clk),
        .rst_n                (rst_n),
        .pc                   (pc),
        .ex_pc                (ex_pc),
        .ex_is_branch         (ex_is_branch),
        .ex_is_jump           (ex_is_jump),
        .ex_br_taken_predict  (ex_br_taken_predict),
        .ex_br_taken_actual   (ex_br_taken_actual),
        .ex_br_history        (ex_br_history[HISTORY_BIT_C-1:0]),
        .ex_btb_hit           (ex_btb_hit),
        .ex_br_target         (ex_br_target),
        .ex_br_target_predict (ex_br_target_predict),
        .predict_valid        (predict_valid),
        .branch_taken         (branch_taken),
        .pc_addr              (pc_addr),
        .is_branch_out        (is_branch_out),
        .br_history_out       (history),
        .btb_hit_out          (btb_hit_out),
        .mispredict_out       (mispredict_out)
    );

endmodule

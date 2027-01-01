import rv32i::*;

module if_id (  // 91 bits
    input logic clk,
    input logic rst_n,  // asynchronous active low reset
    input logic stall,
    input logic clear,  // synchronous active high clear

    input Word i_pc,
    input Instruction i_instr,
    input logic i_fault,
    input logic i_br_taken_predict,
    input BranchHistory i_br_history,
    input logic i_btb_hit,
    input PCAddrNoUnused i_br_target_predict,-

    output Word o_pc,
    output Instruction o_instr,
    output logic o_fault,
    output logic o_br_taken_predict,
    output BranchHistory o_br_history,
    output logic o_btb_hit,
    output PCAddrNoUnused o_br_target_predict
);

    // control bits: reset and cleared, so a bubble never does anything
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin       // async reset split from the synchronous clear (was `!rst_n || clear`, a sim/synthesis mismatch)
            o_instr <= NOP_INSTR;
            o_fault <= 1'b0;
            o_br_taken_predict <= 1'b0;     // a bubble carries no prediction
            o_btb_hit <= 1'b0;              // ditto
        end else if (clear) begin
            o_instr <= NOP_INSTR;
            o_fault <= 1'b0;
            o_br_taken_predict <= 1'b0;     // a flushed instruction carries no prediction
            o_btb_hit <= 1'b0;              // ditto
        end else if (!stall) begin  // do normal logic if NOT a stall
            o_instr <= i_instr;
            o_fault <= i_fault;
            o_br_taken_predict <= i_br_taken_predict;   // passed along
            o_btb_hit <= i_btb_hit;                     // ditto
        end
    end

    // data bit: no reset and no clear (a bubble is a NOP in o_instr, which decodes to no branch / jump)
    always_ff @(posedge clk) begin
        if (!stall) begin
            o_pc           <= i_pc;
            o_br_history   <= i_br_history;                 // only looked at when btb_hit is set
            o_br_target_predict <= i_br_target_predict;     // only looked at when br_taken_predict is set
        end
    end

endmodule
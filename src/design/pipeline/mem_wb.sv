import rv32i::*;

module mem_wb ( // 47 bits
    input logic clk,
    input logic rst_n,  // asynchronous active low reset
    input logic stall,
    input logic clear,  // synchronous active high clear

    input RegAddr i_rd_addr,      // 5 bits
    input Word i_result,          // 32 bits 
    input logic i_reg_write,      // 1 bit
    input logic i_mem_to_reg,     // 1 bit; loads
    input logic [2:0] i_funct3,   // 3 bits; load_width
    input logic [1:0] i_addr_lo,  // 2 bits; byte offset inside the aligned word
    input logic i_is_stop,        // 1 bit
    input logic i_is_branch,      // 1 bit
    input logic i_bp_mispredict,  // 1 bit

    output RegAddr o_rd_addr,
    output Word o_result,
    output logic o_reg_write,
    output logic o_mem_to_reg,    
    output logic [2:0] o_funct3,  
    output logic [1:0] o_addr_lo, 
    output logic o_is_stop,
    output logic o_is_branch,
    output logic o_bp_mispredict
);

    // control bits: reset and cleared, so a bubble never does anything
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            o_reg_write     <= '0;
            o_mem_to_reg    <= '0;  
            o_is_stop       <= '0;
            o_is_branch     <= '0;
            o_bp_mispredict <= '0;
        end else if (clear) begin   // synchronous clear, tied to 0 in rv32i_core for now (kept for the trap flush)
            o_reg_write     <= '0;  
            o_mem_to_reg    <= '0;  
            o_is_stop       <= '0;  
            o_is_branch     <= '0;
            o_bp_mispredict <= '0;
        end else if (!stall) begin  // do normal logic if NOT a stall
            o_reg_write     <= i_reg_write;
            o_mem_to_reg    <= i_mem_to_reg;    
            o_is_stop       <= i_is_stop;
            o_is_branch     <= i_is_branch;
            o_bp_mispredict <= i_bp_mispredict;
        end
    end

    // data bits: no reset and no clear (only looked at when reg_write / mem_to_reg says the instruction is real)
    always_ff @(posedge clk) begin
        if (!stall) begin
            o_rd_addr      <= i_rd_addr;
            o_result       <= i_result;
            o_funct3       <= i_funct3;
            o_addr_lo      <= i_addr_lo;
        end
    end

endmodule
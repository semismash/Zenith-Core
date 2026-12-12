import rv32i::*;

module alu #(
    parameter DATA_WIDTH = rv32i::DATA_WIDTH,
    parameter ADDR_WIDTH = rv32i::ADDR_WIDTH
)(
    input AluOp alu_op,

    input logic imm_to_reg,     // imm value directly is ALU output

    // NEW: register operands arrive already forwarded (the forwarding muxes live in rv32i_core now,
    // shared with the JALR target and store-data paths)
    input Word r_data1,
    input Word r_data2,

    input Word pc,
    input logic use_pc,     // switch between r_data1 (0) or pc (1) for data1

    input Word imm,
    input logic use_imm,    // switch between r_data2 (0) or imm (1) for data2

    output Word alu_out,
    output logic out_zero
);

    localparam SHAMT_WIDTH = $clog2(DATA_WIDTH);   // shift amount width (5 for RV32)

    Word data1;
    Word data2;

    always_comb begin
        data1 = '0;
        data2 = '0;
        if (imm_to_reg) begin
            alu_out = imm;
        end else begin
            // r_data1/r_data2 are already forwarded; the PC / imm select just overrides them
            data1 = use_pc  ? pc  : r_data1;
            data2 = use_imm ? imm : r_data2;
            case (alu_op)
                ADD: alu_out = data1 + data2;
                SUB: alu_out = data1 - data2;
                XOR: alu_out = data1 ^ data2;
                OR:  alu_out = data1 | data2;
                AND: alu_out = data1 & data2;
                SLL: alu_out = data1 << data2[SHAMT_WIDTH-1:0];
                SRL: alu_out = data1 >> data2[SHAMT_WIDTH-1:0];
                SRA: alu_out = $signed(data1) >>> data2[SHAMT_WIDTH-1:0];
                SLT: alu_out = ($signed(data1) < $signed(data2)) ? 1 : 0;
                SLTU: alu_out = (data1 < data2) ? 1 : 0;
                default: alu_out = '0;
            endcase
        end
    end

    assign out_zero = (alu_out == 0); // set less than flag is always inverse of zero flag

endmodule
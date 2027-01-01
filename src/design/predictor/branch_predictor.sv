/* verilator lint_off IMPORTSTAR */
import rv32i::*;
/* verilator lint_on IMPORTSTAR */

module branch_predictor (
    // clk and reset
    input logic clk,
    input logic rst_n,
    // INPUTS:
    // from instruction fetch stage
    input Word pc,
    // from ID/EX pipeline reg and EX phase for validating branch prediction
    input Word ex_pc,
    input logic ex_is_branch,
    input logic ex_is_jump,
    input logic ex_br_taken_predict,
    input logic ex_br_taken_actual,
    input BranchHistory ex_br_history,  // OLD "correct" history carried from IF, used to restore/index on misprediction
    input logic ex_btb_hit,
    input Word ex_br_target,
    input Word ex_br_target_predict,    // a right direction with a wrong target (JALR, stale entry) is also a mispredict
    input logic predict_valid,          // check if prediction is valid, and not stalling to advance
    // OUTPUTS:
    // to PC
    output logic branch_taken,      // high when branch taken (also to IF/ID)
    output Word pc_addr,             // override PC input accordingly to set to new value
    // to IF/ID
    output logic is_branch_out,             // to IF/ID
    output BranchHistory br_history_out,    // to IF/ID 
    output logic btb_hit_out,
    output logic mispredict_out             // only overrides or flushes on a genuine misprediction
);

    PCIndex pc_index; // 8 pc index bits
    PCTag   pc_tag;   // 11 pc tag bits
    BTBIndex btb_index;                     // 5 index bits for the smaller BTB

    // connection ports
    BranchHistory bh_history;    // current bht read for pc_index
    BranchConfidenceState ph_conf_state;
    logic btb_hit;
    BTBEntry btb_data;
    logic take_branch;
    PCAddrNoUnused branch_target;

    logic misprediction;

    // anything not predicted / not a branch has both taken bits low, so it never fires by accident
    assign misprediction = (ex_br_taken_predict != ex_br_taken_actual) || (ex_br_taken_actual && (ex_br_target_predict != ex_br_target));
    assign mispredict_out = misprediction;

    // SPECULATION
    PCIndex bht_write_index;
    logic bh_shift;
    logic br_history_in;
    logic bh_overwrite;

    // VERIFICATION
    logic update_conf;
    logic conf_inc_or_dec;
    logic btb_write_en;
    BTBIndex btb_write_index;    // BTB's own index type
    PCTag btb_write_tag;
    PCAddrNoUnused btb_write_tgt;
    logic btb_invalidate;                   // drop a false hit
    BranchHistory bh_write_cur;             // history stored at the BHT write index
    BranchHistory pht_write_history;        // which PHT counter to train

    // registered copies of the table writes decided above, so that the BHT, PHT and BTB are updated one cycle after EX
    // the branch outcome arrives too late in the cycle to also go through the tables (@ 50 MHz timing)
    PCIndex bht_write_index_q;
    logic bh_shift_q;
    logic br_history_in_q;
    logic bh_overwrite_q;
    BranchHistory bh_in_q;
    logic update_conf_q;
    logic conf_inc_or_dec_q;
    logic ex_btb_hit_q;
    BranchHistory ex_br_history_q;
    logic btb_write_en_q;
    logic btb_invalidate_q;
    BTBIndex btb_write_index_q;
    PCTag btb_write_tag_q;
    PCAddrNoUnused btb_write_tgt_q;
    logic btb_write_uncond_q;

    always_comb begin

        // decode
        pc_index = pc[PC_IDX_BIT_C + UNUSED_BIT_C - 1 : UNUSED_BIT_C];
        pc_tag = pc[ADDR_BIT_C - 1 : BTB_IDX_BIT_C + UNUSED_BIT_C];
        btb_index = pc[BTB_IDX_BIT_C + UNUSED_BIT_C - 1 : UNUSED_BIT_C];

        // intiailzie
        is_branch_out = 1'b0;
        branch_taken = 1'b0;
        btb_hit_out = 1'b0;
        pc_addr = pc + 32'd4;   // pc is + 4 extra

        // if stage prediction
        if (btb_hit) begin    // a BTB hit is what says "branch or jump here" now
            is_branch_out = !btb_data.uncond;    // conditional branches only, jumps have no history
            btb_hit_out = btb_hit;
            branch_taken = take_branch;
            if (branch_taken) begin
                pc_addr = Word'({branch_target, 2'b00}); // append 00 at the end to get back full address; zero-extend shorter target
            end
        end

        // the history can only be repaired if this branch was looked up (BTB hit), jumps leave it alone
        if (misprediction && ex_is_branch && ex_btb_hit) begin
            bht_write_index = ex_pc[PC_IDX_BIT_C + UNUSED_BIT_C - 1 : UNUSED_BIT_C];
            bh_overwrite = 1'b1;
            bh_shift = 1'b0;
            br_history_in = 1'b0;
        end else if (ex_is_branch && !ex_btb_hit) begin // case: a branch that missed the BTB was never shifted in at lookup, so shift in the actual outcome now
            bht_write_index = ex_pc[PC_IDX_BIT_C + UNUSED_BIT_C - 1 : UNUSED_BIT_C];
            bh_overwrite = 1'b0;
            bh_shift = 1'b1;
            br_history_in = ex_br_taken_actual;
        end else begin
            bht_write_index = pc_index;
            bh_overwrite = 1'b0;
            bh_shift = is_branch_out && predict_valid && !misprediction; // only shift this instruction if advancing, not if stalled; no shift for a lookup that a mispredict is about to flush
            br_history_in = take_branch;
        end

        // without a lookup there is no carried history, so train with the stored one
        pht_write_history = ex_btb_hit_q ? ex_br_history_q : bh_write_cur;     // uses the registered EX values, the PHT is written a cycle later

        // pht update
        update_conf = ex_is_branch;
        conf_inc_or_dec = ex_br_taken_actual; // increment if actually taken, decrement if actually not taken
        // btb update
        btb_write_en = misprediction && (ex_is_branch || ex_is_jump);
        btb_invalidate = ex_btb_hit && !(ex_is_branch || ex_is_jump);    // only branches and jumps are ever stored
        btb_write_index = ex_pc[BTB_IDX_BIT_C + UNUSED_BIT_C - 1 : UNUSED_BIT_C];
        btb_write_tag = ex_pc[ADDR_BIT_C - 1 : BTB_IDX_BIT_C + UNUSED_BIT_C];
        btb_write_tgt = ex_br_target[ADDR_BIT_C - 1 : UNUSED_BIT_C];

    end

    // holds this cycle's write decisions for one cycle; mispredict_out above is NOT delayed, fetch still redirects in the same cycle
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            bht_write_index_q  <= '0;
            bh_shift_q         <= 1'b0;
            br_history_in_q    <= 1'b0;
            bh_overwrite_q     <= 1'b0;
            bh_in_q            <= '0;
            update_conf_q      <= 1'b0;
            conf_inc_or_dec_q  <= 1'b0;
            ex_btb_hit_q       <= 1'b0;
            ex_br_history_q    <= '0;
            btb_write_en_q     <= 1'b0;
            btb_invalidate_q   <= 1'b0;
            btb_write_index_q  <= '0;
            btb_write_tag_q    <= '0;
            btb_write_tgt_q    <= '0;
            btb_write_uncond_q <= 1'b0;
        end else begin
            bht_write_index_q  <= bht_write_index;
            bh_shift_q         <= bh_shift;
            br_history_in_q    <= br_history_in;
            bh_overwrite_q     <= bh_overwrite;
            bh_in_q            <= {ex_br_taken_actual, ex_br_history[HISTORY_BIT_C - 1 : 1]};
            update_conf_q      <= update_conf;
            conf_inc_or_dec_q  <= conf_inc_or_dec;
            ex_btb_hit_q       <= ex_btb_hit;
            ex_br_history_q    <= ex_br_history;
            btb_write_en_q     <= btb_write_en;
            btb_invalidate_q   <= btb_invalidate;
            btb_write_index_q  <= btb_write_index;
            btb_write_tag_q    <= btb_write_tag;
            btb_write_tgt_q    <= btb_write_tgt;
            btb_write_uncond_q <= ex_is_jump;
        end
    end

    bht u_bht (
        // clock and reset
        .clk               (clk),
        .rst_n             (rst_n),
        // INPUTS:
        .read_pc_index     (pc_index),
        // shifting in new history
        .write_pc_index    (bht_write_index_q),
        .bh_shift          (bh_shift_q),
        .br_history_in     (br_history_in_q),
        // overwriting history
        .bh_overwrite      (bh_overwrite_q), 
        .bh_in             (bh_in_q), 
        // OUTPUTS:
        .bh_out            (bh_history),
        .bh_write_out      (bh_write_cur)
    );

    assign br_history_out = bh_history;

    pht u_pht (
        // clock and reset
        .clk            (clk),
        .rst_n          (rst_n),
        // INPUTS:
        .read_bh_in     (bh_history),
        // update confidence
        .update_conf    (update_conf_q),
        .inc_or_dec     (conf_inc_or_dec_q),
        .write_bh_in    (pht_write_history),
        // OUTPUTS:
        .conf_state     (ph_conf_state)
    );

    btb u_btb (
        // clock and reset
        .clk             (clk),
        .rst_n           (rst_n),
        // INPUTS:
        .access_index    (btb_index), 
        .read_tag        (pc_tag),
        // for writing to cache
        .write_enable    (btb_write_en_q),
        .write_index     (btb_write_index_q), 
        .write_tag       (btb_write_tag_q), 
        .write_tgt       (btb_write_tgt_q),
        .write_uncond    (btb_write_uncond_q),
        .invalidate      (btb_invalidate_q),
        // OUTPUTS:
        .cache_hit       (btb_hit),
        .data_out        (btb_data)
    );

    branch_eval u_branch_eval (
        // INPUTS:
        .conf_state_in    (ph_conf_state),
        .btb_hit          (btb_hit),
        .btb_entry        (btb_data),
        // OUTPUTS:
        .take_branch      (take_branch),
        .branch_addr      (branch_target)
    );

endmodule

// NOTE: Reworked using AI from the programmer's original riscVia predictor, following docs/Branch_Predictor_Spec.md.
// NEW: request-time predictor: looked up with the fetch address (no instruction needed), trained when the
//      instruction resolves in EX. NOT instantiated yet. Correctness never depends on it: EX checks every prediction.

module branch_predictor import rv32i::*; (
    // clk and reset
    input logic clk,
    input logic rst_n,
    // INPUTS:
    // from fetch
    input Word lookup_pc,               // address being requested from the sequential path
    input logic lookup_fire,            // that request is accepted this cycle (only matters for BP_SPEC_HIST)
    // from EX
    input logic res_valid,              // high for exactly one cycle per instruction leaving EX
    input logic res_is_branch,          // conditional branch
    input logic res_is_jump,            // JAL / JALR
    input logic res_taken,              // actual outcome (1 for jumps)
    input Word res_pc,
    input Word res_target,              // actual target
    input BPInfo res_info,              // what was predicted for this instruction
    // OUTPUTS:
    // to fetch
    output BPInfo pred_info,            // to be carried with the instruction (pred_info.taken = redirect the next request)
    output Word pred_pc                 // predicted target
);

    // only word-aligned PCs / targets below 2^BP_ADDR_BITS fit in the BTB
    function automatic logic representable(input Word addr);
        return (addr[DATA_WIDTH-1:BP_ADDR_BITS] == '0) && (addr[1:0] == 2'b00);
    endfunction

    // ---------------------------------------------------------------- update stage
    // The resolve inputs are registered first, so no late EX signal reaches a table in the same cycle.
    logic u_valid, u_is_branch, u_is_jump, u_taken, u_pc_ok, u_tgt_ok;
    BPTarget u_pc_word;                 // PC without the byte offset
    BPTarget u_target;
    BPInfo u_info;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            u_valid     <= 1'b0;
            u_is_branch <= 1'b0;
            u_is_jump   <= 1'b0;
            u_taken     <= 1'b0;
            u_pc_ok     <= 1'b0;
            u_tgt_ok    <= 1'b0;
            u_pc_word   <= '0;
            u_target    <= '0;
            u_info      <= '0;
        end else begin
            // a non-control-flow instruction only matters if the BTB wrongly claimed it
            u_valid     <= res_valid && (res_is_branch || res_is_jump || res_info.hit);
            u_is_branch <= res_is_branch;
            u_is_jump   <= res_is_jump;
            u_taken     <= res_taken;
            u_pc_ok     <= representable(res_pc);
            u_tgt_ok    <= representable(res_target);
            u_pc_word   <= res_pc[BP_ADDR_BITS-1:2];
            u_target    <= res_target[BP_ADDR_BITS-1:2];
            u_info      <= res_info;
        end
    end

    // ---------------------------------------------------------------- BTB
    BTBEntry btb_data;
    logic btb_hit;
    logic btb_write_en, btb_invalidate;

    always_comb begin
        btb_write_en   = u_valid && (u_is_branch || u_is_jump) && u_taken && u_pc_ok && u_tgt_ok;
        btb_invalidate = u_valid && u_pc_ok &&
                         ( !(u_is_branch || u_is_jump)                      // false hit
                         || (u_is_branch && !u_taken && u_info.hit && u_info.uncond)  // jump entry on a branch
                         || (u_taken && !u_tgt_ok) );                       // new target cannot be stored
    end

    // ---------------------------------------------------------------- BHT / PHT
    BHTIndex lk_bht_index, u_bht_index;
    BranchHistory bh_history;           // history used by this lookup
    BranchHistory u_bh_cur;             // stored history of the resolving branch
    BranchHistory train_history;        // PHT entry to train
    BranchHistory u_bh_new;
    BranchHistory bht_wdata;
    BHTIndex bht_windex;
    BranchConfidenceState ph_conf_state;
    logic take_branch;
    BPTarget branch_target;
    logic lookup_hit;
    logic u_bht_write, spec_write;
    logic shifted_at_lookup;

    assign lk_bht_index = lookup_pc[2 +: BP_BHT_IDX_BITS];
    assign u_bht_index  = u_pc_word[0 +: BP_BHT_IDX_BITS];
    assign lookup_hit   = btb_hit && representable(lookup_pc);

    always_comb begin
        // train the counter that made the prediction; without a lookup there is none, so use the current history
        train_history = u_info.looked_up ? u_info.history : u_bh_cur;

        // with speculative history, a conditional hit has already shifted in its predicted direction
        shifted_at_lookup = BP_SPEC_HIST && u_info.hit && !u_info.uncond;
        if (shifted_at_lookup) begin
            u_bht_write = u_valid && u_is_branch && (u_taken != u_info.taken);     // repair, with the actual outcome
            u_bh_new    = {u_taken, u_info.history[BP_HIST_BITS-1:1]};
        end else begin
            u_bht_write = u_valid && u_is_branch;
            u_bh_new    = {u_taken, u_bh_cur[BP_HIST_BITS-1:1]};                   // newest outcome in the MSB
        end

    end

    // separate block on purpose: this one reads the lookup result, the one above feeds it (through BP_FWD)
    always_comb begin
        // one write port: the resolving branch wins over a speculative shift
        spec_write = BP_SPEC_HIST && lookup_fire && lookup_hit && !btb_data.uncond && !u_bht_write;
        bht_windex = u_bht_write ? u_bht_index : lk_bht_index;
        bht_wdata  = u_bht_write ? u_bh_new    : {take_branch, bh_history[BP_HIST_BITS-1:1]};
    end

    // ---------------------------------------------------------------- outputs
    always_comb begin
        pred_info = '{
            looked_up:   1'b1,
            hit:         lookup_hit,
            uncond:      lookup_hit && btb_data.uncond,
            taken:       take_branch,
            target_addr: branch_target,
            history:     bh_history
        };
        pred_pc = Word'({branch_target, 2'b00});     // append 00 at the end to get back full address
    end

    bht u_bht (
        .clk               (clk),
        // INPUTS:
        .read_pc_index     (lk_bht_index),
        .update_pc_index   (u_bht_index),
        .write_enable      (u_bht_write || spec_write),
        .write_pc_index    (bht_windex),
        .write_history     (bht_wdata),
        .fwd_enable        (BP_FWD && u_bht_write),
        .fwd_history       (u_bh_new),
        // OUTPUTS:
        .bh_out            (bh_history),
        .update_bh_out     (u_bh_cur)
    );

    pht u_pht (
        .clk            (clk),
        // INPUTS:
        .read_bh_in     (bh_history),
        // update confidence
        .update_conf    (u_valid && u_is_branch),
        .inc_or_dec     (u_taken),
        .write_bh_in    (train_history),
        // OUTPUTS:
        .conf_state     (ph_conf_state)
    );

    btb u_btb (
        // clock and reset
        .clk             (clk),
        .rst_n           (rst_n),
        // INPUTS:
        .access_index    (lookup_pc[2 +: BP_BTB_SETS_LOG2]),
        .read_tag        (lookup_pc[BP_ADDR_BITS-1 : 2 + BP_BTB_SETS_LOG2]),
        // for updating the cache
        .write_enable    (btb_write_en),
        .invalidate      (btb_invalidate),
        .write_index     (u_pc_word[0 +: BP_BTB_SETS_LOG2]),
        .write_tag       (u_pc_word[BP_TGT_BITS-1 : BP_BTB_SETS_LOG2]),
        .write_tgt       (u_target),
        .write_uncond    (u_is_jump),
        // OUTPUTS:
        .cache_hit       (btb_hit),
        .data_out        (btb_data)
    );

    branch_eval u_branch_eval (
        // INPUTS:
        .conf_state_in    (ph_conf_state),
        .btb_hit          (lookup_hit),
        .btb_entry        (btb_data),
        // OUTPUTS:
        .take_branch      (take_branch),
        .branch_addr      (branch_target)
    );

endmodule

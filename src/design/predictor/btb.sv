// NOTE: Reworked using AI from the programmer's original riscVia predictor, following docs/Branch_Predictor_Spec.md.
// NEW: a resolving branch first checks for its own tag (so no duplicate ways), PLRU moves on writes only,
//      false hits can be invalidated, and each way is its own distributed RAM.

module btb import rv32i::*; (
    // clock and reset
    input logic clk,
    input logic rst_n,
    // INPUTS:
    // read from BTB
    input BTBIndex access_index,    // to read from PC index for cache hit/miss
    input BTBTag read_tag,          // read tag for comparison and fetching target address
    // for updating the cache
    input logic write_enable,           // allocate or update this branch's entry
    input logic invalidate,             // drop this PC's entry, if it has one
    input BTBIndex write_index,         // set to write to (the way is figured out by the module itself)
    input BTBTag write_tag,
    input BPTarget write_tgt,
    input logic write_uncond,
    // OUTPUTS:
    output logic cache_hit,         // indicates if cache hit or miss
    output BTBEntry data_out        // output data (type + tag + target addr) upon cache hit
);

    localparam int SETS   = 1 << BP_BTB_SETS_LOG2;
    localparam int WAYS   = BP_BTB_WAYS;
    localparam int LEVELS = $clog2(WAYS);

    typedef logic [LEVELS-1:0] WayIndex;
    typedef logic [WAYS-2:0]   PlruBits;    // binary tree, node 0 = root, children of n are 2n+1 and 2n+2

    logic [WAYS-1:0] valid [SETS];
    PlruBits         plru  [SETS];

    BTBEntry read_ways  [WAYS];             // lookup set
    BTBEntry write_ways [WAYS];             // set being updated
    BTBEntry write_entry;
    logic [WAYS-1:0] match;                 // ways of the updated set that already hold this tag
    logic [WAYS-1:0] way_write;             // one-hot: way written this cycle
    logic [WAYS-1:0] next_valid;            // valid bits of the updated set after this cycle
    WayIndex write_way;
    logic do_write;

    // PLRU: follow the bits to the victim (1 = go to the upper half)
    function automatic WayIndex plru_victim(input PlruBits bits);
        int node = 0;
        for (int l = 0; l < LEVELS; l++) node = 2 * node + 1 + int'(bits[WayIndex'(node)]);
        return WayIndex'(node - (WAYS - 1));
    endfunction

    // PLRU: point every node on the way's path away from it
    function automatic PlruBits plru_touch(input PlruBits bits, input WayIndex way);
        PlruBits res = bits;
        int node = 0;
        for (int l = 0; l < LEVELS; l++) begin
            logic dir = way[LEVELS - 1 - l];
            res[WayIndex'(node)] = !dir;
            node = 2 * node + 1 + int'(dir);
        end
        return res;
    endfunction

    // one RAM per way, 2 read ports and 1 write port
    for (genvar w = 0; w < WAYS; w++) begin : g_way
        BTBEntry ram [SETS];

        initial begin
            for (int s = 0; s < SETS; s++) ram[s] = '0;
        end

        assign read_ways[w]  = ram[access_index];
        assign write_ways[w] = ram[write_index];

        always_ff @(posedge clk) begin
            if (way_write[w]) ram[write_index] <= write_entry;
        end
    end

    // update side
    always_comb begin

        write_entry = '{    //sets bit to valid when writing (uwu)
            uncond: write_uncond,
            pc_tag: write_tag,
            target_addr: write_tgt
        };

        for (int w = 0; w < WAYS; w++) match[w] = valid[write_index][w] && (write_ways[w].pc_tag == write_tag);

        // way choice: own entry first, then an empty way, then the PLRU victim
        write_way = plru_victim(plru[write_index]);
        for (int w = WAYS - 1; w >= 0; w--) if (!valid[write_index][w]) write_way = WayIndex'(w);
        for (int w = 0; w < WAYS; w++)      if (match[w])               write_way = WayIndex'(w);

        // an entry that is already correct is left alone
        do_write = write_enable && !(match[write_way] && (write_ways[write_way] == write_entry));

        way_write = '0;
        next_valid = valid[write_index];
        if (do_write) begin
            way_write[write_way]  = 1'b1;
            next_valid[write_way] = 1'b1;
        end else if (invalidate) begin
            next_valid = next_valid & ~match;
        end

    end

    // lookup side
    logic same_set, entry_valid;
    BTBEntry entry;

    always_comb begin
        cache_hit = 1'b0;
        data_out = '0;
        entry = '0;
        entry_valid = 1'b0;
        same_set = BP_FWD && (access_index == write_index);
        for (int w = 0; w < WAYS; w++) begin
            entry = (same_set && way_write[w]) ? write_entry : read_ways[w];
            entry_valid = same_set ? next_valid[w] : valid[access_index][w];
            if (entry_valid && (entry.pc_tag == read_tag)) begin    // at most one way can match
                cache_hit = 1'b1;
                data_out = entry;
            end
        end
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            for (int s = 0; s < SETS; s++) begin
                valid[s] <= '0;
                plru[s] <= '0;
            end
        end else begin
            valid[write_index] <= next_valid;
            if (do_write) plru[write_index] <= plru_touch(plru[write_index], write_way);
        end
    end

endmodule

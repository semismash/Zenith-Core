import uart::*;

module uart_rx #(
    parameter int SAMPLING_RATE = 16,
    parameter int FIFO_DEPTH    = 16    // NEW: received bytes that can wait to be read (2 or more); a read pops the oldest
) (
    // clock, reset, and tick
    input logic         clk,
    input logic         rst_n,
    input logic         baud_tick,
    // input receiver
    input logic         rx,
    input logic         rx_ack,     // pulses for 1 cycle, pops the oldest byte out of the FIFO
    input logic         overrun_clr,    // NEW: pulses for 1 cycle, clears the sticky overrun flag
    // data and validity output
    output logic [7:0]  rx_data,    // NEW: oldest byte in the FIFO (only meaningful while rx_valid)
    output logic        rx_valid,   // NEW: FIFO is not empty
    output logic        rx_overrun  // NEW: a byte was dropped because the FIFO was full (sticky until overrun_clr)
);

    logic rx_meta;
    logic rx_sync;    // synchronize rx to avoid metastability
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            rx_meta <= 1'b1;
            rx_sync <= 1'b1;
        end else begin
            rx_meta <= rx;
            rx_sync <= rx_meta;
        end
    end

    State cur_state;

    localparam int TICK_W    = $clog2(SAMPLING_RATE);
    localparam int MID_TICK  = (SAMPLING_RATE / 2) - 1;

    logic [TICK_W-1:0] tick_counter;

    //data bus
    logic [7:0] data_reg;       // shift register of the byte being received
    logic [2:0] data_cntr;

    // NEW: FIFO of received bytes. The BIOS (or a program) can be busy for a while, e.g. sending its own state update, and
    // a single holding register loses the next byte if it is not read within one bit time
    localparam int PTR_W = (FIFO_DEPTH > 1) ? $clog2(FIFO_DEPTH) : 1;
    localparam int CNT_W = $clog2(FIFO_DEPTH + 1);

    logic [7:0]       fifo_mem [FIFO_DEPTH];
    logic [PTR_W-1:0] rd_ptr;
    logic [PTR_W-1:0] wr_ptr;
    logic [CNT_W-1:0] count;
    logic             byte_done;    // a byte with a good stop bit completes this cycle
    logic             room;         // space for it (registered count only)
    logic             push;
    logic             pop;

    function automatic logic [PTR_W-1:0] ptr_inc(input logic [PTR_W-1:0] p);     // wrap-around pointer increment
        return (int'(p) == FIFO_DEPTH - 1) ? '0 : p + 1'b1;
    endfunction

    assign byte_done = (cur_state == STOP) && baud_tick && (tick_counter == MID_TICK[TICK_W-1:0]) && (rx_sync == 1'b1);
    assign room      = (int'(count) < FIFO_DEPTH);
    assign push      = byte_done && room;             // a byte that arrives while the FIFO is full is dropped (the old ones are kept)
    assign pop       = rx_ack && rx_valid;
    assign rx_valid  = (count != '0);
    assign rx_data   = fifo_mem[rd_ptr];

    always_ff @(posedge clk) begin                    // data only, no reset (same as the pipeline data bits)
        if (push) fifo_mem[wr_ptr] <= data_reg;
    end

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cur_state    <= IDLE;
            tick_counter <= '0;
            data_reg     <= '0;
            data_cntr    <= 3'd0;
            rd_ptr       <= '0;
            wr_ptr       <= '0;
            count        <= '0;
            rx_overrun   <= 1'b0;
        end else begin
            // NEW: FIFO bookkeeping. A byte stays queued until it is popped by rx_ack; nothing clears it on a new start bit anymore
            if (pop)  rd_ptr <= ptr_inc(rd_ptr);
            if (push) wr_ptr <= ptr_inc(wr_ptr);
            count <= count + CNT_W'(push) - CNT_W'(pop);
            if (overrun_clr)         rx_overrun <= 1'b0;
            if (byte_done && !room)  rx_overrun <= 1'b1;    // set wins over a clear in the same cycle

            unique case (cur_state)
                default: begin //covers IDLE
                    if (rx_sync == 1'b0) begin
                        cur_state    <= START;
                        tick_counter <= '0;
                    end
                end
                START: begin
                    if (baud_tick) begin
                        if (tick_counter == MID_TICK[TICK_W-1:0]) begin
                            if (rx_sync == 1'b0) begin
                                cur_state <= DATA;
                                data_cntr <= '0;
                            end else begin
                                cur_state <= IDLE;
                            end
                        end
                        tick_counter <= (tick_counter == SAMPLING_RATE-1) ? '0 : tick_counter + 1'b1; // explicitly wrap sampling rate
                    end
                end
                DATA: begin
                    if (baud_tick) begin
                        if (tick_counter == MID_TICK[TICK_W-1:0]) begin
                            data_reg  <= {rx_sync, data_reg [7:1]};
                            data_cntr <= data_cntr + 1;
                            if (data_cntr == 3'd7) cur_state <= STOP;
                        end
                        tick_counter <= (tick_counter == SAMPLING_RATE-1) ? '0 : tick_counter + 1'b1;
                    end
                end
                STOP: begin
                    if (baud_tick) begin
                        if (tick_counter == MID_TICK[TICK_W-1:0]) begin
                            cur_state <= IDLE;                  // a good byte is pushed into the FIFO above (byte_done)
                        end
                        tick_counter <= (tick_counter == SAMPLING_RATE-1) ? '0 : tick_counter + 1'b1;
                    end
                end
            endcase
        end
    end

endmodule

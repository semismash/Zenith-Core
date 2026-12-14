module uart_module #(
    parameter CLK_FREQ = 50_000_000,   // NEW: was 10_000_000 (the core passes CPU_CLOCK_FREQ anyway)
    parameter BAUD_RATE = 9600,
    parameter SAMPLING_RATE = 16,
    parameter RX_FIFO_DEPTH = 16    // NEW: bytes the receiver can hold until they are read
) (
    // clock and reset
    input   logic clk,
    input   logic rst_n,
    // tx
    input   logic [7:0] tx_data,
    input   logic tx_start,
    output  logic tx,
    output  logic tx_busy,
    // rx
    input   logic rx,
    input   logic rx_ack,
    input   logic rx_overrun_clr,   // NEW: one-cycle pulse, clears rx_overrun
    output  logic [7:0] rx_data,
    output  logic rx_valid,
    output  logic rx_overrun        // NEW: a received byte was dropped because the FIFO was full (sticky)
);

    logic baud_tick;

    baud_rate_gen #(
        .CLK_FREQ         (CLK_FREQ),
        .BAUD_RATE        (BAUD_RATE),
        .SAMPLING_RATE    (SAMPLING_RATE)
    ) u_baud_rate_gen (
        .clk              (clk),
        .rst_n            (rst_n),
        .tick             (baud_tick)
    );

    uart_tx #(
        .SAMPLING_RATE    (SAMPLING_RATE)
    ) u_uart_tx (
        // clock, reset, and tick
        .clk          (clk),
        .rst_n        (rst_n),
        .baud_tick    (baud_tick),
        // validity
        .tx_start     (tx_start),       // start transmission
        // data input
        .tx_data      (tx_data),
        // output bit
        .tx           (tx),             // high = currently transmitting a signal
        .tx_busy      (tx_busy)
    );

    uart_rx #(
        .SAMPLING_RATE    (SAMPLING_RATE),
        .FIFO_DEPTH       (RX_FIFO_DEPTH)
    ) u_uart_rx (
        // clock, reset, and tick
        .clk              (clk),
        .rst_n            (rst_n),
        .baud_tick        (baud_tick),
        // input receiver
        .rx               (rx),
        .rx_ack           (rx_ack),
        .overrun_clr      (rx_overrun_clr),
        // data and validity output
        .rx_data          (rx_data),
        .rx_valid         (rx_valid),
        .rx_overrun       (rx_overrun)
    );

endmodule

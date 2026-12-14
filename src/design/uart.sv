package uart;

    localparam UART_BAUD_RATE = 625000;   // NEW: was 125000; 50 MHz / (625000 x 16) = 5 exactly (needs the 50 MHz clock: at 10 MHz the divider would be 1 and break the counter width) (baud_rate_gen divides with integer division, keep it exact)
    localparam UART_SAMPLING_RATE = 16;
    localparam UART_RX_FIFO_DEPTH = 16;   // NEW: received bytes the UART keeps until they are read

    typedef enum logic [1:0] {
        IDLE,
        START,
        DATA,
        STOP
    } State;

endpackage
package uart;

    localparam UART_BAUD_RATE = 125000;   // NEW: was 9600; 50 MHz / (125000 x 16) = 25 exactly, also exact at 10 MHz (baud_rate_gen divides with integer division, keep it exact)
    localparam UART_SAMPLING_RATE = 16;
    localparam UART_RX_FIFO_DEPTH = 16;   // NEW: received bytes the UART keeps until they are read

    typedef enum logic [1:0] {
        IDLE,
        START,
        DATA,
        STOP
    } State;

endpackage
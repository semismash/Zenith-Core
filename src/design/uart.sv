package uart;

    localparam UART_BAUD_RATE = 125000;   // NEW: was 9600; 10 MHz / (125000 x 16) = 5 exactly (baud_rate_gen divides with integer division, keep it exact)
    localparam UART_SAMPLING_RATE = 16;

    typedef enum logic [1:0] {
        IDLE,
        START,
        DATA,
        STOP
    } State;

endpackage
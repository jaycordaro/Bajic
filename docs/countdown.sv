module countdown (
    input logic clk, rst_n, go,
    input logic [7:0] start,
    output logic [7:0] count,
    output logic busy
);
    typedef enum logic [1:0] {IDLE, RUN, DONE} state_t;
    state_t state;
    assign busy = state != IDLE;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= IDLE;
            count <= '0;
        end else case (state)
            IDLE: if (go && start != 0) begin
                state <= RUN;
                count <= start;
            end
            RUN: begin
                count <= count - 1'b1;
                if (count == 1) state <= DONE;
            end
            default: state <= IDLE;
        endcase
    end
endmodule

module demo(input logic clk, rst_n, go, input logic [7:0] start,
            output logic [7:0] count, output logic busy);
    countdown u_counter (.*);
endmodule

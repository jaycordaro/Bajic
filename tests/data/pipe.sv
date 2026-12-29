// A small pipeline for tests/test_flow.py. pipe.vcd is its recording:
//   iverilog -g2012 -o pipe pipe.sv pipe_tb.sv && vvp pipe
module alu (
    input  logic       clk, rst_n,
    input  logic [3:0] a, b,
    input  logic       sub,
    output logic [3:0] y
);
  logic [3:0] next;
  always_comb begin
    next = a + b;                                       // ADD
    if (sub) next = a - b;                              // SUB
  end
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) y <= 4'd0;                              // CLEAR
    else        y <= next;                              // STORE
endmodule

module pipe (
    input  logic       clk, rst_n, en,
    input  logic [3:0] a, b,
    input  logic       sub,
    input  logic       ext,
    output logic [3:0] q,
    output logic       done, bad, sum_x, fight, float_x, given_x, count_x, from_ext, late
);
  logic [3:0] a1, b1, y, count, sr;
  logic       sub1, valid1, valid2, cfg, nothing, tag;
  wire        both, bus;
  logic [3:0] ticks;

  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) {a1, b1, sub1} <= '0;
    else if (en) begin
      a1   <= a;                                        // TAKE_A
      b1   <= b;                                        // TAKE_B
      sub1 <= sub;                                      // TAKE_SUB
    end
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) {valid2, valid1} <= '0;
    else        {valid2, valid1} <= {valid1, en};       // VALID
  alu u_alu (.clk, .rst_n, .a(a1), .b(b1), .sub(sub1), .y);
  always_ff @(posedge clk) q <= y & {4{ticks[3]}};      // OUT
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n)              done <= 1'b0;
    else if (ticks == 4'd9)  done <= 1'b1;              // DONE
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) ticks <= '0;
    else        ticks <= ticks + 1'b1;                  // TICK
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) sr <= '0;
    else        sr <= {sr[2:0], en};                    // SHIFT

  // What can make an X.
  always_ff @(posedge clk) if (cfg & 1'b0) tag <= 1'b1; // NEVER
  always_ff @(posedge clk) bad <= tag & valid2;         // USE_TAG
  always_ff @(posedge clk) sum_x <= ^{y, tag};          // USE_SUM
  always_ff @(posedge clk) count <= count + 1'b1;       // COUNT
  assign count_x = |count & rst_n;
  assign both = valid1;                                 // ONE
  assign both = ~valid1;                                // TWO
  assign fight = both;
  assign bus = 1'b0 ? valid1 : 1'bz;                    // OFF
  assign float_x = bus ^ valid1;                        // USE_BUS
  always_ff @(posedge clk) given_x <= en ? 1'bx : 1'b0; // GIVEN
  assign from_ext = ext | valid2;                       // EXT
  always_ff @(posedge clk) late <= nothing;             // USE_NOTHING
  assign cfg = sr[3];                                   // SR3
endmodule

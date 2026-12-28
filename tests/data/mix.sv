// Signals of many kinds, for test_fst.py. mix.vcd and the mix_*.fst files are recordings of this:
//   iverilog -g2012 -o mix mix.sv
//   vvp mix +rec=mix.vcd
//   vvp mix -fst +rec=mix_zlib.fst          and -fst-speed for mix_fastlz, -fst-space for mix_whole
// mix_lz4.fst is from Verilator, with --binary --timing --trace-fst --top-module mix
`timescale 1ns/100ps
module leaf(input logic clk, input logic [7:0] d, output logic [7:0] q);
  typedef enum logic [1:0] {IDLE, RUN, DONE} state_t;
  state_t state = IDLE;
  logic [7:4] odd;
  logic [0:3] up;
  always_ff @(posedge clk) begin
    q <= d;
    odd <= d[3:0];
    up <= d[7:4];
    if (state == DONE) state <= IDLE;
    else state <= state_t'(state + 2'd1);
  end
endmodule

module mix;
  parameter int SIZE = 5;
  logic clk = 0, never, rare = 0, bus;
  logic [7:0] d = 0;
  wire [7:0] q;
  logic [99:0] wide = 0;
  logic [15:0] part;
  logic [31:0] lfsr = 32'h1234567;
  real level = 0.5;
  integer i;
  string file;
  leaf u (.clk, .d, .q);
  leaf v (.clk, .d(q), .q());
  always #5 clk = ~clk;
  initial begin
    if (!$value$plusargs("rec=%s", file)) file = "mix.fst";
    $dumpfile(file);
    $dumpvars(0, mix);
    for (i = 0; i < 160; i++) begin
      @(negedge clk);
      d = lfsr[7:0];
      lfsr = {lfsr[30:0], lfsr[31] ^ lfsr[21] ^ lfsr[1] ^ lfsr[0]};
      wide = {wide[98:0], lfsr[3]};
      level = level * 1.25;
      if (i % 7 == 0) part = {4'bx, lfsr[11:0]};
      else if (i % 7 == 3) part = lfsr[15:0];
      else if (i % 7 == 5) part = 16'bz;
      bus = i % 3 == 0 ? 1'bz : i % 3 == 1 ? 1'bx : 1'b1;
      if (i == 80) rare = 1;
      if (i == 60 || i == 100) $dumpflush;
      if (i == 120) #1 $dumpoff;
      if (i == 130) $dumpon;
    end
    $finish;
  end
endmodule

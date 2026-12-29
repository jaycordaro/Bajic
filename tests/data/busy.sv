// Signals that change a lot, a little and never, for test_activity.py. busy.vcd is its recording:
//   iverilog -g2012 -o busy busy.sv && vvp busy
module bank(input logic clk, rst_n, en, input logic [7:0] d, output logic [7:0] kept, copy, held);
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) kept <= '0;                             // KEPT_RESET
    else if (en) kept <= d;                             // KEPT
  always_ff @(posedge clk) copy <= kept;                // COPY
  always_ff @(posedge clk) held <= en ? d : held;       // HELD
endmodule

module dead(input logic clk, rst_n, start, input logic [3:0] d, output logic [3:0] q);
  logic run, ready;                                     // each waits for the other
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) run <= 1'b0; else if (ready) run <= start;
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) ready <= 1'b0; else if (run) ready <= start;
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) q <= '0; else if (run) q <= d;
endmodule

module busy(input logic clk, clk2, rst_n, en, mode, gate, input logic [7:0] d,
            output logic [7:0] kept, copy, held, output logic [3:0] q, slow, output logic out, tied, open_, glitch);
  logic [7:0] count;
  logic nothing, off, off2, gclk;
  logic [3:0] parts [2];
  logic two;
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) count <= '0; else count <= count + 1'b1;
  bank u_bank(.clk, .rst_n, .en, .d, .kept, .copy, .held);
  dead u_dead(.clk, .rst_n, .start(count[0]), .d(count[3:0]), .q);
  assign tied = 1'b1;
  assign off = mode & count[0];                         // OFF
  assign off2 = ~off;
  assign out = off2;
  assign open_ = nothing;
  assign gclk = clk & gate;
  always_ff @(posedge gclk) slow <= count[5:2];         // SLOW
  always_ff @(negedge clk) parts[0] <= count[4:1];
  always_ff @(negedge clk) parts[1] <= {4{mode}};
  always_ff @(posedge clk2) two <= d[0];                // TWO
  assign glitch = clk ^ mode;                           // twice a cycle
endmodule

module tb;
  logic clk = 0, clk2 = 0, rst_n = 0, en = 0, mode = 0, gate = 0;
  logic [7:0] d = 0;
  wire [7:0] kept, copy, held;
  wire [3:0] q, slow;
  wire out, tied, open_, glitch;
  busy dut(.*);
  always #5 clk = ~clk;
  initial begin
    $dumpfile("busy.vcd");
    $dumpvars(0, tb);
    $dumpvars(0, tb.dut.parts[0], tb.dut.parts[1]);
    #12 rst_n = 1;
    for (int i = 0; i < 40; i++) begin
      @(posedge clk) #1;
      d = 8'(i * 37) & 8'h7f;
      en = i % 10 == 3;
      if (i == 8) gate = 1; else if (i == 12) gate = 0;
    end
    $finish;
  end
endmodule

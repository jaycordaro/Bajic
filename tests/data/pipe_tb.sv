`timescale 1ns/1ns
module tb;
  logic clk = 0, rst_n = 0, en = 0, sub = 0, ext = 0;
  logic [3:0] a = 0, b = 0;
  wire [3:0] q;
  wire done, bad, sum_x, fight, float_x, given_x, count_x, from_ext, late;
  pipe dut (.*);
  always #5 clk = ~clk;
  initial begin
    $dumpfile("pipe.vcd");
    $dumpvars(0, tb.dut);
    #12 rst_n = 1;
    @(negedge clk) en = 1; a = 3; b = 4;
    @(negedge clk) en = 0; a = 0; b = 0;
    repeat (2) @(negedge clk);
    en = 1; a = 9; b = 2; sub = 1;
    @(negedge clk) en = 0; ext = 1'bx;
    repeat (10) @(negedge clk);
    $finish;
  end
endmodule

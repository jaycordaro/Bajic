// Every kind of clock and crossing that clocks.py tells apart. The marks are names for the tests.
module cdc (
    input  logic       a, b, scan_clk, scan, div_en,
    input  logic       rst_n,
    input  logic       pin,
    input  logic [3:0] d,
    output logic [31:0] out
);
    // ---- clocks: one through ports, gates and copies is still the same clock
    logic half, gated, latched, chosen, fast;
    always_ff @(posedge a) if (div_en) half <= ~half;       // DIVIDER
    always_latch if (!a) latched = div_en;
    assign gated = a & latched;
    assign chosen = scan ? scan_clk : b;
    pll u_pll (.refclk(a), .fast(fast));

    logic r_a, r_b, r_gated, r_chosen, r_half, r_fast, r_neg, r_c, r_d;
    always_ff @(posedge a or negedge rst_n) if (!rst_n) r_a <= 0; else r_a <= d[0];
    always_ff @(posedge b) r_b <= d[1];
    always_ff @(posedge gated) r_gated <= r_a;              // SAME
    always_ff @(posedge chosen) r_chosen <= d[2];
    always_ff @(posedge fast) r_fast <= d[3];
    always_ff @(posedge half) r_half <= r_a;                // TO_DIVIDED
    always_ff @(negedge a) r_neg <= r_a;                    // OTHER_EDGE
    always_ff @(posedge a) begin r_c <= d[0]; r_d <= d[1]; end

    // ---- synchronizers
    logic s1, s2, t1, t2, t3, l1, l2, one, e1, e2, e_use, u1;
    always_ff @(posedge b) {s2, s1} <= {s1, r_c};           // TWO
    always_ff @(posedge b) begin t1 <= r_d; t2 <= t1; t3 <= t2; end     // THREE
    always_ff @(posedge b) begin l1 <= r_a & r_gated; l2 <= l1; end     // LOGIC
    always_ff @(posedge b) one <= r_gated;                  // ONE
    always_ff @(posedge b) begin e1 <= r_gated; e2 <= e1; e_use <= e1 ^ e2; end   // EARLY
    logic temp, after;
    always_ff @(posedge b) begin temp = r_neg; after <= temp; end       // TEMP
    always_ff @(posedge b) if (r_neg) u1 <= ~u1;            // CONDITION
    logic [3:0] chain;
    always_ff @(posedge b) begin
        chain[0] <= r_neg;                                  // LOOP
        for (int i = 1; i < 4; i++) chain[i] <= chain[i-1];
    end
    logic p1, p2;
    always_ff @(posedge b) begin p1 <= pin; p2 <= p1; end   // INPUT

    // ---- several bits
    logic [3:0] count, gray, g1, g2, n1, n2, word, bare, held;
    always_ff @(posedge a) begin
        count <= count + 1;
        gray <= (count + 4'd1) ^ ((count + 4'd1) >> 1);
        word <= d;
    end
    always_ff @(posedge b) begin g1 <= gray; g2 <= g1; end  // GRAY
    always_ff @(posedge b) begin n1 <= count; n2 <= n1; end // NOT_GRAY
    always_ff @(posedge b) bare <= word;                    // BARE
    always_ff @(posedge b) if (t2 && !t3) held <= word;     // HELD

    // ---- resets
    logic q1, q2, by_a, by_q;
    always_ff @(posedge b or negedge r_a) if (!r_a) {q2, q1} <= '0; else {q2, q1} <= {q1, 1'b1};    // RELEASE
    always_ff @(posedge b or negedge r_a) if (!r_a) by_a <= 0; else by_a <= d[0];                   // RESET
    always_ff @(posedge b or negedge q2) if (!q2) by_q <= 0; else by_q <= d[0];

    // ---- a memory, and an interface
    logic [3:0] mem [4], good, raw;
    always_ff @(posedge a) if (r_a) mem[count[1:0]] <= word;
    always_ff @(posedge b) good <= mem[g2[1:0]];            // MEMORY
    always_ff @(posedge b) raw <= mem[d[1:0]];              // MEMORY_BARE
    link bus (.clk(a));
    sender u_send (.bus(bus), .d(r_a));
    taker u_take (.clk(b), .bus(bus));

    assign out = {s2, t3, l2, one, e_use, u1, chain[3], p2, g2, n2, bare, held, by_a, by_q, good[0], raw[0],
                  after, r_b, r_chosen, r_half};
endmodule

interface link (input logic clk);
    logic level;
    modport from (input clk, output level);
    modport to (input level);
endinterface

module sender (link.from bus, input logic d);
    always_ff @(posedge bus.clk) bus.level <= d;
endmodule

module taker (input logic clk, link.to bus);
    logic m, s;
    always_ff @(posedge clk) begin m <= bus.level; s <= m; end          // INTERFACE
endmodule

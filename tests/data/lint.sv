// Every mistake that lint.py finds, marked with a name for the tests, and code that only looks like one.
module lint (
    input  logic       clk, rst_n, en,
    input  logic [1:0] sel,
    input  logic [7:0] a, b,
    input  logic       spare,                               // NO_READ
    output logic [7:0] y1, y2, y3, y4, y5,
    output logic [3:0] y6,
    output logic       y7,                                  // NO_DRIVER
    output wire        bus,
    inout  wire        pad
);
    // ---- drivers
    logic [7:0] nothing;                                    // NOTHING
    logic [7:0] half;                                       // HALF
    logic [7:0] upper;                                      // UPPER
    logic       forgotten;                                  // FORGOTTEN
    wire  [7:0] both;
    logic       fixed = 1'b1, _unused;
    assign half[3:0] = a[3:0];
    assign upper = a;
    assign both = a;
    assign both[1:0] = b[1:0];                              // TWICE
    assign _unused = pad;
    assign bus = en ? a[0] : 1'bz, bus = !en ? b[0] : 1'bz;
    assign pad = en ? 1'b0 : 1'bz;
    assign y1 = nothing ^ half ^ both ^ {4'b0, upper[3:0]};

    // ---- logic that keeps a value
    logic [7:0] old;
    always_comb if (en) y2 = a;                             // LATCH
    always @(*) begin
        old[3:0] = b[3:0];
        if (sel == 0) old[7:4] = a[7:4];                    // OLD_LATCH
    end
    always_comb begin y3 = old; if (en) y3 = b; end
    logic [7:0] full, given;
    always @(*) case (sel) 0: full = a; 1: full = b; 2: full = 8'd1; 3: full = 8'd2; endcase
    always @(*) begin given = 0; case (sel) 0: given = a; endcase end

    // ---- loops
    logic l1, l2, l3;
    assign l1 = l2 & en;                                    // LOOP
    through u_through (.i(l1), .o(l2), .free());
    always_comb begin l3 = a[0]; l3 = l3 ^ l2; end
    logic [8:0] carry;
    assign carry[0] = l3;
    for (genvar g = 0; g < 8; g++) assign carry[g+1] = a[g] & b[g] | carry[g] & (a[g] | b[g]);
    logic [7:0] twice, one, two;
    always_comb begin twice = a; one = twice; twice = one ^ b; two = twice; end
    assign y4 = full ^ given ^ carry[8:1] ^ two;

    // ---- registers
    logic [7:0] early, sum;
    always_ff @(posedge clk) early = a;                     // BLOCKING
    always_ff @(posedge clk) begin automatic logic [7:0] t; t = early + 8'd1; sum <= t; end
    always_comb y5 <= sum;                                  // NONBLOCKING
    logic [7:0] mem [4];
    always_ff @(posedge clk) if (en) mem[sel] <= a;
    always_ff @(posedge clk) if (!en) mem[sel] <= b;        // PORTS

    // ---- instances
    assign y6 = mem[sel];                                   // LOSES
    logic [1:0] n1, n2;
    part u_open (.clk, .d(a[3:0]), .q(n1));                 // OPEN
    part u_wide (.clk, .rst_n, .d(a), .q(n2));              // WIDE
    part u_name (.clk, .rst_n(rst), .d({n1, n2}), .q());    // NAME
    assign bus = fixed ? 1'bz : 1'b0;
endmodule

module through (input logic i, output logic o, free);
    assign o = ~i, free = i;
endmodule

module part (input logic clk, rst_n, input logic [3:0] d, output logic [1:0] q);
    logic [1:0] stale;                                      // STALE
    always_ff @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else q <= d[3:2] ^ d[1:0] ^ stale;
endmodule

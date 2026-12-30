# Inspect the hardware behind the RTL

[Bajic](../README.md) · [Setup](setup.md) · Run examples from the repository root.

The schematic, estimate and path examples require [Yosys](setup.md#optional-tools). Open `.venv/bin/python bajic.py examples/soc` and enter `soc_top.u_uart` in the hierarchy.

## Schematics

Right-click `u_baud` and select **Show schematic**.

[![The baud generator schematic shows a counter register with feedback logic.](images/schematic.png)](images/schematic.png)

Follow the counter output through the increment and selection logic and back to the register. Click a cell to locate the RTL that produced it.

"Show schematic" compiles the module as it is used in the design, with its parameters. Registers and
memories are green, operators yellow. Click one to see its code.

- Cells are drawn with the usual symbols: gates, muxes, adders, buffers. `==` is an XNOR and `!=` an XOR,
  with the operator written inside if they compare several bits. Other operators are circles. "all" or "any"
  in a gate means that its one input line is a bus, all or any bits of which count.
- In a mux, 0 and 1 show which input the select, from below, chooses. A triangle marks a clock.
- Without "Gate symbols" in the toolbar, every cell is a box that names its pins.
- A pin says what its wire cannot: `A = 8'h80` is a constant, `B = sh[0]` one bit of the wire. A circle
  marks an active low pin or a falling clock edge.
- When the driver of an input is out of view, the wire says what it is before the pin: the name of the signal
  or, if it has none, what computes it, such as `state == 2'h2`. "…" stands for more logic. Hover over a wire to see the same.

### How can I isolate a signal?

In `u_tx`, right-click `busy` in the source and choose **Show the logic around**.

[![Local schematic around the transmitter busy output.](images/cone.png)](images/cone.png)

The shift register drives the nonzero test for `busy`. Follow the result to the logic that chooses the transmitted bit.

- "Show the logic around" a signal shows what computes it and what uses it, up to the next registers,
  memories, instances and ports. It is in the menus of wires, pins, ports, registers and names in the
  source. Pins that lead out of the view name the signal there.
- A schematic of more than 300 cells is not drawn; look at the logic around a signal instead. That view
  stops at the nearest 120 cells.
- Yosys simplifies: it removes constant and unused logic, and turns "keep the old value" into a
  register's enable. Some cells it synthesizes have no line in the source.
- Delays, `initial` blocks and assertions are left out. Modules without source are empty boxes.
- If other code stops the design from compiling, the module is compiled alone. The status bar says so.
- A module with an interface port that names no modport is drawn as part of the module around it.

## Estimates

Right-click `u_baud` and choose **Show estimates**.

[![Generic estimate for the eight-bit baud counter.](images/estimate.png)](images/estimate.png)

This run found eight register bits and a nine-gate path from `cnt[2]` to `cnt[7]`. Counts and selected paths can vary with the Yosys version.

"Show estimates" compiles a module with Yosys, together with everything below it, into NAND, NOR and NOT
gates. The panel below the source lists the register bits, the gates, and the depth: the most gates in a
row between two registers or ports. Click either end of that path to see its line and highlight it in
the diagram.

- "Gates" counts each gate as one and leaves out registers. "NAND2 equivalents" is the usual gate count of
  a chip: it includes registers and latches and weighs each cell by its area in the open Nangate 45 nm
  library, for example 0.67 for an inverter and 5.67 for a plain register. A register's enable counts as
  a mux; the second number is without these, as with clock gating (the gating cells are not counted).
  Large memories are not included.
- Use the numbers to compare modules, or a module before and after an edit. Depth leaves out wires, cell
  sizes and fanout, so it is not a clock speed, and synthesis tools build faster adders and multipliers.
- Each module is compiled by itself. The numbers of the parts do not add up to the whole, where Yosys
  also removes what the design around them does not use.
- A memory of up to 64 words of up to 128 bits counts as registers. A larger one is listed as memory bits,
  and paths end at it.
- Modules without source are not counted, and paths end at them.

### Area with a cell library

In the estimates panel choose **Cell library** and load [tests/cells.lib](../tests/cells.lib). This tiny test library has illustrative areas. Use your process library for engineering comparisons.

[![Mapped estimate with 135 square micrometers of cell area and a 70 percent fill assumption.](images/library.png)](images/library.png)

The example gives 135 µm² of cells. Dividing by 0.70 yields about 193 µm² of placed area. The tool has yet to account for clock distribution or routing.

"Cell library" in the panel, or `--lib cells.lib` when starting, takes the cells of a chip process from its
Liberty (`.lib`) files. The module is then built from those cells, and the panel shows their area, how many
of each there are, and the depth in cells.

- One file is enough: any corner, one threshold voltage. If the cells are divided over several files,
  choose them together or repeat `--lib`.
- "Cell area" is in µm², assuming that the library gives it so, as nearly all do. "Placed area" is what a
  block takes if cells fill 70% of it. "NAND2 equivalents" divides by the library's smallest NAND2.
- XOR, AOI, mux and enable-register cells are used where the library has them. Scan registers, registers
  with a synchronous reset and cells marked `dont_use` are not.
- The module is built with and without full-adder cells, and the smaller result is shown.
- The smallest cell of each function is used, regardless of its delay. A real chip is larger: it
  needs stronger cells, buffers and a clock tree. Large memories are not included.
- A register or latch type that the library lacks gets a typical size, and the panel says so.

### Longest paths

From the generic estimate for `u_baud`, choose **Longest paths** and select the first row. Click **Fit** to see the entire path.

[![The Paths tab follows the nine gates between two counter bits.](images/paths.png)](images/paths.png)

The first row ends at `cnt[7]`. Compare the shorter path to `tick`. Each row represents the worst bit of one destination signal. Click a gate or endpoint to inspect it and jump to its source when available.

**Most gates first** ranks by depth. With a Liberty library that includes timing tables, **Slowest first** ranks by estimated delay. A shorter path can still take longer.

- The delay of each cell comes from the tables in the `.lib` file, for the pins that it drives and for how fast its input
  changes. Bajic reads tables by input slew and output load (`table_lookup`).
- “Input slew” is assumed where a path starts, and “Output load” for each output port, memory and module without source. They
  begin with values that suit the library.
- “Buffers” assumes a tree of the library's smallest buffer after a cell that drives more than 8 pins, where that is faster.
  Without it, a signal such as an enable for many registers looks far slower than it would be on a chip.
- A path through a cell without a delay is “incomplete”. It comes after the others, with the part of its delay that is known.
- “Beyond the table” means that a load or slew is larger than the library's tables, so that the delay is a guess.
- Not included: wires, clock-to-output and setup of registers, what a register needs to drive its loads, stronger
  cells, and whether a path can ever be used. So this compares paths. It is not a clock speed, and does not replace
  timing analysis. The delay is usually higher than after real synthesis, which uses stronger cells and faster adders.
- Paths through a loop of gates are not listed.

## State machines

Open `.venv/bin/python bajic.py docs/countdown.sv`. Right-click `u_counter` and choose **Show state machines**. The built-in **States** tab works with the base installation.

[![State graph and transition conditions for the countdown example.](images/states.png)](images/states.png)

The double border marks `IDLE` as the reset state. Select the transition to `RUN` to inspect the condition `go && start != 0` in [countdown.sv](countdown.sv#L16). For a module with several machines, select one at the top right.

Click an arrow or a line in the list for the assignment in the source. Open a line to see its conditions one by one, and
click one for its place in the source.

With a recording, the tab follows the cursor of the waves. It marks the state, the last change that led to it, and the
condition that was true at the clock edge. The text at the bottom says the same in words, also for the last clock edge at
which the state stayed. In the list, ✓, ✗ and ? show how each condition went.

- If a signal of a condition was not recorded, the change is shown dashed, with the reason why it is uncertain.
- A value that is not a state is shown as such. “Other codes” is what the code does with these values.
- “No change in lines 40 to 52” stands for code further down that could have replaced the assignment, but did not.
- “Any state” is a transition that does not depend on the state, such as a reset.
- An arrow to a name such as `return_state` goes to the state that this signal holds.

Bajic looks for one register that is set in one clocked block, with the next state in the same block or in combinational
code. It has to have an enum type, a `case` about it, or a name such as `state`. A register that looks like a state machine but
cannot be read is listed with the reason and the line. State machines in a struct, in several registers or in a
netlist are not found.

### ASM chart

Choose **ASM** in the same tab. Switch back to **FSM** to compare the chart with the transition graph.

[![Built-in ASM chart shows the load and decrement operations for the counter.](images/asm.png)](images/asm.png)

In `RUN` the counter decrements on every active edge. The decision tests the old value against one, so the transition to `DONE` coincides with the count reaching zero. Rectangles show state actions, diamonds show decisions and rounded boxes show conditional actions. An arrow marks an assignment to the next state and ↻ marks an implicit hold.

Click a line in a box, or a diamond, for its place in the source. Double-click a next state to go to its chart. With a
recording, the chart marks the way that was taken at the last clock edge.

- The chart has all code of the module that depends on the state, also from other blocks. All of it runs at the same time, so
  the order of independent decisions has no meaning.
- What is the same in every state, such as default values, is in one box at the top. Code there that has conditions is only
  named: click it to see it.
- An `assign` that gives 0 in a state is left out there.
- Reset is not drawn as a decision; “reset” marks the state that it leads to.

## View as ASM + datapath

With [asm2rtl installed](setup.md#optional-tools), run `.venv/bin/python bajic.py docs/countdown.sv`. Right-click `u_counter` and choose **View as ASM + datapath**.

[![asm2rtl chart for the IDLE, RUN and DONE states of countdown.](images/chart.png)](images/chart.png)

Follow [the RTL](countdown.sv) through the chart. A start request with a nonzero count loads the register. RUN decrements it and moves to DONE when its old value is one.

The module opens as a new chart in asm2rtl. asm2rtl can draw datapath operations in the different states as register transfers in the
chart's boxes; what does not depend on the state is under Other logic. Currently, asm2rtl does not fill its Data
plane tab from RTL.

- The module needs a state machine that asm2rtl can read. If it has none, it will report asm2rtl's reason.
- Ports must be plain vectors: no enums, structs or interfaces.
- The chart's parameters have the values of the instance you clicked, and `-D` and `-I` apply. Macros
  that are only defined in another source file, without an include, are not found.

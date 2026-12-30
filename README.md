# Bajic

![Bajić: open-source RTL analysis, design and debugging tool](images/logo.png)

Bajić is a browser and debugging environment for SystemVerilog.  It is named in homage to 
[Isidor Bajić](https://en.wikipedia.org/wiki/Isidor_Baji%C4%87), in the tradition of naming RTL debugging tools after late Romantic Era composers.
Besides RTL browsing and viewing the modules as block diagrams, tracing of drivers and loads,
it offers schematic view (when yosys is installed) as well as gate estimates and area, 
waveform viewing of .vcd or .fst files, and other functions.  
With [asm2rtl](https://github.com/jaycordaro/asm2rtl) installed, FSMs can be viewed as ASM graphs.
Other programs can connect to Bajic using either a socket or an MCP server.  
One usecase for connecting other programs is assist in understanding or debugging complex designs with an LLM.

## Contents

- [Usage](#usage)
- [Hierarchy and search](#hierarchy-and-search)
- [Trace drivers and loads](#trace-drivers-and-loads)
- [Trace list and console](#trace-list-and-console)
- [From the source to the diagram](#from-the-source-to-the-diagram)
- [Schematics](#schematics)
- [Estimates](#estimates)
  - [Longest paths](#longest-paths)
- [Waves](#waves)
  - [Active driver](#active-driver)
  - [Trace back through time](#trace-back-through-time)
  - [Where an X comes from](#where-an-x-comes-from)
- [Clock domains](#clock-domains)
- [Lint](#lint)
- [Activity](#activity)
- [Debug sessions](#debug-sessions)
- [Commands in the terminal](#commands-in-the-terminal)
- [Commands in the console](#commands-in-the-console)
- [Let other programs connect](#let-other-programs-connect)
  - [Connect a language model](#connect-a-language-model)
- [State machines](#state-machines)
  - [ASM chart](#asm-chart)
- [View as ASM + datapath](#view-as-asm--datapath)
- [Limits](#limits)
- [Code](#code)
- [License](#license)

```bash 
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

If you want to use the schematic view and gate and area estimates feature, install yosys if you
have not already:
```bash 
.venv/bin/pip install yowasp-yosys
```

If you want to use asm2rtl pull the asm2rtl repo and install it if you have not already

After installation
```bash
.venv/bin/python bajic.py # start up without any design, load it later inside the tool
.venv/bin/python bajic.py examples/soc          # a folder
.venv/bin/python bajic.py rtl.f -D SYNTHESIS    # a .f file list; -I adds an include folder
.venv/bin/python bajic.py rtl --waves sim.fst   # to start with waves 
```
## Usage
The image below shows the toy soc design in 'examples/soc'. 
![Project Screenshot](images/ex_top.png)
Each box represents a module in the toplevel.  The meaning for the different colors of the modules, and the action of left clicking modules with the different colors are shown in the table, below: 
| Box | Left Click |
|---|---|
| Blue: has submodules | goes down the hierarchy and shows the submodules |
| Green: plain RTL | shows the RTL file on the window to the right of the module browser |
| Yellow, dashed: "RTL in this module" | shows the enclosing module's file |
| Grey, dashed: no source found | shows the line where it is instantiated |

The yellow box stands for the module's own `always` and `assign` code, so signals that pass through it
have somewhere to go.

- The tree on the left opens any instance. The box above it finds modules, instances and signals. See
  below.
- Click a wire to highlight it and list what it connects. Hover for a tooltip.
- Right-click a box for its RTL or the place where it is instantiated.
- Right-click a wire, a pin or a port to trace its drivers or loads. See below.
- Click a signal or instance name in the source to highlight it in the diagram. See below.
- With Yosys installed, right-click a box and choose "Show schematic" for the registers, muxes and
  operators inside, or a signal and "Show the logic around" it. See below.
- With Yosys, "Show estimates" on a box tells how large and how deep the module is. See below.
- "Lint" marks mistakes in the structure, such as signals that nothing drives, latches and loops. See below.
- "Activity" shows which parts of the design change in a recording, and which never do. See below.
- Open the FST or VCD file of a simulation with "Waves" to see signals over time, and their values beside the
  wires and the code. See below.
- Right-click a box and choose "Show state machines" to see its states and transitions, as a
  state graph or an ASM chart. See below.
- With [asm2rtl](https://github.com/jaycordaro/asm2rtl) installed, right-click a box and choose
  "View as ASM + datapath" to open its state machine as a chart. See below.
- Cmd+S saves where you are as a debug session, to go on another day. See below.
- Drag to pan; pinch or Cmd+scroll to zoom; Cmd+0 fits the diagram.
- The gear at the right of the toolbar has the settings: light, dark or the same as the system, which is remembered,
  and "Return to defaults", which also puts the parts of the window back in their places.
- Cmd+[ goes back, Cmd+Up goes to the enclosing module, Cmd+R reads the files again.
- Identical instances from a generate loop or instance array share one box. "Expand arrays" splits them.
- An interface is drawn as one thick wire.

## Hierarchy and search

The tree is shown on the left pane and follows the diagram in the center or right pane. 
Click an instance to open it in the diagram; one without submodules is selected in the
diagram of its parent. Cmd+B toggles visibility of the tree panel.

Cmd+P goes to the search box which is in the same pane above the hierarchy.  You can also just mouse over the search box and click to begin a search.  Return opens the first result, the up and down arrow keys navigate the search results.

- Type part of a name, in any case: `valid`. `*` and `?` are wildcards.
- With a dot it is part of a path: `u_tx.sh` finds `sh` in `u_tx`, `u_cpu.` lists what is in `u_cpu`.
- A signal in several instances of a module is one result. It opens in the instance nearest to the one
  shown; add part of the path to choose another.
- Parameters, types, functions and variables local to a block are not found.
- At most 300 results are listed.

## Trace drivers and loads

A trace follows the signal through ports, up and down the hierarchy, to the code that assigns it
(drivers) or reads it (loads). The places are listed in the Trace tab at the bottom.  To start a trace, 
right click either on a signal or pin in the diagram and select `trace drivers of <signal>` or `trace loads of <signal>`.
You can also right click on logic in the RTL viewer pane on the right and select to trace the driver or signal from there.

In the trace tab on the bottom, the traced object, with the signal highlighted in the diagram it belongs to is shown . A single result opens at once; Back returns. Earlier traces stay in the list; click the signal itself for its declaration.

- Tracing a pin follows only the bits connected to it: a pin on `sync[4]` leads to the driver of bit 4.
  Tracing a wire covers the whole signal.
- A trace stops at the first `assign` or `always`, or at an expression in a port connection such as
  `.d(~q)`. It does not go on to the signals used there.
- Loads are searched from the traced point onwards, not on other branches of the same net.
- An index that is not constant counts as the whole signal.
- Assignments by hierarchical reference from another module (`u_x.sig = 1`) are not found.
- A list ends after about 2000 places.

## Trace list and console

The panel at the bottom has seven tabs. "Console" in the toolbar (Cmd+Shift+M) shows or hides the console.

- "Trace" keeps the last 200 traces, each with the places it found. With an active driver it also shows
  the value and the time. Cmd+R looks up where the lines are now; those that are gone turn grey.
- "Console" logs, with the time, what was opened and shown, every trace with its results, what Yosys did,
  and all messages and errors. Select text to copy it.
- "Waves" shows what a simulation recorded, "Flow" how a value came about, "Clocks" what goes from one clock to
  another, "Activity" how much signals change, and "Lint" mistakes in the structure. See below.

## From the source to the diagram

- Click a signal, port or instance name to highlight it. The diagram that shows it opens if needed;
  Back returns. A signal used only inside one module has no wire, so its box is selected instead.
- Right-click a name for its declaration, drivers and loads. Cmd+click goes to the declaration. This
  also works for signals inside a plain RTL module, which are in no diagram.
- Code belongs to one instance: the one you opened it from, or else the nearest that uses the module.
  The status bar names it. Code of a module that is not instantiated does nothing.
- A struct field stands for the whole variable. Type, function and module names do nothing.

## Schematics

A schematic of a module may be viewed by right clicking the mouse and selecting 'Show schematic' 
This requires [Yosys](https://github.com/YosysHQ/yosys) 0.67 or later: `pip install yowasp-yosys` in the
viewer's environment or in a `.venv` beside `bajic.py`, or a `yosys` on the path. `$YOSYS` can name another one.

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
  or, if it has none, what computes it, such as `state == 2'h2`. "…" stands for more logic. Hover over a wire
  to see the same.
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
- The smallest cell of each function is used, whatever its delay. A real chip is larger: it
  needs stronger cells, buffers and a clock tree. Large memories are not included.
- A register or latch type that the library lacks gets a typical size, and the panel says so.

### Longest paths

“Longest paths” in the panel opens the Paths tab. It lists the longest paths between registers and ports, with one for each
signal that they end at: the worst of its bits. Click a path to see its gates in a drawing, and the code at its end. Click
the start, the end or a gate in the drawing for its details, and for its code if it has a name in the source.

“Most gates first” works without a library. With a cell library that has delays, choose “Slowest first”: a few slow cells can
take longer than many fast ones.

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

## Waves

"Waves" in the toolbar (Cmd+Shift+W), or `--waves sim.fst` when starting, opens an FST or VCD file that a simulation
recorded with `$dumpfile` and `$dumpvars`. The Waves tab at the bottom shows signals over time. The diagram and
the source show the values at its cursor.

- Right-click a wire, a pin, a port or a name in the source and choose "Add … to the waves"; on a box this
  adds its ports. An interface or an array adds each of its signals, an array at most 64.
- Click in the waves to move the cursor; it snaps to a change close by.
- "⇤" and "⇥", or the left and right arrow keys, jog the cursor to the previous and next change of the highlighted
  signal. Click a signal to highlight it.
- "+ Cursor 2" and "+ Cursor 3" place more cursors. One of them is selected: clicks and jogging move that one, and the
  diagram and the source show its values. A new one starts at the selected one, so jog to measure from one change to
  the next. The time between neighbours is in a box below the ruler.
- Select a cursor with its button, its label at the top, which can also be dragged, or the keys 1 to 3. "Remove" takes the
  selected one away. Shift+click places the next cursor right there.
- "Detach" at the right opens the waves in their own window, for example on a second screen. "Put back", or closing
  that window, returns them to their tab.
- `0→1` means that the signal changes at the cursor: the value before and after it. At a clock edge, the
  values before it are what the registers read.
- "Trace active driver" goes to the code that gave a signal its value. See below.
- Pinch or Cmd+scroll to zoom, F to see everything. Drag a name to move it, Backspace removes it, a
  double-click shows the signal in the diagram and source.
- Right-click a signal for hexadecimal, decimal or binary, or to draw it as a curve. Enums show their names.
- The design is found below the testbench by its signal names. The panel says where: "soc_top is tb.dut". If
  that is wrong, set it in the panel's menu.
- Cmd+R reads the source again, and the recording if it has changed. The panel says when the source is newer.
- A wire that stands for several instances, or for some bits of a signal, shows no value.
- For a long simulation, record FST: `vvp sim.vvp -fst` with Icarus Verilog, `--trace-fst` with Verilator. The
  file is far smaller than VCD, and the viewer reads only the signals and the stretch of time it shows. A VCD file
  is read whole, and takes several times its size in memory.
- In a long FST file, a signal that changes very often is drawn as a solid band when zoomed far out, even if it
  pauses in between; a curve then only has a few of its values. Zoom in to see it exactly.
- An FST file can be opened while the simulation is still running, or after it was stopped, as long as the
  `.fst.hier` file is next to it. It shows what was written so far; Cmd+R gets the rest.
- FSDB, WLF and other formats belong to their simulators and are not read.
- Changes within one time step are not kept; the last value counts.

### Active driver

Right-click a wire, a pin, a port, a name in the source or a signal in the waves and choose "Trace active
driver", or press D in the waves. The viewer takes the signal's last change up to the cursor, finds the
assignment that made it, and goes to that line. The cursor moves to the time of the change, or to the clock
edge that caused it, so that the values beside the code are the ones it used. Trace the next signal from there.
The result is also added to the Trace tab, which opens if there is more than one place or a warning.

- To find the assignment, the `always` block is run with the recorded values: `if`, `case`, loops and
  temporary variables count. If only some bits changed, only their drivers are shown. Of a `?:` over several
  lines, the line of the chosen operand is shown.
- "Possible drivers" means that it cannot be decided, mostly because a signal was not recorded; the title
  names it. Tasks and blocks with several `@` or `wait` are not run.
- The code's result is compared with the recorded value. If they differ, the title says so: the source may
  be newer than the simulation, or something outside the design forced the signal.
- Clocked code is assumed to read the values from just before the edge.
- Memories and other unpacked arrays are not traced this way.

### Trace back through time

"Trace … back through time", or T in the waves, shows how a signal got its value at the cursor: the code that
wrote it, what that code read, the code that wrote that, and so on, through registers, logic and ports. The Flow
tab draws one box for each value, with time running from left to right.

- Green is a register, yellow is logic, grey is where the trace ends: an input of the design, a constant, code
  that cannot be run. A box shows the value before and after the change, when it changed, and what was read.
- Click a box to see its code, with the values in the source at the time the code ran.
- Conditions and indexes start with "if". They are followed only where no data was read, as in
  `if (count == 9) done <= 1`. Conditions that could have changed the value but were not met count too, as when
  a signal goes back to its default. Right-click a box and choose "Follow all its inputs" for the rest.
- "Further back" continues where the trace stopped: after about 30 values, or after three steps of a counter.
- Registers are assumed to read the values from just before the clock edge.
- The Trace tab and the console keep the list of steps.

### Where an X comes from

"Trace the origin of X", or X in the waves, follows only the bits that are X or Z, back to where they start, and
goes to that line. If the signal is not X at the cursor, the nearest time when it is counts. Red boxes are
origins. The cause can be:

- a register that was never written, or that only depends on its own old value because it has no reset
- drivers that give different values, no driver that is on, or no driver at all
- a port that is not connected, or an X from outside the design
- code that assigns X itself, or an X that the code does not explain, such as a `force`

An `if` with an X as its condition takes the else branch, as in simulation, so an X can end there unnoticed.
Memories are not recorded in most files; the trace then names the element that was read.

## Clock domains

"Clock domains" in the toolbar (Cmd+Shift+K) colours every box by the clock of the registers in it: one colour for
one clock, stripes for several, grey for none. In a schematic each register has the colour of its clock. Clock wires
have it too, and a legend names the clocks. "Back to standard colours" in the legend, or the same button again, turns
it off.

A clock is followed back through ports, buffers and clock gates to where it starts, so a gated clock is still the
same clock. The output of a divider, of a clock mux or of an instance without source is a clock of its own, and the
list says what it is made from.

The Clocks tab lists every place where a register samples a signal from another clock, the ones to look at first:

| Mark | Meaning | Found |
| --- | --- | --- |
| ✕ | Nothing protects it | no synchronizer, only one register, the first stage of a synchronizer used early |
| ! | Look at it | several bits synchronized one by one, logic before a synchronizer, the same bit synchronized twice, a reset released by another clock |
| ≈ | Related clocks | one clock is made from the other, so timing tools can check it |
| ✓ | Protected | synchronizers of two or more registers, Gray code, held data taken with a synchronized signal, asynchronous FIFO memories, reset synchronizers |

Click a line to go to the register that samples the signal, or its first column for where the signal comes from.
Inputs of the design that go through a synchronizer are listed as well.

This looks at the structure only, so it helps in a review but does not replace a CDC sign-off tool:

- ✓ means that the parts are there. Whether data is held long enough, or a pulse is wide enough, is not checked.
- Inputs of the design have no clock, so one that is sampled without a synchronizer is not reported. The same goes
  for a reset that comes from an input.
- Different clock inputs count as unrelated, even if they come from the same source outside.
- Paths that can never happen are listed too, for example through a mux that is always set the other way.
- Crossings to or from code in a testbench (a top module without ports) are counted, but not listed.

## Lint

"Lint" in the toolbar (Cmd+Shift+L) checks the structure of the design. Boxes with findings inside get a colour, and a
number at the corner that counts the most serious ones; the tooltip names them. Wires are marked as well. Open a blue
box to follow the numbers down to the code. "Back to standard colours" in the legend, or the same button again, turns
it off.

| Mark | Meaning | Found |
| --- | --- | --- |
| ✕ | Wrong | signals or bits that are used but never driven, two drivers for the same bits, combinational loops, latches in `always_comb` |
| ! | Look at it | latches in a plain `always`, inputs of an instance left open, values cut to fewer bits, ports of another width, names that are not declared, `=` for a register and `<=` for logic, memories with two write ports |
| · | Note | signals, inputs or bits that are never read |

With [Verilator](https://verilator.org) 5 installed (for example `brew install verilator`), its lint runs too, in the
background: `verilator --lint-only -Wall` on the same files. "Found by" says who reports a finding, and what both report
is listed once. Click a finding for a link to Verilator's page about the warning. `lint_off` comments in the source count
for Verilator only. `$VERILATOR` can name another program. Without Verilator, only the checks in the table are made.

The Lint tab lists the findings. Click one to go to its code and the signal; the line below the list says what it means.
"Without notes" leaves out what is never read.

- Bits are looked at one by one, also in loops with constant bounds, so a carry chain is not a combinational loop.
- A loop that goes through an adder or another whole-word operation is listed as "perhaps": it may be that no single
  bit depends on itself.
- Loops through `inout` ports, unpacked structs, `always_latch` and modules without source are not found.
- Identical instances give one finding, with the number of instances.
- A signal with `unused` in its name is not reported as never read. Drivers that can give Z may share a wire.
- An `always` block that is meant to be a latch is listed too. `always_latch` says that it is meant.
- What the constants and parameters of this design switch off is not checked.
- Where the source has errors, what is never driven or read is not listed for that module. The code of a testbench (a
  top module without ports) is left out.
- `cnt + 1` cut to the width of `cnt` is not reported. Verilator covers more, but this does not
  replace a sign-off lint tool.

## Activity

"Activity" in the toolbar (Cmd+Shift+A) reads how much every signal changes in the open recording. It colours the
diagram from grey, where nothing changes, to dark purple; "Back to standard colours" in the legend, or the same
button again, turns that off. The Activity tab lists the instances, the ones with the most
toggles first; click one to see only its signals. There are three lists:

- **Never change**: signals that never go from 0 to 1 or back, and the value they have. "Look at these first" are
  those where it starts: an input that the testbench leaves alone, a signal that nothing drives, a select that is
  never on, state machines that wait for each other. Those that only follow from others are in a group of their own,
  and so are constants, and buses of which some bits never change.
- **Busiest**: the signals with the most toggles. The rate is per bit and clock cycle. Orange means that the signal
  changes more than once in a clock cycle.
- **Clock gating**: registers that were clocked while their value stayed the same, those that waste the most first.
  "Under a condition" means that the code has an enable, from which synthesis can make a clock gate. "Every cycle"
  means that it has none, so an enable must be added first.

"Clocking used" is the part of the clock edges that changed a register. If it is low for a whole instance, one clock gate
for all of it may be better than many small ones.

Click a signal to go to its code. Right-click it to add it to the waves or to trace it. To leave out the reset, or to look at
one operation, place Cursor 1 and Cursor 2 in the waves around it, tick "Between cursors 1 and 2" and press "Update".

- It is about one recording: a signal that never changes in it may do so in another test.
- "Could save" counts clock edges times register bits. It is not power: that also depends on cells, wires and the
  clock tree.
- X and Z do not count as toggles, only going from 0 to 1 or back. Several changes at one time count as one, so
  glitches in the logic are not seen in an RTL simulation.
- A signal that goes through ports counts once, where it is driven, so a module whose inputs change while nothing
  happens inside counts as inactive. Clocks are left out of the toggles.
- Memories are not included. Signals that were not recorded are counted in the title.
- The reasons come from the structure of the code. "What decides whether it changes stays the same" names conditions
  that never change, and one of them may not be the real reason.
- A clock whose signal was not recorded has no cycles, so its registers have no rate and are not in the last list.

## Debug sessions

File > Save Session (Cmd+S) saves where you are in a small file, such as `uart_bug.bajic`. File > Open Session,
Recent Sessions or `python bajic.py uart_bug.bajic` goes back there. The bar above the diagram has room for a note, for
example what you suspect.

| Saved | |
| --- | --- |
| Design | the files or folders, `-D` and `-I`, the cell library |
| Recording | the file, and the place of the design in it |
| Waves | the signals with their order, number format and curves, the cursors, and the part in view |
| Place | the module, what is highlighted, the file and line in the source |
| View | the colours of Lint, Clock domains or Activity, the options in the toolbar, the open tab, the sizes of the panels, and whether the waves have their own window |
| Traces | the list in the Trace tab |
| Log | the console, with times; new messages go below it, and a line with the date starts each other day |

Only Cmd+S saves; nothing is saved by itself. If just the note has changed, Bajic asks before it is lost.

- The source and the recording are not in the file, only where they are, relative to the session file. A project folder
  can be moved or shared with its sessions. If a file is not found, Bajic asks where it is.
- If the source has changed, modules, signals and lines are found by their names and text. One message lists what is gone.
- After a new simulation the cursors stay at their times. `python bajic.py uart_bug.bajic --waves other.fst` opens the
  session with another recording.
- A schematic opens as the block diagram of its module. The Flow tab, estimates and the way Back are not saved; every
  flow is in the list of traces.
- The file is text (JSON), so it can go into git. It has names and lines of code from your design, and the log has
  the folders you opened (`~` stands for your home folder): think of that before you share it. "Clear" in the console
  before saving leaves the old log out.

## Commands in the terminal

With `--command`, Bajic answers in the terminal and opens no window. It needs no display then, so it also works in
scripts and on servers.

    python bajic.py tests/data/pipe.sv --waves tests/data/pipe.vcd --command "value pipe.q --at 60ns"
    pipe.q[3:0] = 4'b0111 at 60 ns (last change 45 ns)

| Command | |
| --- | --- |
| `help`, `help trace x` | all commands, or one |
| `design info` | top modules, files, the recording |
| `find <pattern>` | modules, instances and signals by name; `*` and `?` are wildcards |
| `signal info <signal>` | type, direction, declaration |
| `value <signal> --at <time>` | the value and its last change; `--before` reads it right before that time |
| `trace drivers <signal>`, `trace loads <signal>` | the code that writes or reads it |
| `trace active <signal> --at <time>` | the code that gave it that value |
| `trace temporal <signal> --at <time>` | back through registers and logic; `--max-steps` is usually 30 |
| `trace x <signal> --at <time>` | where an X or Z comes from; `--nearest` goes to the nearest time that has one |

- A signal is its full path in the design, or the end of it if that is unique: `u_fetch.irq`. `[3]`, `[7:4]` or `.field`
  takes a part. A time needs its unit: `60ns`, `1.25us`.
- `--command` can be given again. The commands run in order and stop at the first that fails.
- `--format json` writes one line of JSON for each command, with `{"error": {"code": ..., "message": ...}}` for one that
  failed. `revision` stands for exactly this source and recording. Messages go to stderr.
- A trace says how sure it is: `confirmed`, `possible` (something was not recorded, or the code gives another value) or
  `unresolved`. `truncated` means that there is more.
- A saved session can be given instead of the files: `python bajic.py uart_bug.bajic --command "design info"`.

| Exit code | |
| --- | --- |
| 0 | all commands were answered; finding nothing is an answer too |
| 2 | a command, argument or time is wrong |
| 3 | no such signal or value, or no design or recording is open |
| 4 | a file cannot be used, or the analysis failed |
| 130 | interrupted |

## Commands in the console

The same commands can be typed below the log in the Console tab. There, `--at` can be left out: the time is that of the
selected cursor in the waves, and the log shows which one it was. Three more commands change what the window shows:

| Command | |
| --- | --- |
| `show <path>` | opens an instance or a signal in the diagram and the source |
| `cursor <time>` | moves the selected cursor |
| `waves add <signal>` | adds a signal to the waves, once |

Tab completes commands, options and names, one step of a path at a time; if there are several, it lists them, and Escape
closes the list. Up and Down bring back earlier lines; they are not saved. A saved session has the log, but opening it
runs nothing.

The console also has the commands that connected programs may only use with `--edit`:

| Command | |
| --- | --- |
| `reload` | reads the source again, and the recording if it has changed |
| `waves open <file>` | opens another recording |
| `waves remove <signal>` | removes a signal from the waves |
| `save [file]` | saves the session: in its own file, or a new one |

`waves list` shows which signals and cursors there are.

## Let other programs connect

A script or a language model can use the same commands in an open Bajic:
```bash
.venv/bin/python bajic.py rtl --waves sim.fst --listen-local           # ask, and move what the window shows
.venv/bin/python bajic.py rtl --waves sim.fst --listen-local --edit    # and change the session
```
Or switch it on in the settings menu (the gear). Without that, nothing listens.

- **Who:** only programs on this computer, on `127.0.0.1`, that know the port and the session key. The system chooses the
  port; `--listen-local 5555` sets it. The key is new each time.
- **How they learn both:** Bajic prints the name of a file in `~/.bajic` that only you can read. The settings menu can copy
  its path, or the port and the key themselves. The key is in no log and no saved session.
- **What they can do:** ask anything, `show`, `cursor` and `waves add`. With `--edit` also `reload`, `waves open`,
  `waves remove` and `save`; otherwise these are refused. They cannot write to the source, or get its text.
- **What you see:** the port and the number of programs in the status bar, and in the console what they move or change.
- **When it ends:** when you switch it off, close the window, or open another design.

Programs learn the names, connections and values in the design, and can pass them on. A language model may run on another
company's computers.

Requests and answers are lines of JSON, as in [JSON-RPC 2.0](https://www.jsonrpc.org/specification). This asks for a value;
start it with the name of the file:
```python
import json, socket, sys

bajic = json.load(open(sys.argv[1]))
lines = socket.create_connection((bajic["host"], bajic["port"])).makefile("rw", encoding="utf-8")

def ask(method, **params):
    print(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}), file=lines, flush=True)
    return json.loads(lines.readline())

ask("session.authenticate", key=bajic["key"], client="my script")
print(ask("wave.value", signal="pipe.q", at="60ns"))
```
`command.list` describes the methods and their parameters. Each answer has a `revision`; a request that gives one is refused
if the design or the recording has changed since. Keep the connection open until the answer is there: closing it stops the
work. There can be four programs at a time, and an answer may take 30 seconds.

### Connect a language model

Both ways need an open window. Give its session a name, so that it can always be found:
```bash
.venv/bin/python bajic.py tests/data/mix.sv --waves tests/data/mix.vcd --listen-local --name mix
```
Add `--edit` to let the model read the source again or open another recording.

**With MCP** (recommended): the model gets 15 tools and their descriptions from `bajic_mcp.py`, an
[MCP](https://modelcontextprotocol.io) server. Install one more package:
```bash
.venv/bin/pip install -r requirements-mcp.txt
```
Then tell your program about the server once, with the full paths on your computer.

Claude Code:
```bash
claude mcp add bajic -- /path/to/Bajic/.venv/bin/python /path/to/Bajic/bajic_mcp.py --name mix
```
Codex and the ChatGPT desktop app, which share their settings:
```bash
codex mcp add bajic -- /path/to/Bajic/.venv/bin/python /path/to/Bajic/bajic_mcp.py --name mix
```
Start a new chat and ask, for example, “which signals are in mix, and what drives mix.q?”

**Straight to the socket:** for your own scripts, or a model that can run programs on your computer. It needs no
package. Use the Python example above with the file of the session, `~/.bajic/mix.json`, or tell the model:

> Bajic is open on this computer. Connect as “Let other programs connect” in README.md describes, with the file
> `~/.bajic/mix.json`. Do not print the key. Call `command.list` first, then tell me what drives `mix.q`.

A model that runs only in a web browser cannot reach your computer in either way.

With MCP:

- **What it can do:** ask and trace, and move what the window shows. With `--edit` it can also read the source again after
  a change, and open another recording. It cannot save, remove waves or write to the source.
- **What it gets:** names, values, connections, and files with their lines, but no source text. The model may run on another
  company's computers.
- **Which window:** only the one with that name. If it is not open, the model is told so. If you open it again, it is found
  again, with a new key. Two windows cannot have the same name. For a session without a name there is
  `--connection FILE` instead of `--name`.

Names are for macOS and Linux only.

## State machines

“Show state machines” in the menu of a box, or of a module in the hierarchy, opens the States tab. It draws the states and
lists the transitions with their conditions. If a module has several state machines, choose one at the top right. A double
border marks the state after reset.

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

“FSM” and “ASM” at the top right choose the drawing. The ASM chart shows what the machine does in each state: a box with
its outputs and register transfers, diamonds for the decisions, and rounded boxes for what depends on them. Each way ends
at the next state, → for an assignment and ↻ if the state stays because nothing is assigned.

Click a line in a box, or a diamond, for its place in the source. Double-click a next state to go to its chart. With a
recording, the chart marks the way that was taken at the last clock edge.

- The chart has all code of the module that depends on the state, also from other blocks. All of it runs at the same time, so
  the order of independent decisions has no meaning.
- What is the same in every state, such as default values, is in one box at the top. Code there that has conditions is only
  named: click it to see it.
- An `assign` that gives 0 in a state is left out there.
- Reset is not drawn as a decision; “reset” marks the state that it leads to.

This works without asm2rtl. Use asm2rtl, below, to edit a chart.

## View as ASM + datapath

The View as ASM + datapath option appears when an asm2rtl folder is found beside this one, in your home folder, or where the
`ASM2RTL` environment variable points to the asm2rtl location. asm2rtl runs in its own `.venv` if it has one.

The module opens as a new chart in asm2rtl. asm2rtl can draw datapath operations in the different states as register transfers in the
chart's boxes; what does not depend on the state is under Other logic. Currently, asm2rtl does not fill its Data
plane tab from RTL.

- The module needs a state machine that asm2rtl can read. If it has none, it will report asm2rtl's reason.
- Ports must be plain vectors: no enums, structs or interfaces.
- The chart's parameters have the values of the instance you clicked, and `-D` and `-I` apply. Macros
  that are only defined in another source file, without an include, are not found.

## Limits

- A net is drawn per signal, not per bit: all slices of `sync[4:0]` are one wire.
- "Clocks and resets" goes by name (`clk`, `clock`, `rst`, `reset`).
- For modules without source, port directions are a guess.

## Code

- `model.py` reads the design with slang
- `layout.py` places and routes
- `diagram.py` and `source_view.py` are the two panes, and `gates.py` draws the symbols of cells
- `tracing.py` finds drivers and loads
- `trace_view.py` lists them, and `message_view.py` is the panel at the bottom with the tabs
- `source_index.py` finds what a name in the source stands for
- `search.py` finds names
- `nav_view.py` is the panel with the tree
- `bajic.py` is the window, and `cli.py` the arguments and the commands without a window
- `commands.py` has the commands with their parameters and errors, `queries.py` does what they say, and
  `command_text.py` writes the results for people; `command_line.py` is the console with its input line
- `bajic_mcp.py` gives a language model tools that ask the window through `remote.py`
- `remote.py` lets other programs connect: the socket, the key and its file; `remote_view.py` runs what they ask for
- `fsm.py` reads state machines from the code and follows them in a recording, and `state_view.py` is their tab;
  `asm_chart.py` makes an ASM chart of them, and `asm_view.py` draws it
- `asm_link.py` starts asm2rtl
- `yosys_link.py` runs Yosys and `netlist.py` turns its result into a schematic
- `estimate.py` counts gates, and `estimate_view.py` is their panel
- `paths.py` finds the longest paths through them, by cells or by delay, and `path_view.py` is their tab
- `waves.py` reads VCD files and finds the design in a recording, `fst.py` reads FST files, and `wave_view.py` is
  their tab
- `active.py` finds the active driver by running code with recorded values
- `flow.py` repeats that back through time, and `flow_view.py` draws it
- `liberty.py` reads cell libraries, with their delays, for the estimates
- `clocks.py` finds clocks and what crosses between them, and `clock_view.py` lists them
- `lint.py` finds mistakes in the structure, `verilator_link.py` runs Verilator, and `lint_view.py` lists what they find
- `session.py` reads and writes the file of a saved session, and `session_view.py` saves and restores the window
- `activity.py` counts how much signals change, and `activity_view.py` lists that

Tests: `python -m pytest tests` (needs pytest). GitHub runs them on Linux for every pull request, without Yosys, Verilator
and asm2rtl; the summary of the run lists what was skipped.

## License

Copyright 2026 Jay Cordaro. Bajic is under the [Apache License 2.0](LICENSE).

It uses Qt through PySide6, which has its own license: LGPLv3, GPL, or a commercial one. This matters if you pass Bajic on
together with PySide6.

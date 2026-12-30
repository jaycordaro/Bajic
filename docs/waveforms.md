# Debug a simulation recording

[Bajic](../README.md) · [Setup](setup.md) · Run examples from the repository root.

## Waves

Open one source file and its matching recording. Choose either format. Both examples use the same RTL.

```bash
.venv/bin/python bajic.py tests/data/mix.sv --waves tests/data/mix.vcd
.venv/bin/python bajic.py tests/data/mix.sv --waves tests/data/mix_whole.fst
```

"Waves" in the toolbar (Cmd+Shift+W), or `--waves sim.fst` when starting, opens an FST or VCD file that a simulation
recorded with `$dumpfile` and `$dumpvars`. The Waves tab at the bottom shows signals over time. The diagram and
the source show the values at its cursor.

- Right-click a wire, a pin, a port or a name in the source and choose "Add … to the waves"; on a box this
  adds its ports. An interface or an array adds each of its signals, an array at most 64.
- Click in the waves to move the cursor; it snaps to a change close by.

## Measure a clock period

Follow the [register example](../README.md#try-the-example) to place Cursor 1 at 25 ns. Choose **+ Cursor 2** and move it to 15 ns. Select Cursor 1 again.

[![Two cursors at 15 ns and 25 ns span one clock period.](images/cursors.png)](images/cursors.png)

The interval is 10 ns. Compare the first register's value at the earlier edge with the second register's value at the later edge.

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
- Pinch or Cmd+scroll to zoom, F to see everything. Drag a name to move it, Backspace removes it, a
  double-click shows the signal in the diagram and source.
- Right-click a signal for hexadecimal, decimal or binary, or to draw it as a curve. Enums show their names.

## Active driver

Select `mix.v.q` at 25 ns and press **D**.

[![The clocked assignment to q and values before and after 25 ns.](images/mix.png)](images/mix.png)

The two instances share [the same assignment](../tests/data/mix.sv#L13). At the rising edge `v` samples `u`'s previous output, `0x67`, even though `u.q` changes to `0xCF` at that edge.

Right-click a wire, a pin, a port, a name in the source or a signal in the waves and choose "Trace active
driver", or press D in the waves. The viewer takes the signal's last change up to the cursor, finds the
assignment that made it, and goes to that line. The cursor moves to the time of the change, or to the clock
edge that caused it, so that the values beside the code are the ones it used. Trace the next signal from there.
The result is also added to the Trace tab, which opens if there is more than one place or a warning.

### How reliable is this result?

- To find the assignment, the `always` block is run with the recorded values: `if`, `case`, loops and
  temporary variables count. If only some bits changed, only their drivers are shown. Of a `?:` over several
  lines, the line of the chosen operand is shown.
- "Possible drivers" means that it cannot be decided, mostly because a signal was not recorded; the title
  names it. Tasks and blocks with several `@` or `wait` are not run.
- The code's result is compared with the recorded value. If they differ, the title says so: the source may
  be newer than the simulation, or something outside the design forced the signal.
- Clocked code is assumed to read the values from just before the edge.
- Memories and other unpacked arrays are not traced this way.

## Trace back through time

```bash
.venv/bin/python bajic.py tests/data/pipe.sv --waves tests/data/pipe.vcd
```

In Console, enter `waves add pipe.q` and then `cursor 60ns`. For the full comparison add `pipe.clk`, `pipe.a`, `pipe.b`, `pipe.a1`, `pipe.b1` and `pipe.y`. Select `pipe.q` by name.

[![Output register holds 7 at 60 ns after changing at 45 ns.](images/pipeline.png)](images/pipeline.png)

The inputs have advanced since the output changed. Press **T** on the output row to recover the operands that produced it.

[![Flow connects input values 3 and 4 through the pipeline to q.](images/flow.png)](images/flow.png)

Read left to right. The operands at 20 ns feed the addition at 25 ns. The ALU register captures the sum at 35 ns and the output captures it at 45 ns.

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

## Where an X comes from

In the same design, enter `waves add pipe.fight` and `cursor 120ns`. Select the row and press **X**.

[![Flow identifies conflicting drivers of both as the origin of the unknown on fight.](images/conflict.png)](images/conflict.png)

[Two assignments](../tests/data/pipe.sv#L60) drive `both` with `valid1` and its inverse. The recorded X propagates to `fight`. A missing sample would give no evidence of contention.

"Trace the origin of X", or X in the waves, follows only the bits that are X or Z, back to where they start, and
goes to that line. If the signal is not X at the cursor, the nearest time when it is counts. Red boxes are
origins. The cause can be:

- a register that was never written, or that only depends on its own old value because it has no reset
- drivers that give different values, no driver that is on, or no driver at all
- a port that is not connected, or an X from outside the design
- code that assigns X itself, or an X that the code does not explain, such as a `force`

An `if` with an X as its condition takes the else branch, as in simulation, so an X can end there unnoticed.
Memories are not recorded in most files; the trace then names the element that was read.

## Missing or misleading values

If a signal is absent, first check that it was dumped. Open the individual RTL example, since the test folder also contains unrelated designs.

- The design is found below the testbench by its signal names. The panel says where: "soc_top is tb.dut". If
  that is wrong, set it in the panel's menu.
- Cmd+R reads the source again, and the recording if it has changed. The panel says when the source is newer.
- A wire that stands for several instances, or for some bits of a signal, shows no value.

### Large files and timing resolution

- For a long simulation, record FST: `vvp sim.vvp -fst` with Icarus Verilog, `--trace-fst` with Verilator. The
  file is far smaller than VCD, and the viewer reads only the signals and the stretch of time it shows. A VCD file
  is read whole, and takes several times its size in memory.
- In a long FST file, a signal that changes very often is drawn as a solid band when zoomed far out, even if it
  pauses in between; a curve then only has a few of its values. Zoom in to see it exactly.
- An FST file can be opened while the simulation is still running, or after it was stopped, as long as the
  `.fst.hier` file is next to it. It shows what was written so far; Cmd+R gets the rest.
- FSDB, WLF and other formats belong to their simulators and are not read.
- Changes within one time step are not kept; the last value counts.

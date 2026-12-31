# Follow a signal across the hierarchy

[Bajic](../README.md) · [Setup](setup.md) · Run examples from the repository root.

Open the SoC with `.venv/bin/python bajic.py examples/soc`. The UART interrupt can be traced with RTL alone. Use Cmd on macOS and Ctrl on Linux.

## Read the diagram

[![Processor, UART and synchronizer chain in the SoC.](images/hierarchy.png)](images/hierarchy.png)

Follow the bus between the CPU and UART. A thick wire represents an interface. Choose **Expand arrays** to separate repeated flip-flops.

| Box | Left Click |
|---|---|
| Blue: has submodules | goes down the hierarchy and shows the submodules |
| Green: plain RTL | shows the RTL file on the window to the right of the module browser |
| Yellow, dashed: "RTL in this module" | shows the enclosing module's file |
| Grey, dashed: no source found | shows the line where it is instantiated |

The yellow box stands for the module's own `always` and `assign` code, so signals that pass through it
have somewhere to go.

- Click a wire to highlight it and list what it connects. Hover for a tooltip.
- Right-click a box for its RTL or the place where it is instantiated.
- Drag to pan; pinch or Cmd+scroll to zoom; Cmd+0 fits the diagram.
- The gear at the right of the toolbar has the settings: light, dark or the same as the system, which is remembered,
  and "Return to defaults", which also puts the parts of the window back in their places.
- Cmd+[ goes back, Cmd+Up goes to the enclosing module, Cmd+R reads the files again.

## Hierarchy and search

Press Cmd+P or click the search box. Type `u_fetch.irq` and press Return. Use the arrow keys to choose another match. Cmd+B toggles the tree.

[![Search resolves u_fetch.irq to the fetch input.](images/search.png)](images/search.png)

The path is `soc_top.u_cpu.u_fetch.irq`. A leaf appears in its parent's diagram.

- Type part of a name, in any case: `valid`. `*` and `?` are wildcards.
- With a dot it is part of a path: `u_tx.sh` finds `sh` in `u_tx`, `u_cpu.` lists what is in `u_cpu`.
- A signal in several instances of a module is one result. It opens in the instance nearest to the one
  shown; add part of the path to choose another.
- Parameters, types, functions and variables local to a block are not found.
- At most 300 results are listed.

## From the source to the diagram

In [cpu.sv](../examples/soc/cpu.sv#L28), click `irq` in the expression that updates `pc`.

[![Selecting irq in the program counter update highlights its wire.](images/source.png)](images/source.png)

Fetch selects address `8'h80` for an interrupt. Check the enclosing reset and stall conditions before concluding that the PC changes.

- Click a signal, port or instance name to highlight it. The diagram that shows it opens if needed;
  Back returns. A signal used only inside one module has no wire, so its box is selected instead.
- Right-click a name for its declaration, drivers and loads. Cmd+click goes to the declaration. This
  also works for signals inside a plain RTL module, which are in no diagram.
- Code belongs to one instance: the one you opened it from, or else the nearest that uses the module.
  The status bar names it. Code of a module that is not instantiated does nothing.
- A struct field stands for the whole variable. Type, function and module names do nothing.

## Trace drivers and loads

1. Right-click `irq` in the source or its pin in the diagram and choose **Trace drivers**.
2. Follow the single result to [uart.sv line 18](../examples/soc/uart.sv#L18). **Back** returns to the input.
3. From the UART output, choose **Trace loads** to locate the consumer in `u_fetch`.

[![UART assignment and Trace result for the CPU fetch input.](images/irq.png)](images/irq.png)

The trace follows ports through the top level and stops at `assign irq = rx_valid;`. Trace `rx_valid` separately to continue.

### Why did a pin trace find only one stage?

Trace drivers of the `rxd` pin on `u_uart`. Its connection selects `sync[4]`. Compare that with tracing the entire `sync` wire.

[![Trace history shows two assignments in g_sync[3].u_ff.](images/trace.png)](images/trace.png)

Both assignments belong to the final flip-flop. They describe reset and normal operation of one bit.

- Tracing a pin follows only the bits connected to it: a pin on `sync[4]` leads to the driver of bit 4.
  Tracing a wire covers the whole signal.
- A trace stops at the first `assign` or `always`, or at an expression in a port connection such as
  `.d(~q)`. It does not go on to the signals used there.
- Loads are searched from the traced point onwards, not on other branches of the same net.
- An index that is not constant counts as the whole signal.
- Assignments by hierarchical reference from another module (`u_x.sig = 1`) are not found.
- A list ends after about 2000 places.

## Trace list and console

The panel at the bottom includes [States](hardware.md#state-machines) for state transitions and [Paths](hardware.md#longest-paths) for gate paths. "Console" in the toolbar (Cmd+Shift+M) shows or hides the console.

- "Trace" keeps the last 200 traces, each with the places it found. With an active driver it also shows
  the value and the time. Cmd+R looks up where the lines are now; those that are gone turn grey.
- "Console" logs, with the time, what was opened and shown, every trace with its results, what Yosys did,
  and all messages and errors. Select text to copy it.
- "Waves" shows what a simulation recorded, "Flow" how a value came about, "Clocks" what goes from one clock to
  another, "Activity" how much signals change, and "Lint" mistakes in the structure.

[Add a recording](waveforms.md) to check which assignment explains a value at a particular time.

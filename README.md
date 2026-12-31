# Bajic

![Bajić: open-source RTL analysis, design and debugging tool](images/logo.png)

Bajic is an open-source SystemVerilog browser and debugger for FPGA and ASIC engineers. Explore an unfamiliar design, follow a signal through module ports, or load a VCD or FST recording to find the assignment that produced a value.

**Why did `mix.v.q` become `0x67` at 25 ns?**

[![Bajic highlights instance v, the assignment q <= d in mix.sv and the 25 ns rising clock edge.](docs/images/mix.png)](docs/images/mix.png)

At 25 ns, the first register changes from `0x67` to `0xCF`. The second register captures the **previous** value, `0x67`. The highlighted assignment at `mix.sv:13` explains why both values appear at the same clock edge.

<a name="usage"></a>

## Try the example

From the [repository root](docs/setup.md#base-installation) on macOS or Linux, create a virtual environment and open the included design and recording.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python bajic.py tests/data/mix.sv --waves tests/data/mix.vcd
```

1. Open **Console** and enter these commands one at a time.

   ```text
   waves add mix.clk
   waves add mix.d
   waves add mix.u.q
   waves add mix.v.q
   show mix.v.q
   cursor 25ns
   ```

2. In **Waves**, select `mix.v.q` by its name. Zoom in around the cursor until the first 50 ns are visible.
3. Press **D** to trace the active driver. Bajic opens the `always_ff` assignment in `mix.sv`. The source annotations show the values before and after the edge.

The example uses an existing recording. You do not need a simulator or Yosys to try it.

[Installation and troubleshooting](docs/setup.md) · [Waveform controls](docs/waveforms.md)

## Explore your own RTL

```bash
.venv/bin/python bajic.py examples/soc
.venv/bin/python bajic.py rtl.f -D SYNTHESIS -I include
.venv/bin/python bajic.py rtl.f --waves sim.fst
```

Use your project's file list, include paths and defines when possible. The recording must correspond to the elaborated design. Check the hierarchy mapping in **Waves** before interpreting a missing value.

<a name="hierarchy-and-search"></a>
<a name="trace-drivers-and-loads"></a>
<a name="trace-list-and-console"></a>
<a name="from-the-source-to-the-diagram"></a>

## Where does the CPU interrupt come from?

Open `examples/soc`. Type `u_fetch.irq` in the search box, press Return and right-click the signal in the RTL pane. Choose **Trace drivers**. The trace follows the CPU input back through the top level and into the UART.

[![Trace results link the fetch interrupt input to the highlighted UART assignment at uart.sv line 18.](docs/images/irq.png)](docs/images/irq.png)

The single driver is `assign irq = rx_valid;` at `examples/soc/uart.sv:18`. The highlighted net identifies the UART output. To see the consumer, trace **loads** from that output. Bajic reaches `u_fetch` at `cpu.sv:28`. This example needs RTL only.

[Explore hierarchy and search](docs/browse.md) · [Jump from source to diagram](docs/browse.md#from-the-source-to-the-diagram) · [Trace limits](docs/browse.md#trace-drivers-and-loads)

<a name="waves"></a>
<a name="active-driver"></a>
<a name="trace-back-through-time"></a>
<a name="where-an-x-comes-from"></a>

## Which trace should I use?

| Question | Action | Input |
|---|---|---|
| Where can this signal be assigned? | Trace drivers | RTL |
| Who reads this signal? | Trace loads | RTL |
| Which assignment explains the value at this time? | Trace active driver, **D** | RTL and matching recording |
| What did the previous registers capture? | Trace back through time, **T** | RTL and matching recording |
| Where did these X or Z bits originate? | Trace the origin of X, **X** | RTL and matching recording |

The single-letter shortcuts apply when a recorded signal is selected in **Waves**. If Bajic reports several possible drivers, check for missing recorded inputs before drawing a conclusion.

To reproduce the following trace, open `tests/data/pipe.sv` with `--waves tests/data/pipe.vcd`. Add `pipe.q`, select the row at 60 ns and press **T**.

[![Flow graph follows the inputs through the adder and registers to pipe.q at 45 ns.](docs/images/flow.png)](docs/images/flow.png)

In the included `pipe` recording, `q` reads 7 at 60 ns. It last changed at 45 ns. Read the graph from left to right to see inputs 3 and 4 at 20 ns, the addition at 25 ns, the ALU register at 35 ns and the output register at 45 ns. Click a step to see its RTL and evaluation time.

[Compare two clock edges](docs/waveforms.md#measure-a-clock-period) · [Trace a value through time](docs/waveforms.md#trace-back-through-time) · [Find an X or Z](docs/waveforms.md#where-an-x-comes-from)

<a name="clock-domains"></a>
<a name="lint"></a>
<a name="activity"></a>

## What should I check first?

| Review | Try it on | What to look for |
| --- | --- | --- |
| [Clock domains](docs/analysis.md#clock-domains) | `tests/data/cdc.sv` | A four-bit word crosses into a new domain without a synchronizer. |
| [Lint](docs/analysis.md#lint) | `tests/data/lint.sv` | Follow a combinational loop back to the source. |
| [Activity](docs/analysis.md#activity) | `tests/data/busy.sv` with `busy.vcd` | Separate idle inputs from registers that keep receiving clocks. |

Use these findings to guide review. A recognized synchronizer still needs a protocol check. Activity depends on the stimulus in one recording. Run your normal CDC and lint sign-off checks.

<a name="schematics"></a>
<a name="estimates"></a>
<a name="longest-paths"></a>
<a name="state-machines"></a>
<a name="asm-chart"></a>
<a name="area-with-a-cell-library"></a>
<a name="view-as-asm--datapath"></a>

## What hardware does the RTL describe?

Right-click a module and choose [Show schematic](docs/hardware.md#schematics) to inspect registers and operators. On a signal, **Show the logic around** isolates its inputs and consumers.

[Show estimates](docs/hardware.md#estimates) compares gate counts and logic depth across implementations. Add a [Liberty library](docs/hardware.md#area-with-a-cell-library) for approximate cell area. Open [Longest paths](docs/hardware.md#longest-paths) to inspect individual gates or rank paths by delay when the library includes timing tables. Timing closure depends on delays, loads and routing.

Choose **Show state machines** to follow [state transitions](docs/hardware.md#state-machines) or inspect decisions and register transfers in the built-in [ASM chart](docs/hardware.md#asm-chart). To edit a chart, open it in [asm2rtl](docs/hardware.md#view-as-asm--datapath).

<a name="debug-sessions"></a>
<a name="commands-in-the-terminal"></a>
<a name="commands-in-the-console"></a>
<a name="let-other-programs-connect"></a>
<a name="connect-a-language-model"></a>

## How can I repeat a debug session?

Use **File → Save Session** to keep the signal list, cursor positions, trace history and a note in a [`.bajic` file](docs/sessions.md). Keep the matching RTL and recording with it.

To check the pipeline result without opening a window, run

```bash
.venv/bin/python bajic.py tests/data/pipe.sv --waves tests/data/pipe.vcd \
  --command "value pipe.q --at 60ns"
```

```text
pipe.q[3:0] = 4'b0111 at 60 ns (last change 45 ns)
```

[Terminal and JSON output](docs/automation.md) · [Console](docs/automation.md#commands-in-the-console) · [Local socket](docs/automation.md#let-other-programs-connect) · [MCP](docs/automation.md#connect-a-language-model)

<a name="limits"></a>

## What do I need?

| Task | Additional requirement |
|---|---|
| Browse RTL, trace drivers, inspect state machines or use built-in lint | Base installation with PySide6 and pyslang |
| Inspect simulation values, time traces or activity | Matching VCD or FST. Included recordings work without a simulator. |
| Show schematics and estimate area or logic depth | Yosys 0.67 or newer. |
| Estimate cell area for a process | Yosys plus compatible Liberty files |
| Add external diagnostics to lint | Verilator 5 |
| Edit a chart in asm2rtl | A compatible asm2rtl installation |
| Connect an MCP client | Install `requirements-mcp.txt` and explicitly enable a local session. |

See [setup and limits](docs/setup.md) for tool discovery, supported inputs and missing signals.

<a name="code"></a>

## Project information

[Contributing and regenerating screenshots](CONTRIBUTING.md) · [Roadmap](ROADMAP.md)

Bajic honors composer [Isidor Bajić](https://en.wikipedia.org/wiki/Isidor_Baji%C4%87), continuing the tradition of naming RTL debugging tools after composers.

## License

Copyright 2026 Jay Cordaro. Bajic is under the [Apache License 2.0](LICENSE).

Bajic uses Qt through PySide6. PySide6 is available under LGPLv3, GPL or commercial terms. Review those terms when distributing it with Bajic.

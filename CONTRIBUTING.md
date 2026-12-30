# Contributing to Bajic

Start with [setup](docs/setup.md). Run commands from the repository root.

## Regenerate the screenshots

```bash
.venv/bin/python tools/screenshots.py
.venv/bin/python tools/screenshots.py --yosys --asm
```

The first command uses the base dependencies. The second refreshes all images, including the optional [Yosys and asm2rtl views](docs/setup.md#optional-tools). You can use either flag independently. To review a run separately, add `--output /tmp/bajic-preview`.

The generator uses PySide6 with Qt offscreen, temporary settings, the light theme and the bundled designs. It opens a saved session again to verify the restored view. The lint scene uses the built-in checker. The built-in FSM and ASM views use the base dependencies. The optional editor screenshot runs in asm2rtl's Python environment with its own Qt binding. The script copies completed images to `docs/images` after the requested scenes render. It leaves unrequested images alone.

Inspect new PNGs at GitHub reading width and full size. Check the selected instance, cursor, units and source locations against the captions. Fonts, widget metrics and synthesis results can vary by machine. Keep personal paths and connection data out of examples.

## Run tests

```bash
.venv/bin/python -m pip install -r requirements-mcp.txt pytest
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests -ra --tb=short
```

The socket and MCP tests need localhost access. The remote test runs the Python snippet in the [automation guide](docs/automation.md#query-the-open-recording-from-python) against a real Bajic window. CI uses Ubuntu and Python 3.12. Check the skip summary for integrations that require Yosys, Verilator or asm2rtl.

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

[Return to Bajic](README.md)

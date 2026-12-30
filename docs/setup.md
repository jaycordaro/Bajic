# Install Bajic and load a design

[Bajic](../README.md) · [First debug example](../README.md#try-the-example)

## Base installation

These commands use a macOS or Linux shell. CI exercises Python 3.12 on Ubuntu 24.04. If you already have a checkout, start in the repository root and skip the first two commands.

```bash
git clone https://github.com/jaycordaro/Bajic.git
cd Bajic
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python bajic.py examples/soc
```

The base installation uses `PySide6-Essentials` and pyslang. Look for `soc_top` in the hierarchy. Run `.venv/bin/python bajic.py` without arguments to choose files in the GUI. The guides use Cmd for macOS shortcuts. Use Ctrl for the corresponding Qt shortcuts on Linux.

## Load your project

```bash
.venv/bin/python bajic.py rtl.f -D SYNTHESIS -I include
.venv/bin/python bajic.py rtl.f --waves sim.fst
.venv/bin/python bajic.py --help
```

Substitute your file list, defines and include directories. Match the simulation configuration when opening a recording. For one bundled test, open only its named source file. The test directory includes intentionally invalid designs.

## Optional tools

| Task | Installation and discovery | Check |
| --- | --- | --- |
| [Schematics and estimates](hardware.md) | [Yosys](https://github.com/YosysHQ/yosys) 0.67 or newer on PATH, or `.venv/bin/python -m pip install yowasp-yosys`. Set `YOSYS` for another executable. | `yosys -V` or `.venv/bin/yowasp-yosys -V` |
| [Mapped area](hardware.md#area-with-a-cell-library) | Add `--lib cells.lib` for a Liberty file. Repeat for a split library. | Check the library name in the estimates panel. |
| [Additional lint](analysis.md#lint) | Install [Verilator](https://verilator.org) 5, e.g. `brew install verilator`. Set `VERILATOR` for another executable. | `verilator --version` |
| [External chart editor](hardware.md#view-as-asm--datapath) | Follow [asm2rtl's setup](https://github.com/jaycordaro/asm2rtl). Place the checkout beside Bajic, in your home directory or set `ASM2RTL` to its directory. Bajic uses the asm2rtl virtual environment when available. | Look for **View as ASM + datapath** on a module. |
| [MCP](automation.md#connect-a-language-model) | `.venv/bin/python -m pip install -r requirements-mcp.txt` | `.venv/bin/python bajic_mcp.py --help` |

## Troubleshooting

| Symptom | Check first |
| --- | --- |
| Missing module or wrong top | Compare the file list and preprocessor options with the simulation. Inspect **Console** for diagnostics. |
| No value next to a wire | Verify the DUT mapping in Waves, recorded signals and selected bit range. [Recording limits](waveforms.md#missing-or-misleading-values) |
| No schematic | Check the Yosys version and console log. For large modules use **Show the logic around**. |
| No display on a server | Use [terminal commands](automation.md#commands-in-the-terminal). For offscreen Qt dependencies see [the test workflow](../.github/workflows/tests.yml). |
| MCP cannot find Bajic | Check that the window is listening and its name matches the client configuration. |

## Diagram limits

- A net is drawn per signal, not per bit: all slices of `sync[4:0]` are one wire.
- "Clocks and resets" goes by name (`clk`, `clock`, `rst`, `reset`).
- For modules without source, port directions are a guess.

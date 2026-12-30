import os
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import estimate
import model
import bajic
import yosys_link
from source_index import SourceIndex

SOC = Path(__file__).resolve().parent.parent / "examples" / "soc"
CELLS = Path(__file__).resolve().parent / "cells.lib"
needs_yosys = pytest.mark.skipif(not yosys_link.programs(), reason="Yosys is not installed")


# ---- counting, without Yosys

@pytest.fixture
def small(tmp_path):
    (tmp_path / "t.sv").write_text("module t(input logic c, a, output logic y);\n"
                                   "logic [7:4] r;\nendmodule\n")
    design = model.load([str(tmp_path)])

    def read(cells, **names):
        ports = {"c": ("input", 1), "a": ("input", 2), "y": ("output", 9)}
        return estimate.read(
            {"ports": {n: {"direction": d, "bits": [b]} for n, (d, b) in ports.items()},
             "cells": {str(i): {"type": kind, "parameters": {}, "attributes": {},
                                "port_directions": {p: "output" if p in "YQ" else "input"
                                                    for p in pins},
                                "connections": {p: [b] for p, b in pins.items()}}
                       for i, (kind, pins) in enumerate(cells)},
             "netnames": {**{n: {"bits": [b]} for n, (_, b) in ports.items()}, **names}},
            design.tops[0], SourceIndex(design))
    return read


def test_longest_chain(small):
    e = small([("$_NOT_", {"A": 2, "Y": 3}), ("$_NAND_", {"A": 2, "B": 3, "Y": 4}),
               ("$_DFF_P_", {"C": 1, "D": 4, "Q": 5}), ("$_NOT_", {"A": 5, "Y": 9}),
               ("$_DLATCH_P_", {"E": 1, "D": 2, "Q": 7})],
              r={"bits": [6, 5], "offset": 4})
    assert (e.registers, e.latches, e.gates, e.depth) == (1, 1, 3, 2)
    assert (e.start.name, e.start.kind) == ("a", "port")
    assert (e.end.name, e.end.kind) == ("r[5]", "register")
    assert [s.name for s in e.end.symbols] == ["r"] and e.end.where[1] == 2


def test_area(small):
    e = small([("$_NOT_", {"A": 2, "Y": 3}), ("$_NAND_", {"A": 2, "B": 3, "Y": 4})])
    assert e.area == e.gated_area == pytest.approx(1.67)
    e = small([("$_DFF_P_", {"C": 1, "D": 2, "Q": 5}),
               ("$_DFFE_PN0P_", {"C": 1, "D": 2, "Q": 6, "R": 2, "E": 2}),
               ("$_SDFF_PN0_", {"C": 1, "D": 2, "Q": 7, "R": 2}),
               ("$_DLATCH_P_", {"E": 1, "D": 2, "Q": 8})])
    assert e.gated_area == pytest.approx(5.67 + 6.67 + 7.0 + 3.33)      # a latch has no mux
    assert e.area == pytest.approx(e.gated_area + 2.33)


def test_no_chain_and_loop(small):
    e = small([("$_DFF_P_", {"C": 1, "D": 2, "Q": 9})])
    assert (e.gates, e.depth, e.start, e.end) == (0, 0, None, None)
    e = small([("$_NAND_", {"A": 2, "B": 4, "Y": 3}), ("$_NOT_", {"A": 3, "Y": 4})])
    assert (e.gates, e.depth, e.start) == (2, None, None)


# ---- in the window

@pytest.fixture
def window(app, monkeypatch):
    told = []
    for kind in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, kind, lambda *a: told.append(a[1:]))
    w = bajic.Window()
    w.told = told
    w.show()
    yield w
    w.close()


def wait(window):
    end = time.time() + 120
    while window.compiler.running and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    assert not window.compiler.running
    QApplication.processEvents()


def result(window, path):
    window.show_estimate(window.design.find(path))
    wait(window)
    assert not window.told
    return window.estimates[path]


def rows(window):
    view = window.estimate_view.list
    items = [view.topLevelItem(i) for i in range(view.topLevelItemCount())]
    return {i.text(0): i for i in items}


def test_no_yosys(window, monkeypatch):
    monkeypatch.setattr(yosys_link, "programs", lambda: [])
    window.open([str(SOC)])
    window.show_estimate(window.design.find("soc_top.u_cpu"))
    assert window.told[0][0] == "No estimates for cpu" and window.estimate_view.isHidden()


@needs_yosys
def test_panel(window):
    window.open([str(SOC)])
    box = next(i.box for i in window.diagram.boxes if i.box.name == "u_cpu")
    next(a for a in window.diagram.menu_for(box).actions() if a.text() == "Show estimates").trigger()
    assert not window.stop.isHidden()
    wait(window)
    assert not window.estimate_view.isHidden() and window.stop.isHidden()
    assert window.here.path == "soc_top" and window.schematic is None    # the diagram stays
    e = window.estimates["soc_top.u_cpu"]
    # pc 16, instr 16 + valid, uop, bus.addr, bus.wdata, 8 x 16 in the register file
    assert e.registers > 128 and e.gates > 500 and e.depth > 16
    found = rows(window)
    assert found["Register bits"].text(1) == str(e.registers)
    assert e.area > e.gated_area > e.registers * 5.67
    assert "with clock gating" in found["NAND2 equivalents"].text(1)
    window.estimate_view.list.itemClicked.emit(found["Deepest path from"], 1)
    assert window.here.path == "soc_top.u_cpu"
    assert Path(window.source.file).name == "cpu.sv"
    assert "always_ff" in window.source.editor.textCursor().block().text()
    assert e.start.name in window.info.text()

    # A trace does not hide it, and a schematic of the same module is another compilation.
    signal = window.index.signals(window.design.find("soc_top.u_cpu"), "stall")
    window.trace("stall", signal, "drivers")
    assert window.traces.isVisible() and not window.estimate_view.isHidden()
    window.show_estimate(window.design.find("soc_top.u_cpu"))
    assert not window.compiler.running
    window.show_schematic(window.design.find("soc_top.u_cpu"))
    wait(window)
    assert window.schematic and not window.told
    window.reload()
    wait(window)
    assert window.estimates == {} and window.estimate_view.isHidden()


@needs_yosys
def test_from_the_tree(window):
    window.open([str(SOC)])
    menu = window.nav.menu_for(window.nav.tree.find("soc_top.u_uart.u_tx"))
    next(a for a in menu.actions() if a.text() == "Show estimates").trigger()
    wait(window)
    assert window.estimates["soc_top.u_uart.u_tx"].registers == 10


@needs_yosys
def test_known_sizes(window, tmp_path):
    (tmp_path / "t.sv").write_text("""module inv #(int N = 1)(input logic a, output logic y);
          assign y = N[0] ? ~a : a; endmodule
        module t(input logic clk, input logic [9:0] w, input logic [7:4] d, input logic a, b,
                 output logic [3:0] q, output logic [1:0] st, output logic z, g, l, e);
          logic [3:0] big[1024]; logic [3:0] few[4];
          always_ff @(posedge clk) begin big[w] <= d; few[w[1:0]] <= d; q <= big[w] ^ few[w[3:2]];
          end
          always_ff @(posedge clk) case (st) 0: st <= 1; 1: st <= 2; default: st <= 0; endcase
          always_latch if (a) l = b;
          for (genvar i = 0; i < 2; i++) begin : gen
            inv #(.N(i)) u(.a, .y());
          end
          inv #(.N(3)) one(.a(d[6]), .y(z));
          assign e = ~(b & d[7]);
          ghost gh(.a(~a), .y(g));
        endmodule""")
    window.open([str(tmp_path)])
    e = result(window, "t")
    assert (e.registers, e.latches, e.memory, e.missing) == (4 * 4 + 4 + 2, 1, 4096, ["ghost"])
    assert "4,096" in rows(window)["Memory bits"].text(1)
    assert "ghost" in window.estimate_view.about.text()
    e = result(window, "t.gen[1].u")
    assert (e.registers, e.gates, e.depth, e.start.name, e.end.name) == (0, 1, 1, "a", "y")
    e = result(window, "t.gen[0].u")
    assert (e.gates, e.depth, e.start) == (0, 0, None)
    assert list(rows(window)) == ["Register bits", "Gates", "NAND2 equivalents", "Depth"]


@needs_yosys
@pytest.mark.skipif(os.name == "nt", reason="needs a shell")
def test_native_yosys(native, window):
    window.open([str(SOC)])
    e = result(window, "soc_top.u_cpu")
    assert e.start.name.partition("[")[0].endswith("uop") and e.start.where[0].endswith("cpu.sv")
    window.show_end(e.start)
    assert "always_ff" in window.source.editor.textCursor().block().text()


@needs_yosys
def test_path_from_a_missing_module(window, tmp_path):
    (tmp_path / "t.sv").write_text("""module t(input logic a, output logic y);
          logic m; ghost one(.a(a), .y(m)); assign y = ~m; endmodule""")
    window.open([str(tmp_path)])
    e = result(window, "t")
    assert (e.start.name, e.end.name, e.depth) == ("one.y", "y", 1)
    window.show_end(e.start)
    assert [i.box.name for i in window.diagram.boxes if i.selected] == ["one"]
    assert window.source.editor.textCursor().blockNumber() == 1
    window.show_end(estimate.End("a signal without a name", "register"))
    assert "without a name" in window.info.text()


@needs_yosys
def test_stop(window):
    window.open([str(SOC)])
    window.show_estimate(window.design.find("soc_top"))
    window.stop.click()
    QApplication.processEvents()
    assert not window.compiler.running and window.estimate_view.isHidden() and not window.told


# ---- with a cell library

@needs_yosys
def test_library(window, monkeypatch):
    window.open([str(SOC)])
    simple = result(window, "soc_top.u_cpu")
    assert not window.estimate_view.simple.isEnabled()
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a: ([str(CELLS)], ""))
    window.estimate_view.library.menu().actions()[0].trigger()
    wait(window)                                         # the module shown is estimated again
    e = window.estimates["soc_top.u_cpu"]
    assert e.library is window.library and e.registers == simple.registers and not e.replaced
    counts = {name: n for name, n, _ in e.cells}
    assert counts["EDFF_1"] == 128 and counts["DFFR_1"] == 58            # the register file; the rest
    assert sum(counts.values()) == e.gates + e.registers
    assert e.square == pytest.approx(sum(n * e.library.cells[c].area for c, n in counts.items()))
    assert e.area == pytest.approx(e.square / 2)
    found = rows(window)
    assert "Gates" not in found and found["Cell area"].text(1).startswith(f"{e.square:,.0f} µm²")
    assert found["Cells"].childCount() == len(e.cells)
    assert found["Depth"].text(1) == f"{e.depth} cells"
    assert (e.start.kind, e.end.kind) == ("register",) * 2 and e.start.symbols and e.end.where

    window.estimate_view.library_dropped.emit()
    wait(window)
    assert window.estimates["soc_top.u_cpu"].gates == simple.gates and "Gates" in rows(window)
    assert not window.told


@needs_yosys
def test_full_adders(window, tmp_path):
    (tmp_path / "t.sv").write_text("""module t(input logic clk, input logic [7:0] a, b, c,
                                             output logic [15:0] p, output logic q);
          always_ff @(posedge clk) p <= a * b; mux m(.*); endmodule
        module mux(input logic [7:0] a, b, output logic q); assign q = a[0] ? a[1] : b[1]; endmodule""")
    window.use_library([str(CELLS)])
    window.open([str(tmp_path)])
    e = result(window, "t")
    assert e.adders > 30 and "full adders" in rows(window)["Cells"].text(1)
    without = estimate.read(window.compiler.output("netlist.json"), e.module, window.index,
                            library=window.library)
    assert without.adders == 0 and e.square < without.square
    assert result(window, "t.m").adders == 0


@needs_yosys
def test_cells_that_the_library_lacks(window, tmp_path):
    """Its registers only have the inverse as output, and there are no latches."""
    text = CELLS.read_text().replace('(Q) { direction : output; function : "IQ"; }',
                                     '(QN) { direction : output; function : "IQN"; }')
    (tmp_path / "t.lib").write_text(text)
    (tmp_path / "t.sv").write_text("""module t(input logic clk, rst, en, a, output logic y, z, g);
          logic r, s;
          always_ff @(posedge clk or posedge rst) if (rst) r <= 1; else r <= a ^ s;
          always_ff @(posedge clk) s <= r & a & ~s;
          always_latch if (en) y = r;
          ICG_1 gate(.CK(clk), .EN(en), .GCK(g));
          ghost gh(.a(a), .y(z));
        endmodule""")
    window.use_library([str(tmp_path / "t.lib")])
    window.open([str(tmp_path / "t.sv")])
    e = result(window, "t")
    counts = {name: n for name, n, _ in e.cells}
    assert (e.registers, e.latches, e.replaced, e.missing) == (2, 1, 1, ["ghost"])
    assert (counts["DFFR_1"], counts["DFF_1"], counts["ICG_1"], counts["$_DLATCH_P_"]) == (1, 1, 1, 1)
    assert dict((n, a) for n, _, a in e.cells)["$_DLATCH_P_"] == pytest.approx(3.33 * 2)
    assert e.start.name in ("r", "s", "a") and e.end.name in ("r", "s")
    assert "no cell for 1" in window.estimate_view.about.text()


@needs_yosys
def test_change_library_while_estimating(window, tmp_path):
    window.open([str(SOC)])
    window.show_estimate(window.design.find("soc_top.u_uart"))
    window.use_library([str(CELLS)])
    wait(window)
    assert window.estimates["soc_top.u_uart"].library.name == "tiny"
    (tmp_path / "bad.lib").write_text("library (x) { }")
    window.use_library([str(tmp_path / "bad.lib")])
    assert window.told[-1][0] == "Cannot use the cell library" and window.library.name == "tiny"
    assert not window.compiler.running and window.estimates

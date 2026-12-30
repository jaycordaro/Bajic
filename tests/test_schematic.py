import os
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QMessageBox

import model
import netlist
import bajic
import yosys_link
from netlist import Netlist

SOC = Path(__file__).resolve().parent.parent / "examples" / "soc"
needs_yosys = pytest.mark.skipif(not yosys_link.programs(), reason="Yosys is not installed")


# ---- the netlist reader, without Yosys

class FakeModule:
    path = "t"

    class design:
        find = staticmethod(lambda path: None)


def bit_cell(kind, inputs, outputs, **parameters):
    return {"type": kind, "parameters": parameters, "attributes": {"src": "a.sv:7.3-7.9|b.sv:1.1"},
            "port_directions": {**dict.fromkeys(inputs, "input"), **dict.fromkeys(outputs, "output")},
            "connections": {**inputs, **outputs}}


def read(ports, cells, names):
    """ports: {name: (direction, bits)}"""
    return Netlist({"ports": {n: {"direction": d, "bits": b} for n, (d, b) in ports.items()},
                    "cells": cells,
                    "netnames": {n: {"bits": b} for n, b in names.items()}}, FakeModule)


def pins(contents, box):
    b = next(b for b in contents.boxes if box in (b.id, b.name))
    return {p.name: p for p in b.pins}


def test_what_a_wire_cannot_say_is_on_the_pin():
    a, y = [2, 3, 4, 5], [6, 7, 8, 9]
    n = read({"a": ("input", a), "y": ("output", y)},
             {"c": bit_cell("$add", {"A": a, "B": [3, 4, "1", "0"], "C": [2, 2, 2], "D": ["x"] * 4,
                                     "E": ["0", "1", "x", "1"], "F": [5, 3], "G": [99, 99]},
                            {"Y": y})}, {"a": a, "y": y, "loose": [99]})
    found = pins(n.contents(), "+")
    assert list(found) == ["A", "B[1:0] = a[2:1]", "B[3:2] = 2'h1", "C = 3 × a[0]", "D = x",
                           "E = 4'b1x10", "F = bits of a", "G = loose, not driven", "Y"]
    assert found["B[1:0] = a[2:1]"].nets == found["A"].nets == ["port a"]
    assert found["D = x"].nets == []
    assert n.boxes[0].where == ("a.sv", 7)


def test_output_port_in_pieces_and_two_drivers():
    n = read({"a": ("input", [2]), "y": ("output", [2, "1", 3])},
             {"t1": bit_cell("$tribuf", {"A": [2]}, {"Y": [3]}),
              "t2": bit_cell("$tribuf", {"A": [2]}, {"Y": [3]})}, {"y": [2, "1", 3]})
    assert [(p.name, p.nets) for p in n.ports] == [
        ("a", ["port a"]), ("y[0]", ["port a"]), ("y[1] = 1", []), ("y[2]", ["t1.Y"])]
    assert pins(n.contents(), "t2")["Y"].nets == ["t1.Y"]


def test_register():
    n = read({"c": ("input", [2]), "q": ("output", [4])},
             {"r": bit_cell("$adffe", {"CLK": [2], "ARST": [3], "EN": [2], "D": [4]}, {"Q": [4]},
                            CLK_POLARITY="1", ARST_POLARITY="0", EN_POLARITY="0" * 32,
                            ARST_VALUE="1")}, {"q": [4]})
    box, = n.boxes
    assert (box.kind, box.name, box.module, box.params) == \
        ("reg", "q", "register", "asynchronous reset to 1")
    assert [p.name.split(" ")[0] for p in box.pins if p.low] == ["ARST", "EN"]


def test_symbols():
    def symbol(kind, a, b=()):
        n = read({"a": ("input", [2, 3, 4])}, {"g": bit_cell(
            kind, {"A": a, "B": list(b)} if b else {"A": a}, {"Y": [9]})}, {"a": [2, 3, 4]})
        s = n.boxes[0].symbol
        return s and (s.shape, s.inverted, s.text)
    assert symbol("$and", [2], [3]) == ("and", False, "")
    assert symbol("$xnor", [2, 3], [3, 4]) == ("xor", True, "")
    assert symbol("$eq", [2], [3]) == ("xor", True, "")
    assert symbol("$eq", [2, 3], [3, 4]) == ("xor", True, "==")
    assert symbol("$ne", [2, 3], [3, 4]) == ("xor", False, "!=")
    assert symbol("$reduce_and", [2, 3, 4]) == ("and", False, "all")
    assert symbol("$reduce_or", [2, 90, 4]) == ("or", False, "any")
    assert symbol("$logic_not", [2]) == ("not", True, "")
    assert symbol("$logic_not", [2, 3]) == ("or", True, "any")
    assert symbol("$add", [2, 3], [3, 4])[0] == "adder"
    assert symbol("$lt", [2, 3], [3, 4]) == ("op", False, "<")
    assert symbol("$fa", [2], [3]) is None               # stays a box


def test_gate_inputs_as_separate_lines():
    cell = bit_cell("$reduce_and", {"A": [2, 3]}, {"Y": [9]})
    n = read({"a": ("input", [2]), "b": ("input", [3])}, {"g": cell}, {"a": [2], "b": [3]})
    assert n.boxes[0].symbol.text == ""


def test_wires_without_a_name_say_what_computes_them():
    s, a, b = [2, 3], [4, 5], [6, 7]
    names = {"s": s, "a": a, "b": b, "en": [8], "sum": [20, 21]}

    def hint(kind, more={}, **inputs):
        cells = {"g": bit_cell(kind, inputs, {"Y": [90, 91]}), **more}
        n = read({k: ("input", v) for k, v in names.items() if k != "sum"}, cells, names)
        return n.contents().nets["g.Y"].hint
    equal = {"e": bit_cell("$eq", {"A": s, "B": ["0", "1"]}, {"Y": [30]})}
    assert hint("$eq", A=s, B=["0", "1"]) == "s == 2'h2"
    assert hint("$mux", equal, A=a, B=b, S=[30]) == "(s == 2'h2) ? b : a"
    assert hint("$pmux", equal, A=a, B=b + a, S=[30, 8]) == "case s"
    assert hint("$logic_not", A=s) == "s == 0"
    assert hint("$reduce_bool", A=[8, 30], more=equal) == "en | (s == 2'h2)"
    assert hint("$reduce_and", A=a) == "&a"
    assert hint("$add", A=[4], B=[5, "0"]) == "a[0] + a[1]"
    assert hint("$not", A=[8, 7]) == "~{b[1], en}"
    assert hint("$dff", D=a, CLK=[8]) == "register, line 7"
    assert hint("$not", {"e": bit_cell("$mux", {"A": a, "B": b, "S": [8]}, {"Y": [30, 31]})},
                A=[31]) == "~((en ? b : a)[1])"
    deep = {f"d{i}": bit_cell("$not", {"A": [i]}, {"Y": [i + 1]}) for i in range(40, 45)}
    assert hint("$and", deep, A=[45], B=[8]) == "~~… & en"
    assert hint("$not", deep, A=[45]) == "invert, line 7"      # says more than ~~~…
    # A signal has its own name.
    n = read({"a": ("input", a)}, {"g": bit_cell("$not", {"A": a}, {"Y": [20, 21]})}, names)
    assert n.contents().nets["g.Y"].hint == "sum"


def chain(length):
    """in -> gates -> register r -> gates -> out"""
    cells = {f"g{i}": bit_cell("$not", {"A": [i]}, {"Y": [i + 1]}) for i in range(2, 2 + length)}
    middle = 2 + length // 2
    cells[f"g{middle}"] = bit_cell("$dff", {"CLK": [1], "D": [middle]}, {"Q": [middle + 1]})
    return read({"clk": ("input", [1]), "in": ("input", [2]), "out": ("output", [2 + length])},
                cells, {"clk": [1], "in": [2], "out": [2 + length], "r": [middle + 1],
                        "before": [middle], "after": [middle + 2]}), middle


def test_around_ends_at_registers():
    n, middle = chain(10)

    def around(name):
        key = next(k for k, net in n.nets.items() if net.name == name)
        contents, complete = n.around([key])
        assert complete
        return contents, [int(b.id[1:]) for b in contents.boxes]
    contents, cells = around("before")
    assert cells == list(range(2, middle + 1))
    assert [p.name for p in contents.ports] == ["in"]
    assert {"CLK = clk", "Q = r", "D"} == set(pins(contents, f"g{middle}"))
    contents, cells = around("after")
    assert cells == list(range(middle, 12))
    # The register's own signal: both what is stored and what uses it.
    assert around("r")[1] == list(range(2, 12))


def test_inputs_that_are_not_drawn_say_what_drives_them():
    n = read({"clk": ("input", [1]), "a": ("input", [2]), "b": ("input", [3])},
             {"en": bit_cell("$and", {"A": [2], "B": [3]}, {"Y": [4]}),
              "r": bit_cell("$dffe", {"CLK": [1], "EN": [4], "D": [2]}, {"Q": [5]}),
              "g": bit_cell("$not", {"A": [5]}, {"Y": [6]})},
             {"clk": [1], "a": [2], "b": [3], "q": [5], "y": [6]})
    contents, _ = n.around(["g.Y"])
    assert {"EN = a & b", "D = a", "CLK = clk"} <= set(pins(contents, "r"))


def test_limits(monkeypatch):
    n, middle = chain(20)
    monkeypatch.setattr(netlist, "MAX_AROUND", 5)
    contents, complete = n.around([f"g{middle}.Q"])
    assert not complete
    assert sorted(int(b.id[1:]) for b in contents.boxes) == list(range(middle - 2, middle + 3))
    monkeypatch.setattr(netlist, "MAX_CELLS", 5)
    assert n.contents().boxes == [] and "20 cells" in n.contents().note


# ---- preparing the design for Yosys

def test_yosys_in_the_venv_beside_the_viewer(tmp_path, monkeypatch):
    script = tmp_path / ".venv" / "bin" / "yowasp-yosys"
    script.parent.mkdir(parents=True)
    script.touch()
    monkeypatch.setattr(yosys_link, "__file__", str(tmp_path / "yosys_link.py"))
    monkeypatch.setattr(yosys_link.shutil, "which", lambda name: None)
    monkeypatch.setattr(yosys_link.importlib.util, "find_spec", lambda name: None)
    monkeypatch.delenv("YOSYS", raising=False)
    assert yosys_link.programs() == [[str(script.resolve())]]


def test_stubs(tmp_path):
    (tmp_path / "t.sv").write_text("""module t(input logic a, input logic [6:0] v, output logic y);
        ghost #(.N(3)) g(.a, .v(v[3:1]), .y, .nc()); ghost #(.M(1)) h(.a, .v); other #(4) o(a, v);
        endmodule""")
    text = yosys_link.stubs(model.load([str(tmp_path)]))
    assert text.splitlines() == [
        "(* blackbox *) module ghost #(parameter N = 0, parameter M = 0) (input logic [0:0] a, "
        "input logic [6:0] v, output logic [0:0] y, input logic [0:0] nc); endmodule",
        "(* blackbox *) module other #(parameter P1 = 0) (input logic [0:0] port_1, "
        "input logic [6:0] port_2); endmodule"]


def test_can_stand_alone(tmp_path):
    (tmp_path / "t.sv").write_text("""interface i #(int W = 1)(); logic [W-1:0] d; endinterface
        module m #(parameter type T = logic, int N = 1)(output T q); endmodule
        module b(i p); endmodule
        module t; m #(.T(int)) typed(); m #(.N(2)) sized(); i plain(); i #(4) wide();
        b b1(.p(plain)); b b2(.p(wide)); endmodule""")
    design = model.load([str(tmp_path)])
    assert {n: yosys_link.can_stand_alone(design.find("t." + n))
            for n in ("typed", "sized", "b1", "b2")} == \
        {"typed": False, "sized": True, "b1": True, "b2": False}


class Files:
    def __init__(self, *files):
        self.files = files


@pytest.mark.parametrize("name, path", [
    ("home/ann/rtl/a.sv", "/home/ann/rtl/a.sv"),               # the Python build
    ("bajic-tmp/x/a.sv", "/tmp/x/a.sv"),                       # the same, with _mounts()
    ("/home/ann/rtl/a.sv", "/home/ann/rtl/a.sv"),
    ("../../home/ann/rtl/a.sv", "/home/ann/rtl/a.sv"),         # a native build
    ("../x/a.sv", "/tmp/x/a.sv"),
    ("deep/a.sv", "/tmp/work/deep/a.sv"),
    ("../other/a.sv", "/tmp/other/a.sv"), ("stubs.sv", "/stubs.sv")])      # not in the design
def test_file_names_of_yosys(name, path):
    design = Files("/tmp/other/b.sv", "/home/ann/rtl/a.sv", "/tmp/x/a.sv", "/tmp/work/deep/a.sv")
    assert yosys_link.source_file(design, name, "/tmp/work") == path


def test_errors_name_files_without_their_folder():
    design = Files("/home/ann/a b/t.sv")

    def reason(line):
        return yosys_link._reason(design, line, lambda n: yosys_link.source_file(design, n, "/tmp/work"))
    for name in ("home/ann/a b/t.sv", "/home/ann/a b/t.sv", "../../home/ann/a b/t.sv"):
        assert reason(f"{name}:2: ERROR: no") == "t.sv:2: ERROR: no"
    assert reason("share/x.v:2: ERROR: no") == "share/x.v:2: ERROR: no"


def test_code_of_a_register_not_its_declaration():
    declared = netlist.declarations({"netnames": {"q": {"attributes": {"src": "a.sv:3.5-3.6"}}, "n": {}}})
    assert netlist.places("a.sv:3.5-3.6|a.sv:7.3-9.6|b.sv:1.1", declared) == [("a.sv", 7), ("b.sv", 1)]
    assert netlist.places("a.sv:3.5-3.6", declared) == [("a.sv", 3)]
    assert netlist.places("", declared) == []


# ---- in the window, with Yosys

@pytest.fixture
def window(app, monkeypatch):
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[1:]))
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


def schematic(window, path, signal=""):
    module = window.design.find(path)
    paths = [s.hierarchicalPath for s in window.index.signals(module, signal)] if signal else ()
    window.show_schematic(module, signal, paths)
    wait(window)
    return {i.box.name: i.box for i in window.diagram.boxes}


def lit(window):
    return {w.net.name for w in window.diagram.wires if w.lit}


def test_no_yosys(window, monkeypatch):
    monkeypatch.setattr(yosys_link, "programs", lambda: [])
    window.open([str(SOC)])
    schematic(window, "soc_top.u_cpu")
    assert "-m pip install yowasp-yosys" in window.told[0][1]
    assert window.schematic is None and window.stop.isHidden()


@needs_yosys
def test_show_schematic(window):
    window.open([str(SOC)])
    box = next(i.box for i in window.diagram.boxes if i.box.name == "u_uart")
    actions = {a.text(): a for a in window.diagram.menu_for(box).actions()}
    actions["Show schematic"].trigger()
    assert not window.stop.isHidden()
    wait(window)
    assert window.stop.isHidden() and window.schematic
    boxes = {i.box.name: i.box for i in window.diagram.boxes}
    assert boxes["u_tx"].target.path == "soc_top.u_uart.u_tx"
    assert "schematic" in window.crumbs.text()
    assert Path(window.source.file).name == "uart.sv"

    boxes = schematic(window, "soc_top.u_uart.u_tx")
    items = {i.box.name: i for i in window.diagram.boxes}
    assert items["mux"].node.shape and not items["sh"].node.shape
    mux = items["mux"]
    assert "".join(p.name[0] for p, _ in mux.node.left) in ("ABS", "ABBS")   # the select is last
    for i, (pin, key) in enumerate(mux.node.left):
        assert mux.pin_at(QPointF(2, mux.node.pin_y(i) - mux.node.y)) == (pin, key)
    window.grab()
    window.symbols.setChecked(False)
    assert not any(i.node.shape for i in window.diagram.boxes)
    window.symbols.setChecked(True)
    assert {"sh", "&&", "!", "mux", "≠ 0"} == set(boxes)
    window.click(boxes["&&"])
    assert "start && !busy" in window.source.editor.textCursor().block().text()
    window.clocks.setChecked(False)
    assert "clk" not in {w.net.name for w in window.diagram.wires}
    window.back()
    assert window.here.path == "soc_top.u_uart" and window.schematic
    window.back()
    assert window.here.path == "soc_top" and window.schematic is None


@needs_yosys
@pytest.mark.parametrize("symbols", [True, False])
def test_inputs_say_what_drives_them_from_out_of_view(window, symbols):
    window.symbols.setChecked(symbols)
    window.open([str(SOC)])
    schematic(window, "soc_top.u_cpu.u_lsu")
    d = window.diagram
    assert d.hints and not any(h.isVisible() for h in d.hints)         # all of it is in view

    def visible():
        view = d.mapToScene(d.viewport().rect()).boundingRect()
        for h in d.hints:
            assert h.isVisible() == (view.contains(h.pin)
                                     and not any(view.contains(s) for s in h.sources))
            if h.isVisible():                       # not cut off at the left, and moved only then
                left = h.sceneBoundingRect().left()
                assert left >= view.left()
                assert h.pos() == h.pin or left < view.left() + 4
                moved.append(h.pos() != h.pin)
        return {h.text for h in d.hints if h.isVisible()}
    moved = []
    d.zoom(4)
    seen = set()
    for x in range(0, d.horizontalScrollBar().maximum() + 1, 40):
        d.horizontalScrollBar().setValue(x)
        seen |= visible()
    assert "clk" in seen and all(seen) and set(moved) == {True, False}
    boxes = [i.sceneBoundingRect().adjusted(12, 12, -12, -12) for i in d.boxes]
    for h in d.hints:                               # there is room for them between the boxes
        place = h.boundingRect().translated(h.pin)
        assert not any(place.intersects(b) for b in boxes)
    window.grab()
    d.fit()
    assert not visible()
    window.go(window.design.find("soc_top.u_cpu"))
    assert not d.hints                              # not in block diagrams


@needs_yosys
def test_identical_registers_stay_apart(window):
    window.open([str(SOC)])
    boxes = schematic(window, "soc_top.u_cpu.u_lsu")
    assert {"bus.valid", "bus.write", "bus.addr", "bus.wdata"} <= set(boxes)


@needs_yosys
def test_logic_around_a_signal(window):
    window.open([str(SOC)])
    boxes = schematic(window, "soc_top.u_cpu.u_fetch", "irq")
    assert set(boxes) == {"mux", "pc"}
    assert lit(window) == {"irq"}
    assert "logic around irq" in window.crumbs.text()
    # From a net in the schematic to the logic around that.
    net = next(w.net for w in window.diagram.wires if not w.net.name)
    window.diagram.logic_wanted.emit(net)
    assert "logic around a wire" in window.crumbs.text()
    window._crumb_clicked("#schematic")
    assert len(window.diagram.boxes) == 6 and not window.schematic.around
    # A memory is a cell, not a net.
    assert set(schematic(window, "soc_top.u_cpu.u_regfile", "mem")) == {"mem"}
    # The bits of a struct are several registers.
    assert len(schematic(window, "soc_top.u_cpu.u_decode", "uop")) == 7


@needs_yosys
def test_from_block_diagram_and_back_to_source(window):
    window.open([str(SOC)])
    window.go(window.design.find("soc_top.u_cpu"))
    net = window.diagram.nets["bus"]                    # an interface
    window.diagram.logic_wanted.emit(net)
    wait(window)
    assert "u_lsu" in {i.box.name for i in window.diagram.boxes} and not window.told
    # A signal shown in the source is found in the schematic, by any name.
    schematic(window, "soc_top.u_cpu.u_lsu")
    assert window._reveal(window.here, ["soc_top.bus.write"])
    assert lit(window) == {"bus.write"}
    assert [i.box.name for i in window.diagram.boxes if i.selected] == ["bus.write"]
    assert window.schematic


@needs_yosys
def test_reload_keeps_the_schematic(window, tmp_path):
    file = tmp_path / "t.sv"
    text = "module t(input logic a, b, output logic y); assign y = a & b; endmodule"
    file.write_text(text)
    window.open([str(tmp_path)])
    assert set(schematic(window, "t", "y")) == {"&"}
    file.write_text(text.replace("&", "|"))
    window.reload()
    wait(window)
    assert [i.box.name for i in window.diagram.boxes] == ["|"]
    assert window.schematic.around == "y"


@needs_yosys
def test_parameters_and_missing_modules(window, tmp_path):
    folder = tmp_path / "a folder"
    folder.mkdir()
    (folder / "t.sv").write_text("""interface wif #(int W = 4)(); logic [W-1:0] d;
          modport s(input d); endinterface
        module leaf #(parameter type T = logic, int K = 1)(wif.s b, output T q);
          assign q = T'(b.d) + T'(K); endmodule
        module t(input logic [7:0] a, output logic [7:0] q, output logic y);
          wif #(8) w(); assign w.d = a;
          leaf #(.T(logic [7:0]), .K(5)) u(.b(w), .q);
          ghost #(.N(2)) g(.a, .y);
        endmodule""")
    window.open([str(folder)])
    boxes = schematic(window, "t.u")
    assert not window.told
    assert "B = 8'h5" in {p.name for p in boxes["+"].pins}
    boxes = schematic(window, "t")
    assert boxes["g"].kind == "unresolved" and boxes["g"].where[1] == 8
    assert {p.name: p.dir for p in boxes["g"].pins} == {"a": "in", "y": "out"}


@needs_yosys
def test_interface_port_without_modport(window, tmp_path):
    (tmp_path / "t.sv").write_text("""interface wif; logic d; endinterface
        module leaf(wif b, output logic q); assign q = !b.d; endmodule
        module other(input logic a, output logic q); assign q = !a; endmodule
        module t(input logic a, output logic q, r); wif w(); assign w.d = a;
          leaf u(.b(w), .q); other o(.a, .q(r)); endmodule""")
    window.open([str(tmp_path)])
    assert set(schematic(window, "t.o")) == {"!"}
    assert set(schematic(window, "t")) == {"!", "o"} and not window.told
    schematic(window, "t.u")
    assert "names no modport" in window.told[0][1]


@needs_yosys
def test_other_code_does_not_compile(window, tmp_path):
    (tmp_path / "t.sv").write_text("""module bad(output logic y); logic c;
          always_ff @(posedge c or posedge c) y <= y; always @(y) wait (c) y = 1; endmodule
        module good #(int K = 1)(input logic [3:0] a, output logic [3:0] y);
          assign y = a + 4'(K); endmodule
        module t(input logic [3:0] a, output logic [3:0] y, output logic z);
          good #(.K(6)) g(.*); bad b(.y(z)); endmodule""")
    window.open([str(tmp_path)])
    boxes = schematic(window, "t.g")
    assert "B = 4'h6" in {p.name for p in boxes["+"].pins}
    assert "compiled alone" in window.info.text()
    schematic(window, "t.b")
    assert len(window.told) == 1 and "t.sv:" in window.told[0][1]
    assert str(tmp_path) not in window.told[0][1]


@needs_yosys
def test_bits_are_numbered_as_declared(window, tmp_path):
    (tmp_path / "t.sv").write_text("""
        module leaf(input logic [7:4] a, input logic [0:3] u, output logic [11:8] y);
          assign y = a ^ u; endmodule
        module t(input logic [7:4] a, input logic [0:7] u, input logic [3:0] n, output logic p, r, s,
                 output logic [11:8] y, output logic [15:12] z);
          leaf l(.a({a[5:4], 2'b01}), .u({2'b10, u[6:7]}), .y);
          assign p = a[5] & u[1];
          assign r = &u[2:5];
          assign s = |n[2:1];
          assign z = {a[7:6], 2'b10}; endmodule""")
    window.open([str(tmp_path)])
    schematic(window, "t")
    found = {p.name for i in window.diagram.boxes for p in i.box.pins if p.dir == "in"}
    assert found == {"A = a[5]", "B = u[1]", "A = u[2:5]", "A = n[2:1]",
                     "a[5:4] = 2'h1", "a[7:6] = a[5:4]", "u[0:1] = 2'h2", "u[2:3] = u[6:7]"}
    assert {"z[13:12] = 2'h2", "z[15:14] = a[7:6]"} <= {p.name for p in window.schematic.netlist.ports}


@needs_yosys
@pytest.mark.skipif(os.name == "nt", reason="needs a shell")
def test_native_yosys(native, window, tmp_path):
    (tmp_path / "t.sv").write_text("""module t(input logic c, d, output logic q);
          always_ff @(posedge c) q <= d; endmodule
        module u(output logic y); logic c;
          always_ff @(posedge c or posedge c) y <= y; always @(y) wait (c) y = 1; endmodule""")
    window.open([str(tmp_path)])
    assert schematic(window, "t")["q"].where == (window.design.files[0], 2)
    schematic(window, "u")
    assert "t.sv:4" in window.told[0][1] and str(tmp_path) not in window.told[0][1]


@needs_yosys
@pytest.mark.skipif(os.name == "nt", reason="has no /tmp")
def test_folder_that_the_python_build_hides(window, tmp_path, monkeypatch):
    """Linux: it has a /tmp of its own. The tests may run elsewhere, so another folder is /tmp here."""
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc" / "w.svh").write_text("`define W 5\n")
    (tmp_path / "t.sv").write_text("""`include "w.svh"
        module t(input logic c, input logic [`W-1:0] d, output logic [`W-1:0] q);
          ghost g(.c); always_ff @(posedge c) q <= d; endmodule""")
    monkeypatch.setattr(yosys_link, "_TMP", os.path.realpath(tmp_path))
    monkeypatch.delenv("YOWASP_MOUNT", raising=False)
    w = bajic.Window([], [str(tmp_path / "inc")])
    assert w.open([str(tmp_path / "t.sv")])
    assert schematic(w, "t")["q"].where == (w.design.files[0], 3)
    assert not window.told and "YOWASP_MOUNT" not in os.environ


@needs_yosys
def test_removed_signal(window, tmp_path):
    (tmp_path / "t.sv").write_text("module t(input logic a, output logic y); logic k;"
                                   " assign k = 1'b0; assign y = a; endmodule")
    window.open([str(tmp_path)])
    schematic(window, "t", "k")
    assert "constant" in window.told[0][1] and window.schematic is None


@needs_yosys
def test_stop(window):
    window.open([str(SOC)])
    window.show_schematic(window.design.find("soc_top.u_cpu"))
    window.stop.click()
    assert not window.compiler.running and window.stop.isHidden()
    QApplication.processEvents()
    assert window.schematic is None and not window.told

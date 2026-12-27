"""Traces through time in data/pipe.vcd, which Icarus Verilog recorded from data/pipe.sv."""
import re
from pathlib import Path

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest

import active
import model
import sv_viewer
import tracing
import waves
from flow import MAX_SELF, Flow

DATA = Path(__file__).parent / "data"
RTL = (DATA / "pipe.sv").read_text()
MARKS = {i: m[1] for i, t in enumerate(RTL.split("\n"), 1) if (m := re.search(r"// ([A-Z_0-9]+)$", t))}


@pytest.fixture(scope="module")
def finder():
    design = model.load([DATA / "pipe.sv"])
    return active.Finder(tracing.Tracer(design), waves.Link(waves.load(DATA / "pipe.vcd"), design))


def flow(finder, name, time, unknown=False):
    found = Flow(finder, finder.link.design.tops[0].symbol.body.lookupName(name), time, unknown)
    found.grow()
    return found


def table(found):
    """{name without "pipe.": (old, new, time the code ran, mark of the line)}"""
    return {s.name[5:]: (s.old, s.new, s.time, MARKS.get(s.hits[0].where[1], s.hits[0].kind))
            for s in found.steps.values()}


def test_a_value_through_the_pipeline(finder):
    # 3 + 4 goes in at 20 and comes out at 45.
    found = flow(finder, "q", 60)
    assert table(found) == {
        "q": ("0", "7", 45, "OUT"), "y[2:0]": ("0", "7", 35, "STORE"),
        "u_alu.next[2:0]": ("0", "7", 25, "ADD"),
        "u_alu.a": ("0", "3", 25, "TAKE_A"), "u_alu.b": ("0", "4", 25, "TAKE_B"),
        "a[1:0]": ("0", "3", 20, "top-level input"), "b[2]": ("0", "1", 20, "top-level input"),
        "ticks[3]": ("x", "0", 5, "always_ff"), "rst_n": ("", "0", 0, "top-level input")}
    ends = {s.name: s.end for s in found.steps.values() if s.end}
    assert set(ends) == {"pipe.a[1:0]", "pipe.b[2]", "pipe.rst_n"}
    # Conditions are listed, but only followed if there is no data.
    taken = next(s for s in found.steps.values() if s.name == "pipe.u_alu.a")
    assert [(x.name, x.control, x.step is not None) for x in taken.inputs] == [
        ("pipe.a[1:0]", False, True), ("pipe.rst_n", True, False), ("pipe.en", True, False)]
    found.follow(taken, everything=True)
    assert all(x.step for x in taken.inputs)


def test_the_branch_that_ran_and_what_it_overwrote(finder):
    found = flow(finder, "q", 100)                   # 9 - 2, through SUB; ticks[3] inverts it
    step = next(s for s in found.steps.values() if s.name.startswith("pipe.u_alu.next"))
    assert MARKS[step.hits[0].where[1]] in ("ADD", "SUB")
    assert {x.name for x in step.inputs if not x.control} <= {"pipe.u_alu.a", "pipe.u_alu.b"}


def test_conditions_that_were_not_met(tmp_path):
    (tmp_path / "t.sv").write_text("""module t(input logic [1:0] stop, input logic [1:0] m,
          output logic [1:0] go, output logic s);
        always_comb begin go = '1; for (int i = 0; i < 2; i++) if (stop[i]) go[i] = 0; end
        always_comb begin s = 0; case (m) 1: s = 1; default: ; endcase end endmodule""")
    (tmp_path / "t.vcd").write_text("""$timescale 1ns $end $scope module t $end
        $var wire 2 a stop $end $var wire 2 m m $end $var wire 2 g go $end $var wire 1 s s $end
        $upscope $end $enddefinitions $end
        #0\nb11 a\nb1 m\nb0 g\n1s\n#5\nb1 a\nb10 g\n#8\nb0 m\n0s\n""")
    design = model.load([tmp_path / "t.sv"])
    f = active.Finder(tracing.Tracer(design), waves.Link(waves.load(tmp_path / "t.vcd"), design))
    root = flow(f, "go", 9).root                     # bit 1 rose because stop[1] fell
    assert [(x.name, x.value, x.control) for x in root.inputs] == [("t.stop[1]", "0", True)]
    assert root.inputs[0].step.since == 5
    assert [(x.name, x.value) for x in flow(f, "s", 9).root.inputs] == [("t.m", "0")]


def test_bits_of_a_shift_register(finder):
    steps = list(flow(finder, "sr", 60).steps.values())
    assert [x.name for x in steps[0].inputs if not x.control] == ["pipe.en", "pipe.sr[2:1]"]
    assert [x.time for x in steps[0].inputs if not x.control] == [54, 54]     # before the edge


def test_a_counter_does_not_fill_the_view(finder):
    found = Flow(finder, finder.link.design.tops[0].symbol.body.lookupName("done"), 150)
    assert found.grow()                              # there is more
    names = [s.name for s in found.steps.values()]
    assert names == ["pipe.done"] + ["pipe.ticks"] * (MAX_SELF + 1)
    assert found.root.inputs[1].name == "pipe.ticks" and found.root.inputs[1].value == "9"
    assert not found.grow(50)
    assert list(found.steps.values())[-1].end == "comes from outside the design"


@pytest.mark.parametrize("name, origin, why", [
    ("bad", "tag", "not written since the start"),
    ("sum_x", "tag", "not written since the start"),
    ("count_x", "count", "never reset: it only depends on its own old value"),
    ("fight", "both", "drivers give different values"),
    ("float_x", "bus", "no driver is on, so it floats"),
    ("given_x", "given_x", "the code itself gives X"),
    ("from_ext", "ext", "comes from outside the design"),
    ("late", "nothing", "nothing drives it")])
def test_where_an_x_comes_from(finder, name, origin, why):
    found = flow(finder, name, 120, unknown=True)
    assert [(s.name, s.end) for s in found.origins()] == [("pipe." + origin, why)]


def test_never_unknown(finder):
    assert flow(finder, "clk", 50).root is not None
    symbol = finder.link.design.tops[0].symbol.body.lookupName("clk")
    assert Flow(finder, symbol, 50, unknown=True).root is None


def test_nearest_unknown():
    w = waves.Wave(1)
    w.times, w.values = [0, 5, 10, 20], [b"0", b"x", b"1", b"z"]
    assert [w.unknown_near(t) for t in (0, 5, 7, 12, 25)] == [5, 5, 7, 9, 25]


def test_names_of_bits(tmp_path):
    (tmp_path / "t.sv").write_text("""module t; logic [7:4] v; logic [0:3] u; logic [3:0][7:0] p;
        logic [7:0] mem [0:15]; struct packed {logic [3:0] a; logic [7:0] b;} s; endmodule""")
    body = model.load([tmp_path]).tops[0].symbol.body
    assert [tracing._select_name(body.lookupName(n), b)[2:] for n, b in (
        ("v", (0, 0)), ("v", (0, 3)), ("u", (0, 1)), ("p", (8, 15)), ("p", (9, 10)), ("p", (8, 23)),
        ("p", (9, 17)), ("mem", (0, 7)), ("s", (0, 7)))] == [
        "v[4]", "v", "u[2:3]", "p[1]", "p[1][2:1]", "p[2:1]", "p[…]", "mem[15]", "s[7:0]"]


def test_other_parameters_than_recorded(tmp_path):
    (tmp_path / "t.sv").write_text(RTL.replace("logic [3:0] ticks", "logic [4:0] ticks"))
    design = model.load([tmp_path])
    f = active.Finder(tracing.Tracer(design), waves.Link(waves.load(DATA / "pipe.vcd"), design))
    ticks = next(x for x in flow(f, "done", 150).root.inputs if x.name == "pipe.ticks")
    assert ticks.value == "" and ticks.step is None
    assert "recorded with another width" in f.why_missing("pipe.ticks")
    assert "not recorded" in f.why_missing("pipe.other")


def test_an_expression_in_a_port_connection(tmp_path):
    (tmp_path / "t.sv").write_text("""module leaf(input logic i, output logic o); assign o = i; endmodule
        module t(input logic a, b, output logic y); leaf u(.i(a ^ b), .o(y)); endmodule""")
    (tmp_path / "t.vcd").write_text("""$timescale 1ns $end $scope module t $end
        $var wire 1 a a $end $var wire 1 b b $end $var wire 1 y y $end $scope module u $end
        $var wire 1 y i $end $var wire 1 y o $end $upscope $end $upscope $end $enddefinitions $end
        #0\n0a\n0b\n0y\n#5\n1b\n1y\n#9\n0a\n""")
    design = model.load([tmp_path / "t.sv"])
    f = active.Finder(tracing.Tracer(design), waves.Link(waves.load(tmp_path / "t.vcd"), design))
    found = flow(f, "y", 9)
    assert [(s.name, s.end) for s in found.steps.values()] == [
        ("t.y", ""), ("t.u.i", ""), ("t.a", "comes from outside the design"),
        ("t.b", "comes from outside the design")]


# ------------------------------------------------------------------ in the window

@pytest.fixture
def window(app):
    w = sv_viewer.Window()
    w.resize(1400, 900)
    w.show()
    assert w.open([str(DATA / "pipe.sv")]) and w.open_waves(str(DATA / "pipe.vcd"))
    app.processEvents()
    yield w
    w.close()


def row(window, name):
    window._add_waves([window.design.tops[0].symbol.body.lookupName(name)])
    c = window.waves.canvas
    c.current = next(r for r in c.rows if r.path == f"pipe.{name}")
    return c


def line(window):
    return MARKS.get(window.source.editor.textCursor().blockNumber() + 1)


def test_flow_from_the_waves(window, app):
    c = row(window, "q")
    c.set_cursor(60)
    QTest.keyClick(c, Qt.Key.Key_T)
    view = window.flow_view
    assert view.isVisible() and "<b>pipe.q</b> = 0→7 at 45 ns, in 9 steps" in view.title.text()
    boxes = {i.box.name: i for i in view.diagram.boxes}
    assert boxes["q"].box.kind == "reg" and boxes["u_alu.next[2:0]"].box.kind == "gate"
    assert boxes["a[1:0]"].box.kind == "end"
    assert boxes["a[1:0]"].node.x < boxes["u_alu.a"].node.x < boxes["q"].node.x   # time runs right
    window.grab()
    # A click goes to the code and the time.
    pos = view.diagram.mapFromScene(boxes["u_alu.next[2:0]"].sceneBoundingRect().center())
    QTest.mouseClick(view.diagram.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert line(window) == "ADD" and window.waves.cursor == 25
    # The menu goes on through the conditions.
    pos = view.diagram.mapFromScene(boxes["u_alu.a"].sceneBoundingRect().center())
    actions = {a.text(): a for a in view.diagram.menu_at(pos).actions()}
    actions["Add to the waves"].trigger()
    assert "pipe.a1" in [r.path for r in c.rows] or "pipe.u_alu.a" in [r.path for r in c.rows]
    actions["Follow all its inputs"].trigger()
    assert "en" in {i.box.name for i in view.diagram.boxes}
    assert view.diagram.menu_at(QPoint(1, 1)) is None
    top = window.traces.topLevelItem(0)
    assert top.text(0) == "Flow of pipe.q (9)" and top.child(0).text(3) == "45 ns"
    assert "35 ns  0→7  pipe.sv:16" in window.messages.console.toPlainText().replace("\xa0", " ")


def test_origin_of_x_from_the_waves(window):
    c = row(window, "bad")
    c.set_cursor(50)
    QTest.keyClick(c, Qt.Key.Key_X)
    view = window.flow_view
    assert "comes from <b>pipe.tag</b> (not written since the start)" in view.title.text()
    origin = next(i for i in view.diagram.boxes if i.box.kind == "origin")
    assert origin.box.name == "tag" and origin.selected
    assert line(window) == "NEVER"
    assert "pipe.tag not written since the start" in window.traces.topLevelItem(0).text(0)
    c = row(window, "clk")
    QTest.keyClick(c, Qt.Key.Key_X)
    assert "never X" in window.info.text()
    window.reload()                                  # the steps belong to the old design
    assert view.flow is None and not view.diagram.boxes


def test_further_back(window):
    c = row(window, "done")
    c.set_cursor(150)
    QTest.keyClick(c, Qt.Key.Key_T)
    view = window.flow_view
    assert not view.more.isHidden() and len(view.boxes) == MAX_SELF + 2
    view.more.click()
    assert view.more.isHidden() and len(view.boxes) == 12


def test_menu_entries(window):
    from PyQt6.QtWidgets import QMenu

    def entries(name):
        menu = QMenu(window)
        window._waves_menu(menu, name, [window.design.tops[0].symbol.body.lookupName(name)])
        return [a.text() for a in menu.actions()]
    assert "Trace the origin of X in bad" in entries("bad")
    assert entries("clk") == ["Trace active driver of clk", "Trace clk back through time",
                              "Add clk to the waves"]

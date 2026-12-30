"""Clocks and crossings in data/cdc.sv, and in small designs written here."""
import re
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

import bajic
import model
import theme
from clocks import BAD, CHECK, OK, RELATED, Clocks
from clock_view import split

DATA = Path(__file__).parent / "data"
MARKS = {i: m[1] for i, t in enumerate((DATA / "cdc.sv").read_text().split("\n"), 1)
         if (m := re.search(r"// ([A-Z_]+)$", t))}
SYNC = "module sync(input clk, d, output logic q); logic m; always_ff @(posedge clk) {q, m} <= {m, d}; endmodule\n"


@pytest.fixture(scope="module")
def cdc():
    return Clocks(model.load([DATA / "cdc.sv"]))


@pytest.fixture
def read(tmp_path):
    def read(text):
        (tmp_path / "t.sv").write_text(text)
        return Clocks(model.load([tmp_path / "t.sv"]))
    return read


def crossings(clocks):
    return {(c.source.partition(".")[2], c.target.partition(".")[2]): (c.status, c.what)
            for c in clocks.crossings}


def two(read, body, ports=""):
    """Crossings of a design with clocks a and b, and registers x (1 bit) and w (4 bits) on a."""
    clocks = read(SYNC + f"""module t(input a, b, d, input [3:0] dd, output logic q, output logic [3:0] o {ports});
        logic x; logic [3:0] w; always_ff @(posedge a) begin x <= d; w <= dd; end
        {body} endmodule""")
    return {k: v for k, v in crossings(clocks).items() if k[0] != "d"}


def test_clocks_are_followed_to_where_they_start(cdc):
    found = {d.name: (d.how, sorted(p.name for p in d.parents), d.gated, sorted(d.edges)) for d in cdc.domains}
    assert found == {
        "cdc.b": ("input", [], False, ["rising"]),
        "cdc.a": ("input", [], True, ["falling", "rising"]),
        "cdc.half": ("register", ["cdc.a"], False, ["rising"]),
        "cdc.chosen": ("logic", ["cdc.b", "cdc.scan_clk"], False, ["rising"]),
        "cdc.fast": ("no source", ["cdc.a"], False, ["rising"])}
    assert [d.number for d in cdc.domains] == list(range(5))
    assert [d.name for d in cdc.domains[:2]] == ["cdc.b", "cdc.a"]           # most registers first
    assert cdc.domains[1].memory == 16


def test_every_crossing_and_nothing_else(cdc):
    found = {}
    for c in cdc.crossings:
        found.setdefault(MARKS[c.hit.where[1]], set()).add((c.status, c.what))
    assert found == {
        "TWO": {(OK, "2-stage synchronizer")}, "THREE": {(OK, "2-stage synchronizer")},
        "LOOP": {(OK, "4-stage synchronizer")}, "INPUT": {(OK, "2-stage synchronizer")},
        "INTERFACE": {(OK, "2-stage synchronizer")}, "GRAY": {(OK, "2-stage synchronizer, Gray code")},
        "LOGIC": {(CHECK, "logic before a 2-stage synchronizer")}, "NOT_GRAY": {(CHECK, "2-stage synchronizer")},
        "ONE": {(BAD, "one register only")}, "TEMP": {(BAD, "one register only")},
        "EARLY": {(BAD, "first stage used early")}, "CONDITION": {(BAD, "no synchronizer")},
        "BARE": {(BAD, "no synchronizer")}, "HELD": {(OK, "held data, taken with a synchronized signal")},
        "RELEASE": {(OK, "reset synchronizer")}, "RESET": {(CHECK, "asynchronous reset")},
        "MEMORY": {(OK, "memory, read with synchronized pointers")}, "MEMORY_BARE": {(BAD, "no synchronizer")},
        "TO_DIVIDED": {(RELATED, "one register only")}}
    order = [c.status for c in cdc.crossings]
    assert order == sorted(order, key=[BAD, CHECK, RELATED, OK].index)
    assert all(c.why for c in cdc.crossings if c.status != OK)


def test_a_variable_inside_a_clocked_block_is_not_a_register(cdc, read):
    assert not cdc.of_signals(["cdc.temp"]) and cdc.of_signals(["cdc.after"])
    # Read before it is written, or somewhere else, it is one.
    assert two(read, "logic m; always_ff @(posedge b) begin q <= m; m = x; end") == {
        ("x", "m"): (OK, "2-stage synchronizer")}


def test_synchronizer_in_another_module_and_through_an_inverter(read):
    assert two(read, "logic y; sync s (.clk(b), .d(~x), .q(y)); assign q = y;") == {
        ("x", "s.m"): (OK, "2-stage synchronizer")}


def test_an_enable_must_come_from_the_other_clock(read):
    held = "always_ff @(posedge b) if (e) o <= w;"
    assert two(read, "logic e; sync s (.clk(b), .d(x), .q(e));" + held)["w", "o"][0] == OK
    assert two(read, "logic e; always_ff @(posedge b) e <= d;" + held)["w", "o"][0] == BAD
    assert two(read, "wire e = x;" + held)["w", "o"][0] == BAD
    # From a third clock it says nothing about this data.
    third = "logic e, z; always_ff @(posedge c) z <= d; sync s (.clk(b), .d(z), .q(e));" + held
    assert two(read, third, ", input c")["w", "o"][0] == BAD
    # A gate in the data works like an enable; an exclusive or does not.
    gate = "logic e; sync s (.clk(b), .d(x), .q(e)); always_ff @(posedge b) o <= w {} {{4{{e}}}};"
    assert two(read, gate.format("&"))["w", "o"][0] == OK
    assert two(read, gate.format("^"))["w", "o"][0] == BAD


def test_the_same_bit_synchronized_twice(read):
    found = read(SYNC + """module t(input a, b, d, output p, q); logic x; always_ff @(posedge a) x <= d;
        sync s1 (.clk(b), .d(x), .q(p)); sync s2 (.clk(b), .d(x), .q(q)); endmodule""").crossings
    assert [c.status for c in found] == [CHECK, CHECK]
    assert "t.s2.m" in found[0].why


def test_bits_are_kept_apart(read):
    found = two(read, """logic [1:0] mixed; always_ff @(posedge a) mixed[0] <= d;
        always_ff @(posedge b) mixed[1] <= d; always_ff @(posedge b) q <= mixed[1];""")
    assert found == {}
    assert two(read, """wire [1:0] both = {d, x}; logic m;
        always_ff @(posedge b) begin m <= both[0]; q <= m; end""") == {("x", "m"): (OK, "2-stage synchronizer")}


def test_gray_code_from_a_function(read):
    text = """function automatic [3:0] g(input [3:0] v); return {}; endfunction
        logic [3:0] c, y, m; always_ff @(posedge a) begin c <= c + 1; y <= g(c); end
        always_ff @(posedge b) begin m <= y; o <= m; end"""
    for code, status in (("v ^ (v >> 1)", OK), ("{v[3], v[3:1] ^ v[2:0]}", OK), ("v ^ (v >> 2)", CHECK),
                         ("{v[3:2], v[3:2] ^ v[1:0]}", CHECK),
                         ("v + 1", CHECK)):
        assert two(read, text.replace("{}", code))["y", "m"][0] == status, code


def test_tasks_and_gates(read):
    assert two(read, "task put(input v); q <= v; endtask always_ff @(posedge b) put(x);")["x", "q"][0] == BAD
    assert two(read, "wire y; and g (y, x, d); always_ff @(posedge b) q <= y;")["x", "q"][0] == BAD


def test_a_design_with_one_clock(read):
    clocks = read("module t(input clk, d, output logic q); always_ff @(posedge clk) q <= d; endmodule")
    assert len(clocks.domains) == 1 and clocks.crossings == []
    assert read("module t(input d, output q); assign q = d; endmodule").domains == []


def test_a_loop_of_clocks_ends(read):
    clocks = read("""module t(output logic a, b); wire c = b ^ a, d = c & e, e = d | a;
        always_ff @(posedge b) a <= ~a; always_ff @(posedge a) b <= ~b; always_ff @(posedge d) ; endmodule""")
    assert {d.name for d in clocks.domains} == {"t.a", "t.b"}


def test_a_testbench_may_look_at_everything(read):
    dut = """module dut(input a, b, d, output logic x); logic r; always_ff @(posedge a) r <= d;
        always_ff @(posedge b) x <= r; endmodule
        module tb; logic a = 0, b = 0, d, x; always #5 a = ~a; always #7 b = ~b; dut u(.*);
        logic seen; always @(posedge b) seen <= u.r; endmodule"""
    clocks = read(dut)
    assert {d.name: d.how for d in clocks.domains} == {"tb.a": "simulation", "tb.b": "simulation"}
    assert [c.target for c in clocks.crossings] == ["tb.u.x"] and clocks.skipped == 1


def test_long_loops_are_not_run_forever(read):
    found = two(read, """logic [7:0] mem [100000]; always_ff @(posedge b)
        for (int i = 0; i < 100000; i++) mem[i] <= {8{x}};""")
    assert found["x", "mem"][0] == BAD


def test_an_error_in_the_source(read):
    clocks = read("module t(input a, d, output logic q); logic n; assign n = wrong[3]; "
                  "always_ff @(posedge a) q <= d; endmodule")
    assert [d.name for d in clocks.domains] == ["t.a"]


def test_split():
    assert split("t.u.a", "t.u.v.b") == ("t.u", "a", "v.b")
    assert split("t.a", "t.a") == ("t", "a", "a")


# ------------------------------------------------------------------ the window

@pytest.fixture
def window(app):
    w = bajic.Window()
    w.resize(1500, 900)
    w.show()
    assert w.open([str(DATA / "cdc.sv")])
    return w


def rows(view):
    return [view.list.topLevelItem(i).child(j) for i in range(view.list.topLevelItemCount())
            for j in range(view.list.topLevelItem(i).childCount())]


def test_colours_and_legend(window):
    diagram = window.diagram
    assert all(i.domains is None for i in diagram.boxes) and diagram.legend.isHidden()
    window.domains_action.trigger()
    assert window.messages.currentWidget() is window.clock_view
    shown = {i.box.name: [d.name for d in i.domains] for i in diagram.boxes}
    assert shown == {"u_pll": [], "u_send": ["cdc.a"], "u_take": ["cdc.b"],
                     "RTL in this module": ["cdc.b", "cdc.a", "cdc.chosen", "cdc.fast", "cdc.half"]}
    assert {w.net.name: w.domain.name for w in diagram.wires if w.domain} == {
        "a": "cdc.a", "b": "cdc.b", "fast": "cdc.fast"}
    assert not diagram.legend.isHidden() and "cdc.half" in diagram.legend.text()
    box = next(i for i in diagram.boxes if i.box.name == "u_take")
    assert "Clock: cdc.b" in box.toolTip()
    pixel = diagram.grab().toImage().pixelColor(diagram.mapFromScene(
        box.mapToScene(box.node.width * 0.7, box.node.height - 5)))
    want = theme.tint(window.colors, theme.domain(window.colors, 0))
    assert all(abs(a - b) < 6 for a, b in zip(pixel.getRgb(), want.getRgb()))
    window.go(None)                                  # stays on for other diagrams
    assert [len(i.domains) for i in window.diagram.boxes] == [5]
    window.domains_action.trigger()
    assert all(i.domains is None for i in window.diagram.boxes) and window.diagram.legend.isHidden()


def test_list_of_crossings(window):
    window.domains_action.setChecked(True)
    view = window.clock_view
    assert "19 crossings between them, 10 to look at" in view.title.text()
    assert len(rows(view)) == 20
    view.only.setChecked(True)
    assert len(rows(view)) == 10
    view.only.setChecked(False)
    row = next(r for r in rows(view) if r.text(1) == "bare")
    view.list.setCurrentItem(row)
    assert "4 bits are taken together" in view.about.text()
    view.list.itemClicked.emit(row, 1)
    def line():
        return window.source.editor.textCursor().block().text()
    assert "bare <= word" in line()
    view.list.itemClicked.emit(row, 0)
    assert "word <= d" in line()
    inside = next(r for r in rows(view) if r.text(1) == "u_take.m")
    view.list.itemClicked.emit(inside, 1)
    assert next(i for i in window.diagram.boxes if i.box.name == "u_take").selected
    pin = next(r for r in rows(view) if r.text(0) == "pin")
    view.list.itemClicked.emit(pin, 0)               # an input: where it is declared
    assert "pin" in line()
    view.domains.itemClicked.emit(view.domains.topLevelItem(4), 0)
    assert "half" in line()


def test_reload_and_clear(window):
    window.domains_action.setChecked(True)
    before = window.found_clocks
    window.reload()
    assert window.found_clocks is not before and window.clock_view.clocks is window.found_clocks
    assert any(i.domains for i in window.diagram.boxes)
    window.domains_action.setChecked(False)
    window.reload()
    assert window.found_clocks is None and window.clock_view.pages.currentIndex() == 0
    window.clock_view.wanted.emit()                  # the button in the tab
    assert window.domains_action.isChecked() and window.clock_view.pages.currentIndex() == 1
    window.messages._clear()
    window.clock_view.wanted.emit()
    assert window.clock_view.pages.currentIndex() == 1

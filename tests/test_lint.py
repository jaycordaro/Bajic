"""Mistakes in data/lint.sv, and in small designs written here."""
import re
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

import bajic
import model
import verilator_link
from lint import BAD, CHECK, NOTE, OTHERS, STYLE, UNDRIVEN, UNUSED, WIDTH, Lint, _runs
from tracing import Tracer

DATA = Path(__file__).parent / "data"
MARKS = {i: m[1] for i, t in enumerate((DATA / "lint.sv").read_text().split("\n"), 1)
         if (m := re.search(r"// ([A-Z_]+)$", t))}


needs_verilator = pytest.mark.skipif(not verilator_link.program(), reason="Verilator is not installed")


def check(paths):
    design = model.load(paths)
    return Lint(design, Tracer(design))


@pytest.fixture(scope="module")
def found():
    return check([DATA / "lint.sv"])


@pytest.fixture
def read(tmp_path):
    def read(text):
        (tmp_path / "t.sv").write_text(text)
        return check([tmp_path / "t.sv"])
    return read


def listed(lint):
    return {(f.name, f.what) for f in lint.findings}


def test_every_mistake_and_nothing_else(found):
    shown = {}
    for f in found.findings:
        shown.setdefault(MARKS.get(f.hit.where[1], f.hit.text), []).append((f.status, f.name, f.what))
    assert shown == {
        "NO_READ": [(NOTE, "spare", "input never read")],
        "NO_DRIVER": [(BAD, "y7", "output never driven")],
        "NOTHING": [(BAD, "nothing", "signal never driven")],
        "HALF": [(BAD, "half", "bits 7:4 never driven")],
        "UPPER": [(NOTE, "upper", "bits 7:4 never read")],
        "FORGOTTEN": [(NOTE, "forgotten", "never used")],
        "TWICE": [(BAD, "both", "bits 1:0 driven twice")],
        "LATCH": [(BAD, "y2", "becomes a latch")],
        "OLD_LATCH": [(CHECK, "old", "bits 7:4 become latches")],
        "LOOP": [(BAD, "l1", "loop through 4 signals")],
        "BLOCKING": [(CHECK, "early", "= for a register")],
        "NONBLOCKING": [(CHECK, "y5", "<= for logic")],
        "PORTS": [(CHECK, "mem", "two write ports")],
        "LOSES": [(CHECK, "", "8 bits into 4")],
        "OPEN": [(CHECK, "", "input rst_n left open")],
        "WIDE": [(CHECK, "", "8 bits connected to 4")],
        "NAME": [(CHECK, "rst", "not declared")],
        "STALE": [(BAD, "stale", "signal never driven")]}
    order = [f.status for f in found.findings]
    assert order == sorted(order, key=[BAD, CHECK, NOTE].index)


def test_identical_instances_are_one_finding(found):
    stale = next(f for f in found.findings if f.name == "stale")
    assert stale.paths == ["lint.u_open", "lint.u_wide", "lint.u_name"]
    assert stale.signals[2] == "lint.u_name.stale"
    open_ = next(f for f in found.findings if "left open" in f.what)
    assert (open_.paths, open_.boxes) == (["lint"], ["lint.u_open"])


def test_loop_names_the_way_round(found):
    loop = next(f for f in found.findings if f.name == "l1")
    assert set(loop.signals) == {"lint.l1", "lint.l2", "lint.u_through.i", "lint.u_through.o"}
    assert loop.paths == ["lint", "lint.u_through"]
    assert "lint.l1 ← lint.l2 ← lint.u_through.o ← lint.u_through.i ← lint.l1" in loop.why


def test_copies_below_copies(read):
    """slang does not look at the instances inside a second instance of the same module."""
    lint = read("""module cell_(input c, d, output logic q); always_ff @(posedge c) q <= d; endmodule
        module mid(input c, d, output q); cell_ u(.c, .d, .q); endmodule
        module top(input c, d, output [2:0] q); wire w;
        mid a(.c, .d, .q(q[0])); mid b(.c, .d, .q(q[1])); cell_ e(.c, .d(w), .q(q[2])); endmodule""")
    assert listed(lint) == {("w", "signal never driven")}
    assert len(lint.same["top.b.u"]) == 3


@pytest.mark.parametrize("body, wanted", [
    ("always_comb y = y + 1;", {("y", "depends on itself")}),
    ("logic [3:0] v; always_comb begin v = a; if (c) v = y; y = v; end", {("y", "depends on itself")}),
    ("assign y = {y[2:0], c};", set()),                         # each bit from the one below
    ("assign y = {y[2:0], y[3]};", {("y", "depends on itself")}),
    ("function automatic logic [3:0] f(logic [3:0] x); f = x; for (int i = 1; i < 4; i++) f[i] ^= f[i-1]; "
     "endfunction assign y = f(a);", set()),
    ("always_comb begin y = 0; for (int i = 0; i < 4; i++) if (a[i]) y = i[3:0]; end", set()),
    ("logic [3:0] v; always_comb v = y; always_ff @(posedge c) y <= v + 1;", set()),
    ("always_latch if (c) y = a;", set()),
    ("always @(a or c) if (c) y = a;", {("y", "becomes a latch")}),
    ("integer i; always @* begin y = 0; for (i = 0; i < 4; i = i + 1) y[i] = a[i]; end", set()),
    ("always_ff @(posedge c) for (int i = 0; i < 2; i++) y[i] <= a[i]; "
     "always_ff @(posedge c) for (int i = 2; i < 4; i++) y[i] <= a[i];", set()),
    ("always @(posedge c) y <= a; always @(negedge c) y <= 0;", {("y", "driven twice")}),
    ("initial y = 0; always @(posedge c) y <= a;", set()),
    ("logic [3:0] m [4]; initial $readmemh(\"m.hex\", m); assign y = m[a[1:0]];", set()),
    ("logic u; assign y = a; assert property (@(posedge c) u);", {("u", "signal never driven")}),
    ("supply0 g; assign y = {4{g}};", set()),
    ("box u(.i(a), .o(y));", set()),                            # no source: it may drive y
    ("typedef struct packed {logic v; logic [2:0] d;} s; s p; assign p.v = c, y = p;",
     {("p", "bits 2:0 never driven")}),
    ("logic [3:0] v; always_comb begin v = a; end always_comb y = v;", set()),
])
def test_constructs(read, body, wanted):
    lint = read(f"module t(input c, input [3:0] a, output logic [3:0] y); {body} endmodule")
    assert {f for f in listed(lint) if "read" not in f[1] or "driven" in f[1]} == wanted


def test_whole_words_only_perhaps(read):
    lint = read("""module t(input c, output logic [3:0] y); logic [3:0] v;
        assign v = y + 1; assign y = {v[2:0], c}; endmodule""")
    f, = [f for f in lint.findings if f.status != NOTE]
    assert f.status == CHECK and f.what.endswith("perhaps")


def test_interfaces(read):
    lint = read("""interface bus; logic v, r, x, z; modport m(output v, input r, z); modport s(input v, output r);
        endinterface
        module snd(input c, bus.m b, output q, w); assign b.v = c, q = b.r, w = b.z; endmodule
        module rcv(bus.s b); assign b.r = ~b.v; endmodule
        module t(input c, output q, w); bus i(); snd s(.c, .b(i), .q, .w); rcv r(.b(i)); endmodule""")
    assert listed(lint) == {("x", "never used"), ("z", "signal never driven")}
    assert {f.paths[0] for f in lint.findings} == {"t.i"}


def test_ports_that_get_too_little(read):
    lint = read("""module p(input [7:0] d, output [1:0] q); assign q = d[1:0] ^ d[7:6] ^ d[5:4] ^ d[3:2]; endmodule
        module t(input [3:0] a, output [3:0] y); p u(.d(a), .q(y)); endmodule""")
    widths = {(f.what, f.boxes[0]) for f in lint.findings if f.rule == WIDTH}
    assert ("4 bits connected to 8", "t.u") in widths
    assert "zeros" in next(f.why for f in lint.findings if f.what.startswith("4 bits"))


def test_a_testbench_is_left_out(read):
    lint = read("""module dut(input a, output y); logic n; assign y = a ^ n; endmodule
        module tb; logic a, never; wire y; dut u(.a, .y); initial begin a <= 0; #1 a = 1; end endmodule""")
    assert listed(lint) == {("n", "signal never driven")} and lint.skipped == ["tb"]


def test_code_with_errors_says_nothing_about_drivers(read):
    lint = read("""module t(input a, output y, z); logic n; assign y = a & n;
        assign n = wrong[3]; assign z = 1; endmodule""")
    assert lint.broken == {"t"} and not [f for f in lint.findings if f.rule in (UNDRIVEN, UNUSED)]


def test_styles_inside_a_block_are_fine(read):
    lint = read("""module t(input c, input [3:0] a, output logic [3:0] y); logic [3:0] n;
        always_ff @(posedge c) begin n = a + 1; y <= n; end endmodule""")
    assert not [f for f in lint.findings if f.rule == STYLE]


def test_runs():
    assert list(_runs(0b1101100)) == [(2, 3), (5, 6)] and list(_runs(0)) == []


# ------------------------------------------------------------------ Verilator

PRINTED = """%Warning-WIDTHTRUNC: {0}:63:15: Operator ASSIGNW expects 4 bits on the Assign RHS
                              : ... note: In instance 'lint'
   63 |     assign y6 = mem[sel];
      |               ^
                     ... For warning description see https://verilator.org/warn/WIDTHTRUNC?v=5.054
%Warning-UNDRIVEN: {0}:76:17: Signal is not driven: 'stale'
                              : ... note: In instance 'lint.u_name'
%Warning-LATCH: {0}:31:5: Latch inferred for signal 'y2' (not all control paths assign a value)
                              : ... Suggest use of always_latch for intentional latches
%Warning-UNOPTFLAT: {0}:71:45: Signal unoptimizable: Circular combinational logic: 'lint.u_through.o'
                    {0}:71:45:      Example path: lint.u_through.o
%Warning-CASEINCOMPLETE: {0}:75:3: Case values incompletely covered
%Error-UNSUPPORTED: {0}:75:9: Unsupported: something
%Error: {0}:3:9: syntax error
%Warning-UNDRIVEN: {0}:18:17: Signal is not driven: 'both'
                              : ... note: In instance 'lint'
%Error: Exiting due to 2 error(s)
"""


def test_reading_and_merging_warnings():
    lint = check([DATA / "lint.sv"])
    before = len(lint.findings)
    reports = verilator_link.read(PRINTED.format((DATA / "lint.sv").resolve()))
    assert [(r.code, r.error, r.where[1], r.instance) for r in reports[:2]] == [
        ("WIDTHTRUNC", False, 63, "lint"), ("UNDRIVEN", False, 76, "lint.u_name")]
    assert reports[2].text.endswith("Suggest use of always_latch for intentional latches") and len(reports) == 8
    lint.add_reports(reports)
    both = {f.name or f.what: f.verilator for f in lint.findings if f.by_us and f.verilator}
    assert both == {"8 bits into 4": ["WIDTHTRUNC"], "stale": ["UNDRIVEN"], "y2": ["LATCH"], "l1": ["UNOPTFLAT"]}
    new = {f.verilator[0]: (f.rule, f.status, f.name, f.paths) for f in lint.findings if not f.by_us}
    parts = ["lint.u_open", "lint.u_wide", "lint.u_name"]
    assert new == {"CASEINCOMPLETE": (OTHERS, CHECK, "", parts), "UNSUPPORTED": (OTHERS, CHECK, "", parts),
                   "error": (OTHERS, BAD, "", ["lint"]), "UNDRIVEN": (UNDRIVEN, BAD, "both", ["lint"])}
    assert len(lint.findings) == before + 4 and lint.verilator == 8
    assert lint.of_signals(["lint.both"]) == BAD and len(lint.of_boxes(["lint.u_open"])) == 4


def test_packages_come_first(tmp_path):
    (tmp_path / "a.sv").write_text("module a(output [1:0] y); assign y = b_pkg::W; endmodule")
    (tmp_path / "b.sv").write_text("package b_pkg; localparam W = c_pkg::V; endpackage")
    (tmp_path / "c.sv").write_text("package c_pkg; localparam V = 2'd2; endpackage")
    found = verilator_link.arguments(model.load([tmp_path], ["X=1"], [str(tmp_path)]))
    assert [Path(f).name for f in found[-3:]] == ["c.sv", "b.sv", "a.sv"]
    assert "-DX=1" in found and "--top-module" in found


def wait(window):
    for _ in range(1500):
        QApplication.processEvents()
        if not window.checker.running:
            return
        time.sleep(0.02)
    raise AssertionError("Verilator does not end")


@needs_verilator
def test_verilator_in_the_window(app, tmp_path):
    (tmp_path / "t.sv").write_text("""module t(input [3:0] a, input c, output logic [3:0] y, z); logic [3:0] n;
        always_comb if (c) y = a; box u(.i(a), .o(n)); assign z = n + 1; endmodule""")
    w = bajic.Window()
    assert w.open([str(tmp_path / "t.sv")])
    w.lint_action.setChecked(True)
    assert "Verilator is running" in w.lint_view.title.text() and w.lint.verilator is None
    wait(w)
    title = w.lint_view.title.text()                 # the instance without source does not stop it
    assert "of Verilator" in title and "error" not in title and "not finish" not in title
    latch = next(r for r in rows(w.lint_view) if r.text(1) == "y")
    assert latch.text(4) == "Bajic + Verilator LATCH"
    w.lint_view.list.setCurrentItem(latch)
    assert "https://verilator.org/warn/LATCH" in w.lint_view.about.text()
    w.reload()                                       # runs it again, and forgets the first run
    wait(w)
    assert w.lint.verilator


def test_verilator_that_does_not_work(app, monkeypatch):
    w = bajic.Window()
    assert w.open([str(DATA / "lint.sv")])
    for program, why in (("/no/such/program", "Verilator did not finish"), ("false", "ended with code 1")):
        monkeypatch.setattr(verilator_link, "program", lambda p=program: p)
        w.lint = None
        w.lint_action.setChecked(False)
        w.lint_action.setChecked(True)
        wait(w)
        assert why in w.lint_view.title.text() and len(rows(w.lint_view)) == 18


# ------------------------------------------------------------------ the window

@pytest.fixture
def window(app, monkeypatch):
    monkeypatch.setattr(verilator_link, "program", lambda: None)
    w = bajic.Window()
    w.resize(1500, 900)
    w.show()
    assert w.open([str(DATA / "lint.sv")])
    return w


def rows(view):
    return [view.list.topLevelItem(i).child(j) for i in range(view.list.topLevelItemCount())
            for j in range(view.list.topLevelItem(i).childCount())]


def item(window, name):
    return next(i for i in window.diagram.boxes if i.box.name == name)


def test_marks_in_the_diagram(window):
    window.lint_action.trigger()
    assert window.messages.currentWidget() is window.lint_view
    assert {i.box.name: ([d.name for d in i.domains], i.badge[0]) for i in window.diagram.boxes} == {
        "u_through": (["wrong"], "1"), "u_open": (["wrong"], "1"), "u_wide": (["wrong"], "1"),
        "u_name": (["wrong"], "1"), "RTL in this module": (["wrong"], "6")}
    wires = {w.net.name: w.domain.name for w in window.diagram.wires if w.domain}
    assert wires["l1"] == wires["l2"] == "wrong" and wires["y5"] == "to look at" and "clk" not in wires
    assert "to look at" in window.diagram.legend.text()
    tip = item(window, "u_open").toolTip()
    assert "Lint: wrong" in tip and "stale: signal never driven" in tip and "rst_n left open" in tip
    window.go(None)                                  # stays on for other diagrams
    assert [i.badge[0] for i in window.diagram.boxes] == ["7"]
    window.diagram.plain_wanted.emit()
    assert not window.lint_action.isChecked() and window.diagram.legend.isHidden()
    assert all(i.domains is None and not i.badge[0] for i in window.diagram.boxes)


def test_list_and_clicks(window):
    window.lint_action.setChecked(True)
    view = window.lint_view
    assert "7 wrong, 8 to look at, 3 notes" in view.title.text() and len(rows(view)) == 18
    assert "Verilator is not installed" in view.title.text()
    view.only.setChecked(True)
    assert len(rows(view)) == 15
    view.only.setChecked(False)

    def click(what):
        row = next(r for r in rows(view) if what in r.text(0))
        view.list.setCurrentItem(row)
        view.list.itemClicked.emit(row, 0)
        return window.source.editor.textCursor().block().text()
    assert "assign l1 = l2 & en" in click("loop through")
    assert "l1" in {w.net.name for w in window.diagram.wires if w.lit}
    assert "No register breaks this loop" in view.about.text()
    assert "u_open" in click("left open") and item(window, "u_open").selected
    window.click(item(window, "u_open").box)
    row = next(r for r in rows(view) if r.text(1) == "stale")
    assert "and 2 more" in row.text(3)
    view.list.itemClicked.emit(row, 0)
    assert "stale;" in window.source.editor.textCursor().block().text() and item(window, "u_open").selected


def test_one_colouring_at_a_time(window):
    window.domains_action.setChecked(True)
    window.lint_action.setChecked(True)
    assert not window.domains_action.isChecked() and "Clock" not in item(window, "u_open").toolTip()
    window.domains_action.setChecked(True)
    assert not window.lint_action.isChecked() and not item(window, "u_open").badge[0]
    assert "Clock: lint.clk" in item(window, "u_open").toolTip()


def test_reload_and_clear(window):
    window.lint_action.setChecked(True)
    before = window.lint
    window.reload()
    assert window.lint is not before and window.lint_view.lint is window.lint
    assert item(window, "u_open").badge[0]
    window.messages._clear()
    assert not window.lint_action.isChecked() and window.lint_view.pages.currentIndex() == 0
    window.lint_view.wanted.emit()                   # the button in the tab
    assert window.lint_action.isChecked() and window.lint_view.pages.currentIndex() == 1

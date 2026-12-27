import re

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QMenu

import active
import model
import sv_viewer
import tracing
import waves

RTL = """
interface link_if; logic valid; logic [3:0] data;
  modport src(output valid, data); modport dst(input valid, data); endinterface
module sender(input logic clk, rst_n, input logic [3:0] d, link_if.src o);
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) o.valid <= 1'b0;                    // RESET
    else o.valid <= d != 0;                         // SEND
  assign o.data = d;                                // DATA
endmodule
module taker(input logic clk, input logic [1:0] mode, link_if.dst i, output logic [3:0] q);
  logic hidden;
  logic [3:0] next, r, s;
  always_comb begin
    next = q;                                       // KEEP
    case (mode)
      2'd0: if (i.valid) next = i.data;             // TAKE
      2'd1: for (int k = 0; k < 4; k++)
        if (k == 2) next[k] = ~q[k];                // LOOP
      default: next = q + 1;                        // COUNT
    endcase
  end
  always_ff @(posedge clk) q <= next;               // REG
  always_ff @(posedge clk) if (hidden) r <= 4'd1;   // ONE
    else r <= 4'd2;                                 // TWO
  assign s = mode == 0 ? 4'd3
           : mode == 1 ? 4'd4                       // FOUR
           : 4'd5;
endmodule
module top(input logic clk, rst_n, input logic [3:0] d, input logic [1:0] mode,
           output logic [3:0] q, output logic [3:0] parts);
  link_if bus ();
  sender a (.clk, .rst_n, .d, .o(bus));
  taker b (.clk, .mode, .i(bus), .q);
  assign parts[1:0] = q[1:0];                       // LOW
  assign parts[3:2] = ~q[3:2];                      // HIGH
endmodule
"""

SIGNALS = {"top": [("clk", 1), ("rst_n", 1), ("d", 4), ("mode", 2), ("q", 4), ("parts", 4)],
           "bus": [("valid", 1), ("data", 4)], "a": [("clk", 1), ("rst_n", 1), ("d", 4)],
           "b": [("clk", 1), ("mode", 2), ("q", 4), ("next", 4), ("r", 4), ("s", 4)]}

# time: values that change. The clock rises at 5, 15, 25, 35, 45.
CHANGES = {
    0: dict(clk=0, rst_n=0, d=0, mode=0, q=0, parts=12, valid=0, data=0, next=0, r=0, s=3),
    2: dict(rst_n=1), 5: dict(clk=1), 7: dict(d=9, data=9), 10: dict(clk=0),
    15: dict(clk=1, valid=1, next=9), 20: dict(clk=0),
    25: dict(clk=1, q=9, parts=5), 27: dict(mode=1, next=13, s=4), 30: dict(clk=0),
    35: dict(clk=1, q=13, parts=1, next=9, r=2), 38: dict(rst_n=0, valid=0), 40: dict(clk=0),
    45: dict(clk=1, q=9, parts=5, next=13),
    50: dict(clk=0)}


def vcd(changes=CHANGES):
    names = [n for part in SIGNALS.values() for n, _ in part]
    out = ["$timescale 1ns $end"]

    def declare(part):
        out.extend(f"$var wire {w} {n} {n} [{w - 1}:0] $end" for n, w in SIGNALS[part])
    out.append("$scope module top $end")
    declare("top")
    for part in ("bus", "a", "b"):
        out.append(f"$scope module {part} $end")
        declare(part)
        out.append("$upscope $end")
    out += ["$upscope $end", "$enddefinitions $end"]
    for time, values in changes.items():
        out.append(f"#{time}")
        out += [f"b{v:b} {n}" for n, v in values.items() if n in names]
    return "\n".join(out) + "\n"


def line_of(mark):
    return next(i for i, t in enumerate(RTL.split("\n"), 1) if f"// {mark}" in t)


@pytest.fixture
def files(tmp_path):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "t.sv").write_text(RTL)
    (tmp_path / "t.vcd").write_text(vcd())
    return tmp_path


def finder(files):
    design = model.load([files / "rtl"])
    link = waves.Link(waves.load(files / "t.vcd"), design)
    return active.Finder(tracing.Tracer(design), link)


def ask(f, path, time):
    symbol = f.link.design.tops[0].symbol.body.lookupName(path)
    answer = f.find(symbol, time)
    marks = {line_of(m): m for m in re.findall(r"// ([A-Z]+)", RTL)}
    return answer, [marks.get(h.where[1], h.kind) for h in answer.hits]


@pytest.mark.parametrize("path, time, marks, when", [
    ("bus.valid", 20, ["SEND"], 15),            # through a modport
    ("bus.valid", 41, ["RESET"], 38),           # an asynchronous reset between the edges
    ("bus.data", 41, ["DATA"], 7),
    ("b.next", 16, ["TAKE"], 15),               # the condition is a signal of an interface
    ("b.next", 28, ["LOOP"], 27),               # one bit, written in a loop
    ("q", 26, ["REG"], 25),
    ("b.s", 50, ["FOUR"], 27),                  # an operand of ?: over several lines
    ("parts", 26, ["LOW", "HIGH"], 25),
    ("parts", 36, ["HIGH"], 35),                # only bit 2 changed
    ("d", 50, ["top-level input"], 7)])
def test_active_driver(files, path, time, marks, when):
    answer, found = ask(finder(files), path, time)
    assert sorted(found) == sorted(marks)
    assert answer.time == when and answer.sure and not answer.differs


def test_what_was_not_recorded_is_named(files):
    answer, found = ask(finder(files), "b.r", 40)
    assert found == ["TWO", "ONE"] or found == ["ONE", "TWO"]
    assert not answer.sure and answer.missing == ["top.b.hidden"]


def test_a_clock_that_was_not_recorded(files):
    (files / "t.vcd").write_text(vcd().replace("$var wire 1 clk clk", "$var wire 1 clk other"))
    answer, found = ask(finder(files), "bus.valid", 20)
    assert sorted(found) == ["RESET", "SEND"] and not answer.sure
    assert answer.missing == ["top.a.clk"]


def test_a_value_the_code_does_not_give(files):
    changes = {t: dict(v) for t, v in CHANGES.items()}
    changes[25]["q"] = 8
    (files / "t.vcd").write_text(vcd(changes))
    answer, found = ask(finder(files), "q", 26)
    assert found == ["REG"] and answer.differs


def test_a_value_since_the_start(files):
    answer, found = ask(finder(files), "q", 20)
    assert found == ["REG"] and answer.old == "" and answer.new == "0000" and answer.time == 15
    answer, _ = ask(finder(files), "b.next", 3)
    assert answer.time == 0 and answer.sure


def test_a_delayed_assignment(files):
    text = RTL.replace("q <= next; ", "q <= #1 next;")
    (files / "rtl" / "t.sv").write_text(text)
    changes = {t: dict(v) for t, v in CHANGES.items()}
    changes[26] = dict(q=changes[25].pop("q"))
    (files / "t.vcd").write_text(vcd(dict(sorted(changes.items()))))
    answer, found = ask(finder(files), "q", 26)
    assert found == ["REG"] and answer.time == 25 and not answer.differs


# ------------------------------------------------------------------ in the window

@pytest.fixture
def window(app, files):
    w = sv_viewer.Window()
    w.show()
    assert w.open([str(files / "rtl")]) and w.open_waves(str(files / "t.vcd"))
    app.processEvents()
    return w


def shown_line(window):
    return window.source.editor.textCursor().blockNumber() + 1


def test_from_a_wire(window):
    window.waves.canvas.set_cursor(50)
    wire = next(w for w in window.diagram.wires if w.net.name == "q")
    menu = window.diagram._trace_menu(QMenu(window),
                                      *window.diagram._nets_target([wire.net.key]))
    next(a for a in menu.actions() if a.text() == "Trace active driver of q").trigger()
    assert shown_line(window) == line_of("REG") and window.waves.cursor == 45
    top = window.traces.topLevelItem(0)
    assert [top.text(i) for i in (0, 2, 3)] == ["Active driver of q", "d→9", "45 ns"]
    assert "next=9→d" in window._note(line_of("REG"))


def test_step_by_step_in_the_waves(window):
    c = window.waves.canvas
    window._add_waves([window.design.find("top.b").symbol.body.lookupName("next"),
                       window.design.tops[0].symbol.body.lookupName("bus")])
    c.set_cursor(20)
    c.current = next(r for r in c.rows if r.path == "top.b.next")
    QTest.keyClick(c, Qt.Key.Key_D)
    assert shown_line(window) == line_of("TAKE") and c.cursor == 15
    assert c.isVisible() and window.traces.topLevelItemCount() == 1      # stays in the waves
    c.current = next(r for r in c.rows if r.path == "top.bus.valid")
    QTest.keyClick(c, Qt.Key.Key_D)
    assert shown_line(window) == line_of("SEND")


def test_from_the_source(window):
    window._show_module(window.design.find("top.b"))
    window.waves.canvas.set_cursor(40)
    word = next(w for w in window.source.words(line_of("ONE")) if w.text == "r")
    menu = QMenu(window)
    window._word_menu(menu, word)
    next(a for a in menu.actions() if a.text() == "Trace active driver of r").trigger()
    title = window.traces.topLevelItem(0).text(0)
    assert window.traces.isVisible()                # there is something to choose
    assert title.startswith("Possible drivers of r;")
    assert "not recorded: top.b.hidden" in title

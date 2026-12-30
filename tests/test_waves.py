from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

import model
import bajic
import wave_view
import waves

RTL = """
package p; typedef enum logic [1:0] {IDLE, RUN, DONE} state_t;
  typedef struct packed { state_t s; logic [3:0] n; } pair_t; endpackage
interface link_if; logic valid; logic [3:0] data; endinterface
module leaf import p::*; (input logic clk, input logic [7:0] d, output logic [7:0] q);
  state_t state;   // clk in a comment
  pair_t pair;
  logic signed [3:0] err;
  logic [3:0] mem [2];
  logic [0:3] up;
  /* clk
     clk */
  always_ff @(posedge clk) q <= d;
endmodule
module top(input logic clk, input logic [7:0] d, output logic [7:0] q);
  link_if bus ();
  logic [7:0] mid;
  leaf a (.clk, .d, .q(mid));
  for (genvar i = 0; i < 2; i++) begin : g
    logic [7:0] x;
    leaf b (.clk, .d(mid), .q(x));
  end
  assign q = g[0].x;
endmodule
"""

# Below a testbench with the same names; q comes bit by bit, pair field by field.
VCD = """$date today $end
$timescale 10 ns $end
$scope module tb $end
 $var reg 1 ! clk $end
 $var reg 8 " d [7:0] $end
 $scope module dut $end
  $var wire 1 ! clk $end
  $var wire 8 " d [7:0] $end
  $var wire 2 q0 q [1:0] $end
  $var wire 6 q1 q [7:2] $end
  $var wire 8 m mid [7:0] $end
  $scope module bus $end
   $var wire 1 bv valid $end
   $var wire 4 bd data [3:0] $end
  $upscope $end
  $scope module a $end
   $var wire 1 ! clk $end
   $var reg 2 s state [1:0] $end
   $scope struct pair $end
    $var reg 2 s s [1:0] $end
    $var reg 4 n n [3:0] $end
   $upscope $end
   $var reg 4 e err[3:0] $end
   $var reg 4 m0 mem[0] [3:0] $end
   $var reg 4 m1 \\mem[1] [3:0] $end
   $var reg 1 u0 up [0] $end
   $var reg 1 u1 up [1] $end
   $var reg 1 u2 up [2] $end
   $var reg 1 u3 up [3] $end
  $upscope $end
  $scope module g[1] $end
   $var wire 8 gx x [7:0] $end
  $upscope $end
 $upscope $end
 $var real 64 r level $end
$upscope $end
$enddefinitions $end
$comment 1! is not a change $end
#0
$dumpvars
0! bx " b0 q0 b1 q1 bx m 0bv b0 bd b0 s b101 n b0 e b1 m0 b10 m1 0u0 0u1 1u2 0u3 r1.5 r bz gx
$end
#5
1! b1010 " b1010 m b1 s b1111 e
#10
0! b11 q0
b10 s
#15
1!
b0 "
b11111111 "
#40
"""


@pytest.fixture
def files(tmp_path):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "t.sv").write_text(RTL)
    (tmp_path / "t.vcd").write_text(VCD)
    return tmp_path


@pytest.fixture
def link(files):
    return waves.Link(waves.load(files / "t.vcd"), model.load([files / "rtl"]))


def find(link, path):
    module, _, name = path.rpartition(".")
    if module == "top.bus":
        module, name = "top", "bus." + name
    return link.signals(link.design.find(module).symbol.body.lookupName(name))


def values(link, path):
    [s] = find(link, path)
    return [s.text(t) for t in (0, 4, 5, 6, 10, 15, 40)]


def test_design_is_found_below_the_testbench(link):
    assert link.scopes["top"].path == "tb.dut"
    assert waves.Link(link.dump, link.design, {"top": "tb"}).scopes["top"].path == "tb"


def test_values(link):
    assert values(link, "top.clk") == ["0", "0", "0→1", "1", "1→0", "0→1", "1"]
    # Two changes at one time: only the last counts.
    assert values(link, "top.d") == ["xx", "xx", "xx→0a", "0a", "0a", "0a→ff", "ff"]
    assert values(link, "top.q")[3:5] == ["04", "04→07"]              # two parts
    assert values(link, "top.a.state") == ["IDLE", "IDLE", "IDLE→RUN", "RUN", "RUN→DONE",
                                           "DONE", "DONE"]
    assert values(link, "top.a.pair")[0] == "05"
    assert values(link, "top.a.pair")[3] == "15"
    assert values(link, "top.a.up")[0] == "2"                         # up[0] is on the left
    assert find(link, "top.a.q") == []                                # not in the file


def test_several_signals_of_one_symbol(link):
    assert [(s.path, s.text(0)) for s in find(link, "top.a.mem")] == [
        ("top.a.mem[0]", "1"), ("top.a.mem[1]", "2")]
    bus = link.design.tops[0].symbol.body.lookupName("bus")
    assert [s.path for s in link.signals(bus)] == ["top.bus.valid", "top.bus.data"]
    assert link.signal(bus) is None
    [x] = link.signals(link.design.tops[0].symbol.body.lookupName("g[1].x"))
    assert x.text(0) == "zz"


def test_radix_and_numbers(link):
    [err] = find(link, "top.a.err")
    assert err.numbers(0, 1) == [0, -1]
    for radix, text in ((waves.SIGNED, "-1"), (waves.UNSIGNED, "15"), (waves.BINARY, "1111")):
        err.radix = radix
        assert err.text(6) == text
    assert find(link, "top.d")[0].numbers(0, 2) == [None, 10, 255]
    assert waves.show("0000x1xxzzzz") == "0Xz"
    assert waves.show("xxxxx") == "xx" and waves.show("10x", waves.UNSIGNED) == "X"
    level = link.dump.root.scopes["tb"].vars["level"][None]
    assert waves.Signal("level", level).numbers(0, 0) == [1.5]


def test_times(link):
    dump = link.dump
    assert (dump.start, dump.end) == (0, 40)
    assert [dump.time_text(t) for t in (0, 5, 125, 100000000)] == ["0", "50 ns", "1.25 µs", "1 s"]
    clk = find(link, "top.clk")[0].wave
    assert (clk.after(5), clk.before(5), clk.after(15), clk.before(0)) == (10, 0, None, None)
    assert clk.near(8) == 10


def test_changes_across_blocks(files, monkeypatch):
    whole = waves.load(files / "t.vcd")
    monkeypatch.setattr(waves, "CHUNK", 7)
    pieces = waves.load(files / "t.vcd")
    assert (pieces.start, pieces.end, pieces.scale) == (whole.start, whole.end, whole.scale)
    for a, b in zip(whole.root.walk(), pieces.root.walk()):
        for name, parts in a.vars.items():
            for bits, w in parts.items():
                assert (w.times, w.values) == (b.vars[name][bits].times, b.vars[name][bits].values)


def test_unusable_files(tmp_path):
    f = tmp_path / "a.fsdb"
    f.write_bytes(b"\0\1\2")
    with pytest.raises(ValueError, match="convert the file"):
        waves.load(f)
    f = tmp_path / "a.vcd"
    f.write_text("$timescale 1ns $end $scope module t $end")
    with pytest.raises(ValueError, match="may not have finished"):
        waves.load(f)
    with pytest.raises(ValueError, match="Cannot read"):
        waves.load(tmp_path / "none.vcd")
    f.write_text(VCD)
    assert waves.load(f, lambda part: False) is None              # cancelled


def test_a_file_that_is_still_being_written(tmp_path):
    f = tmp_path / "a.vcd"
    f.write_text(VCD + "b1111 \"\n#5")                             # the time is cut off
    assert waves.load(f).end == 40


# ------------------------------------------------------------------ the panel

@pytest.fixture
def window(app, files):
    w = bajic.Window()
    w.show()
    assert w.open([str(files / "rtl")]) and w.open_waves(str(files / "t.vcd"))
    app.processEvents()
    return w


def paths(window):
    return [r.path for r in window.waves.rows]


def beside(window):
    return {w.net.name: w.value for w in window.diagram.wires}


def test_ports_are_shown_first(window):
    assert paths(window) == ["top.clk", "top.d", "top.q"]
    assert window.waves.isVisible() and "top is tb.dut" in window.waves.note.text()
    assert window.waves.canvas.grab().width() > 0


def test_values_beside_the_wires(window):
    window.waves.canvas.set_cursor(5)
    assert beside(window)["mid"] == "xx→0a" and beside(window)["clk"] == "0→1"
    assert beside(window)["g[*].x"] == ""                         # two signals in one wire
    window.waves.annotate.setChecked(False)
    assert set(beside(window).values()) == {""}
    window.waves.annotate.setChecked(True)
    window.close_waves()
    assert set(beside(window).values()) == {""}
    assert window.waves.open.isVisible() and not window.waves.file.isVisible()


def test_waves_are_a_tab(window):
    tabs = window.messages
    assert [tabs.tabText(i) for i in range(tabs.count())] == [
        "Trace", "Console", "Waves", "Flow", "Clocks", "Activity", "Lint", "Paths", "States"]
    window.toggle_waves()
    assert not tabs.isVisible()
    window.toggle_waves()
    assert window.waves.isVisible()
    tabs.setCurrentWidget(tabs.console)
    window.toggle_waves()                                         # to the tab, not away
    assert window.waves.isVisible()
    tabs.setCurrentWidget(tabs.console)
    window._add_waves([window.design.tops[0].symbol.body.lookupName("mid")])
    assert window.waves.isVisible() and window.waves.canvas.current.path == "top.mid"


def test_values_in_the_source(window):
    leaf = window.design.find("top.a")
    window._show_module(leaf)
    window.waves.canvas.set_cursor(6)
    lines = RTL.split("\n")

    def note(text):
        return window._note(next(i for i, t in enumerate(lines) if text in t) + 1)
    assert note("state_t state;") == "state=RUN"                  # nothing for the comment
    assert note("always_ff") == "clk=1"
    assert note("endmodule") == ""
    window.source.grab()


def test_menus_add_signals(window):
    window.waves.rows.clear()
    a = next(b.box for b in window.diagram.boxes if b.box.name == "a")
    menu = {x.text(): x for x in window.diagram.menu_for(a).actions()}
    menu["Add the ports of a to the waves"].trigger()
    assert paths(window) == ["top.a.clk"]                         # the others are not recorded
    window._add_waves([window.design.tops[0].symbol.body.lookupName("bus")])
    assert paths(window)[1:] == ["top.bus.valid", "top.bus.data"]
    window._add_waves([window.design.tops[0].symbol.body.lookupName("bus")])
    assert len(paths(window)) == 3
    window._add_waves([window.design.find("top.a").symbol.body.lookupName("q")])
    assert "Not recorded" in window.info.text()


def test_cursor_keys_and_mouse(window):
    c = window.waves.canvas
    c.current = c.rows[0]
    c.setFocus()
    QTest.keyClick(c, Qt.Key.Key_Right)
    assert c.cursor == 5
    QTest.keyClick(c, Qt.Key.Key_Right)
    QTest.keyClick(c, Qt.Key.Key_Left)
    assert c.cursor == 5
    at = QPoint(round(c._x(10)) + 4, 24 + 11)                     # close to a change of clk
    QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, pos=at)
    assert c.cursor == 10
    QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
                     QPoint(round(c._x(5)), 24 + 11))
    assert c.cursors == [10, 5, None] and c.active == 1 and c.cursor == 5
    QTest.keyClick(c, Qt.Key.Key_Backspace)
    assert paths(window) == ["top.d", "top.q"] and window.here.path == "top"


def test_place_and_remove_cursors(window):
    view, c = window.waves, window.waves.canvas
    first, second, third = view.cursor_buttons

    def click(button):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
    assert first.isChecked() and second.text() == "+ Cursor 2" and not view.drop.isEnabled()
    c.set_cursor(10)
    rows = c.top
    click(second)                                        # starts at the selected one, with room for the time
    assert c.cursors == [10, 10, None] and c.top > rows
    assert second.isChecked() and not first.isChecked() and second.text() == "Cursor 2"
    c.current = c.rows[0]
    click(view.jogs[1])                                  # only the selected one moves
    assert c.cursors == [10, 15, None] and "150 ns" in view.time.text()
    QTest.mouseClick(c.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(round(c._x(20)), c.top + 11))
    assert c.cursors == [10, 20, None]
    click(third)
    c.set_cursor(30)
    click(first)
    assert c.cursor == 10 and first.isChecked() and "100 ns" in view.time.text()
    click(first)                                         # stays selected
    assert first.isChecked()
    # The label of a cursor selects it and drags it.
    flag = dict(c._flags())[2].center().toPoint()
    QTest.mousePress(c.viewport(), Qt.MouseButton.LeftButton, pos=flag)
    assert c.active == 2 and c.cursor == 30
    QTest.mouseMove(c.viewport(), QPoint(round(c._x(25)), 5))
    QTest.mouseRelease(c.viewport(), Qt.MouseButton.LeftButton)
    assert c.cursors == [10, 20, 25]
    click(view.drop)                                     # the closest one is selected then
    assert c.cursors == [10, 20, None] and c.active == 1
    QTest.keyClick(c, Qt.Key.Key_1)
    assert c.active == 0
    window.open_waves(window.dump.path)                  # the same file keeps them
    assert c.cursors == [10, 20, None]
    click(view.drop)
    click(view.drop)
    assert c.cursors == [None, 20, None] and c.top == rows and not view.drop.isEnabled()
    window.close_waves()
    assert c.cursors == [None] * 3 and not first.isEnabled()


def test_times_between_cursors(window, monkeypatch):
    c = window.waves.canvas
    drawn = []

    class Painter(wave_view.QPainter):
        def drawText(self, *args):
            drawn.append((args[-1], args[0]))
            super().drawText(*args)
    monkeypatch.setattr(wave_view, "QPainter", Painter)

    def boxes():
        drawn.clear()
        c.grab()
        return {t: r for t, r in drawn if isinstance(r, QRectF) and r.top() == wave_view.RULER + 2}
    c.cursors = [30, 5, 20]                              # in order of time, not of number
    c._layout()
    found = boxes()
    assert list(found) == ["150 ns", "100 ns"]
    assert abs(found["150 ns"].center().x() - (c._x(5) + c._x(20)) / 2) < 1
    c.cursors = [10, 11, 12]                             # too close for the boxes: side by side
    a, b = [r for t, r in (boxes(), drawn)[1] if t == "10 ns" and isinstance(r, QRectF)]
    assert a.right() < b.left()
    c.cursors = [5, 5, None]                             # at the same time: both labels, no box
    assert not boxes()
    one, two = (r for _, r in c._flags())
    assert one.right() < two.left()


def test_jog(window):
    c, said = window.waves.canvas, []
    c.said.connect(said.append)
    c.current = None
    c.step(True)
    assert "Click a signal" in said.pop() and "Click a signal" in window.info.text()
    c.current = row = c.rows[0]
    c.set_cursor(window.dump.end)
    c.step(True)
    assert said == [f"{row.path} does not change after the cursor"]
    # A value that is recorded again is no change.
    wave = waves.Wave(1)
    wave.times, wave.values = [0, 5, 10, 15, 20], [b"0", b"1", b"1", b"0", b"0"]
    c.current = wave_view.Row("x", waves.Signal("x", wave))
    c.set_cursor(0)
    there = []
    for forward in (True, True, True, False, False):
        c.step(forward)
        there.append(c.cursor)
    assert there == [5, 15, 15, 5, 0]


def test_own_window_and_back(window):
    view, panel = window.waves, window.messages
    titles = [panel.tabText(i) for i in range(panel.count())]
    c = view.canvas
    c.current = c.rows[0]
    c.set_cursor(10)
    c.select_cursor(1)
    shown = c.cursors[:], paths(window)
    view.place.click()
    own = view.window()
    assert own is not window and own.isVisible() and view.isVisible() and view.place.text() == "Put back"
    assert [panel.tabText(i) for i in range(panel.count())] == [t for t in titles if t != "Waves"]
    assert (c.cursors, paths(window)) == shown
    QTest.keyClick(c, Qt.Key.Key_Right)                  # works as before
    assert c.cursor == 15
    c.set_cursor(window.dump.end)
    c.step(True)
    assert "does not change after" in own.statusBar().currentMessage()
    panel.hide()
    window.toggle_waves()                                # neither hides it nor needs the panel
    window._add_waves([window.design.find("top.a").symbol.body.lookupName("clk")])
    assert own.isVisible() and view.window() is own and panel.isHidden()
    own.resize(own.width(), 333)
    own.close()                                          # the same as "Put back"
    assert [panel.tabText(i) for i in range(panel.count())] == titles
    assert view.window() is window and view.isVisible() and panel.currentWidget() is view
    assert view.place.text() == "Detach" and c.cursors[0] == 10
    view.place.click()
    assert view.window().height() == 333                 # remembers its size
    view.place.click()
    assert view.window() is window and panel.indexOf(view) == titles.index("Waves")
    view.place.click()
    own = view.window()
    window.close()                                       # takes the other one along
    assert not own.isVisible() and not panel.away


def test_zoom_keeps_the_place(window):
    c = window.waves.canvas
    x = c._left() + 300
    time = c._time(x)
    c.zoom(4, x)
    assert abs(c._time(x) - time) < 0.01
    c.zoom(1e9, x)
    c.zoom(1e-9, x)
    assert c.start == 0 and c._x(40) < c.viewport().width()


def test_curve_and_rows_that_changed(window):
    c = window.waves.canvas
    window._add_waves([window.design.find("top.a").symbol.body.lookupName("err")])
    row = c.rows[-1]
    c.set_curve(row, True)
    c.set_radix(row, waves.UNSIGNED)
    c.grab()
    assert row.signal.numbers(0, 1) == [0, 15] and row.height > 22
    window._add_waves([window.design.find("top").symbol.body.lookupName("mid")])
    c.set_curve(c.rows[-1], True)                                 # has unknown values
    c.grab()


def test_show_row(window):
    window._add_waves([window.design.find("top.a").symbol.body.lookupName("state")])
    window.show_row(window.waves.rows[-1])
    assert [i.box.name for i in window.diagram.boxes if i.selected] == ["a"]
    assert window.source.editor.textCursor().block().text().startswith("  state_t state;")


def test_reload_reads_a_new_simulation(window, files):
    window.waves.canvas.set_cursor(6)
    window.waves.canvas.set_radix(window.waves.rows[1], waves.UNSIGNED)
    (files / "t.vcd").write_text(VCD.replace('b1010 "', 'b1100 "'))
    window.reload()
    row = window.waves.rows[1]
    assert window.waves.canvas.value(row) == "12" and window.waves.cursor == 6
    (files / "rtl" / "t.sv").write_text(RTL.replace("output logic [7:0] q);\n  link",
                                                    "output logic [7:0] z);\n  link")
                                        .replace("assign q", "assign z"))
    window.reload()
    assert window.waves.rows[2].signal is None and "newer" in window.waves.note.text()
    window.waves.grab()


def test_unusable_file_leaves_things_alone(window, files, monkeypatch):
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[-1]))
    (files / "bad.vcd").write_text("hello")
    assert not window.open_waves(str(files / "bad.vcd"))
    assert said == ["bad.vcd is not a VCD or FST file."] and len(window.waves.rows) == 3


def test_waves_without_a_design(app, files):
    w = bajic.Window()
    w.show()
    assert w.open_waves(str(files / "t.vcd"))
    w.grab()
    w.open([str(files / "rtl")])
    assert "top is tb.dut" in w.waves.note.text()
    QApplication.processEvents()

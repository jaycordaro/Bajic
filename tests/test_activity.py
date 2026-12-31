from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

import bajic
import model
import waves
from activity import CONSTANT, FOLLOWS, PARTLY, SOURCE, Activity, Cancelled, Count, _ranges
from activity_view import STEPS, percent, step
from clocks import Clocks

DATA = Path(__file__).parent / "data"
SV = DATA / "busy.sv"
MARKS = {t.split("// ")[1].strip(): i for i, t in enumerate(SV.read_text().split("\n"), 1) if "// " in t}


@pytest.fixture(scope="module")
def link():
    return waves.Link(waves.load(DATA / "busy.vcd"), model.load([SV]))


@pytest.fixture(scope="module")
def found(link):
    return Activity(link, Clocks(link.design))


def stuck(found):
    return {s.name.removeprefix("tb.dut."): s for s in found.stuck}


def idle(found):
    return {i.name.removeprefix("tb.dut."): i for i in found.idle}


# ------------------------------------------------------------------ counting

def slowly(wave, start, end):
    """(toggles, toggled bits, changes), one value and one bit at a time."""
    now, toggles, bits, changes, i = {}, 0, 0, 0, wave.first()
    held = wave.index(start)
    while i is not None and wave.time(i) <= end:
        if i >= held:
            flips = 0
            for k, c in enumerate(reversed(wave.bits(i))):
                if c in "01":
                    flips |= (now.get(k, c) != c) << k
                    now[k] = c
            toggles, bits, changes = toggles + flips.bit_count(), bits | flips, changes + bool(flips)
        i = wave.next(i)
    return toggles, bits, changes


@pytest.mark.parametrize("name", ["mix.vcd", "mix_zlib.fst", "mix_fastlz.fst", "mix_lz4.fst", "mix_whole.fst",
                                  "pipe.vcd", "busy.vcd"])
def test_counts(name):
    dump = waves.load(DATA / name)
    size = dump.end - dump.start
    all_ = [w for s in dump.root.walk() for v in s.vars.values() for w in v.values() if not w.real]
    assert len(all_) > 15
    for w in all_:
        for start, end in ((dump.start, dump.end), (dump.start + size // 3, dump.end - size // 3),
                           (dump.end, dump.end)):
            c = Count(w).read(start, end)
            assert (c.toggles, c.toggled, c.changes[c.full]) == slowly(w, start, end)


@pytest.mark.parametrize("values, toggles, first, known, unknown, lost", [
    ([b"0", b"x", b"1"], 1, 0, 1, True, True), ([b"x", b"1"], 0, 1, 1, True, False),
    ([b"0", b"x"], 0, 0, 1, True, True), ([b"x"], 0, 0, 0, True, False), ([b"1", b"1"], 0, 1, 1, False, False),
    ([b"x10", b"110", b"1"], 3, 6, 7, True, False), ([b"zz", b"x1"], 0, 1, 1, True, False)])
def test_unknown_bits(values, toggles, first, known, unknown, lost):
    w = waves.Wave(max(map(len, values)))
    w.times, w.values = list(range(len(values))), values
    c = Count(w).read(0, 99)
    assert (c.toggles, c.first, c.known, bool(c.unknown), bool(c.lost)) == (toggles, first, known, unknown, lost)


def test_ranges():
    assert _ranges(0b1011100) == [(2, 4), (6, 6)] and _ranges(0) == [] and _ranges(1) == [(0, 0)]


# ------------------------------------------------------------------ signals that stay the same

def test_never_change(found):
    s = stuck(found)
    assert {n: x.kind for n, x in s.items() if x.kind != PARTLY} == {
        "mode": SOURCE, "clk2": SOURCE, "nothing": SOURCE, "u_dead.run": SOURCE, "u_dead.ready": SOURCE,
        "off": FOLLOWS, "off2": FOLLOWS, "out": FOLLOWS, "open_": FOLLOWS, "two": FOLLOWS, "u_dead.q": FOLLOWS,
        "tied": CONSTANT}
    assert s["mode"].followers == 3 and s["mode"].why == "The testbench never changes it."
    assert s["nothing"].why == "Nothing drives it." and s["nothing"].value == "always X"
    assert s["u_dead.run"].why == "It waits for signals that wait for it: ready."
    assert s["two"].why == "Its clock clk2 never runs."
    assert s["off"].why.endswith("stays the same: mode.") and s["off"].value == "always 0"
    assert s["off2"].why.endswith("never changes either: off.") and s["out"].value == "always 1"
    assert s["u_dead.q"].value == "X, then always 0"


def test_some_bits(found):
    s = {n: x for n, x in stuck(found).items() if x.kind == PARTLY}
    assert {"count[7:6]", "d[7]", "parts[1]", "u_bank.kept[7]"} <= set(s)
    assert s["count[7:6]"].why == "2 of its 8 bits never change."


# ------------------------------------------------------------------ busy signals

def test_busiest(found):
    busy = {i.path.removeprefix("tb.dut."): i for i in found.busy}
    assert found.busy[0].path == "tb.dut.d" and found.cycles[found.clocks.domains[0]] == 41
    assert busy["count"].rate == busy["count"].toggles / 8 / 41
    assert busy["glitch"].restless and not busy["d"].restless
    # Neither clocks nor copies of a signal in other modules.
    assert not {"clk", "gclk", "u_bank.clk", "u_bank.d", "kept", "u_dead.d", "u_dead.start"} & set(busy)
    assert found.toggles == sum(p.toggles for p in found.modules)


def test_rates_for_the_diagram(found):
    assert found.of_signals(["tb.dut.mode"]) == 0 and found.of_signals(["tb.dut.clk"]) is None
    assert found.of_signals(["tb.dut.u_bank.d"]) == found.of_signals(["tb.dut.d"]) > 0.5
    assert found.of_module("tb") == found.of_module("tb.dut") != found.of_code("tb.dut")
    assert found.of_module("tb.nowhere") is None
    assert [step(r).heat for r in (0, 0.001, 0.01, 0.1, 0.2, 3)] == [0, 1, 2, 3, 4, 4] and STEPS[0].heat == 0
    assert [percent(p) for p in (None, 0, 0.0001, 0.5, 0.9999, 1, 2)] == \
        ["", "0.0%", "<0.1%", "50.0%", "99.9%", "100%", "200.0%"]


# ------------------------------------------------------------------ clock gating

def test_idle_registers(found, link):
    i = idle(found)
    assert {n: x.enabled for n, x in i.items()} == {
        "u_bank.kept": True, "u_bank.held": True, "u_bank.copy": False, "u_dead.run": True, "u_dead.ready": True,
        "u_dead.q": True, "parts": False, "slow": False, "count": False}
    assert i["slow"].edges < 7 and i["parts"].edges in (40, 41)          # its gated clock; falling edges
    copy = i["u_bank.copy"]
    scope = link.dump.root.find(["tb", "dut", "u_bank"])
    changes = slowly(next(iter(scope.vars["copy"].values())), 0, link.dump.end)[2]
    assert copy.edges == 41 and copy.used == changes / 41 and copy.saved == 8 * (41 - changes)
    assert i["u_bank.kept"].hit.where[1] == MARKS["KEPT"] and i["u_bank.held"].hit.where[1] == MARKS["HELD"]
    assert found.idle == sorted(found.idle, key=lambda x: (-x.saved, x.name))
    assert next(p for p in found.modules if p.path == "tb.dut.u_dead").used == 0


def test_part_of_the_time(link):
    clocks = Clocks(link.design)
    late = Activity(link, clocks, 100, 200)
    assert late.cycles[clocks.domains[0]] == 10
    assert "rst_n" in stuck(late) and stuck(late)["rst_n"].value == "always 1"


def test_cancel(link):
    with pytest.raises(Cancelled):
        Activity(link, Clocks(link.design), progress=lambda part: part < 0.5)


def test_bits_of_one_signal(tmp_path):
    """Each half of a register has its own clock and block."""
    (tmp_path / "t.sv").write_text("""module t(input logic a, b, input logic [1:0] d, output logic [3:0] q);
      always_ff @(posedge a) q[1:0] <= d;
      always_ff @(posedge b) begin if (d[0]) q[3:2] <= d; else q[3:2] <= '0; end
    endmodule""")
    lines = ["$timescale 1ns $end $scope module t $end"]
    lines += [f"$var wire {n} {c} {name} $end" for n, c, name in
              ((1, "a", "a"), (1, "b", "b"), (2, "d", "d [1:0]"), (4, "q", "q [3:0]"))]
    lines += ["$upscope $end $enddefinitions $end", "#0 0a 0b b0 d b0 q"]
    for t in range(1, 9):                        # 4 rising edges of a, 2 of b
        lines.append(f"#{t} {t % 2}a {int(t % 4 < 2)}b b{(t // 4) % 2:04b} q")
    (tmp_path / "t.vcd").write_text("\n".join(lines) + "\n")
    link = waves.Link(waves.load(tmp_path / "t.vcd"), model.load([tmp_path / "t.sv"]))
    found = {i.name: i for i in Activity(link, Clocks(link.design)).idle}
    assert set(found) == {"t.q[1:0]", "t.q[3:2]"}
    assert found["t.q[3:2]"].used == 0 and not found["t.q[3:2]"].enabled
    assert (found["t.q[1:0]"].edges, found["t.q[1:0]"].used) == (4, 0.5)


# ------------------------------------------------------------------ the window

@pytest.fixture
def window(app):
    w = bajic.Window()
    w.resize(1500, 900)
    w.show()
    assert w.open([SV])
    return w


def rows(tree):
    top = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
    return [r for t in top for r in ([t.child(i) for i in range(t.childCount())] or [t])]


def row(tree, name):
    return next(r for r in rows(tree) if r.text(0) == name)


def test_button_and_colours(window):
    assert not window.activity_action.isEnabled()
    window.open_waves(str(DATA / "busy.vcd"))
    window.go(window.design.find("tb.dut"))
    window.domains_action.setChecked(True)
    window.activity_action.trigger()
    view = window.activity_view
    assert window.messages.currentWidget() is view and not window.domains_action.isChecked()
    assert "12 signals never change, 5 to look at first" in view.title.text()
    heat = {i.box.name: i.domains[0].heat for i in window.diagram.boxes}
    assert heat["u_bank"] == 2 and heat["u_dead"] == 0           # only its inputs change
    assert "Activity: " in next(i for i in window.diagram.boxes if i.box.name == "u_bank").toolTip()
    assert {w.net.name: w.domain.heat for w in window.diagram.wires if w.domain}["d"] == 4
    assert not window.diagram.legend.isHidden() and STEPS[4].name in window.diagram.legend.text()
    window.domains_action.setChecked(True)               # one or the other
    assert not window.activity_action.isChecked()
    assert any(hasattr(d, "bits") for i in window.diagram.boxes for d in i.domains)
    window.domains_action.setChecked(False)
    assert all(i.domains is None for i in window.diagram.boxes)
    window.close_waves()
    assert not window.activity_action.isEnabled() and view.pages.currentIndex() == 0


def test_back_to_standard_colours(window):
    window.open_waves(str(DATA / "busy.vcd"))
    window.go(window.design.find("tb.dut"))
    diagram = window.diagram

    def picture():                                       # at the same size each time
        window.messages.hide()
        QApplication.processEvents()
        return diagram.grab().toImage()
    before = picture()

    def click_link():
        legend = diagram.legend
        assert not legend.isHidden() and "Back to standard colours" in legend.text()
        QTest.mouseClick(legend, Qt.MouseButton.LeftButton, pos=QPoint(40, legend.height() - 14))
        QApplication.processEvents()

    for action in (window.domains_action, window.activity_action):
        action.setChecked(True)
        assert picture() != before                       # the way back does not need the panel
        click_link()
        assert not action.isChecked() and picture() == before
        action.setChecked(True)
        window.messages._clear()                         # its tab
        assert not action.isChecked() and picture() == before
    # Emptying another tab changes nothing.
    window.activity_action.setChecked(True)
    window.messages.open(window.messages.console)
    window.messages._clear()
    assert window.activity_action.isChecked()


def test_escaped_text_is_shown_as_written(window):
    """Qt takes text for HTML only if it finds a tag in it; "a counter&#x27;s" has none."""
    for label in (window.info, window.activity_view.about, window.clock_view.about, window.lint_view.about,
                  window.estimate_view.about):
        assert label.textFormat() == Qt.TextFormat.RichText


def test_lists_and_clicks(window):
    window.open_waves(str(DATA / "busy.vcd"))
    window.activity_action.setChecked(True)
    view = window.activity_view

    def line():
        return window.source.editor.textCursor().block().text()
    view.stuck.itemClicked.emit(row(view.stuck, "off"), 0)
    assert "off, off2" in line()
    view.stuck.setCurrentItem(row(view.stuck, "off"))
    assert "mode" in view.about.text()
    view.lists.setCurrentIndex(2)
    assert view.only.isVisible() and "clocked" in view.about.text()
    assert len(rows(view.idle)) == 9
    view.only.setChecked(True)
    assert len(rows(view.idle)) == 4
    view.idle.itemClicked.emit(row(view.idle, "copy"), 0)
    assert "// COPY" in line()
    view.only.setChecked(False)
    view.modules.itemClicked.emit(row(view.modules, "tb.dut.u_dead"), 0)
    assert {r.text(0) for r in rows(view.idle)} == {"run", "ready", "q"} and view.everything.isVisible()
    view.everything.click()
    assert len(rows(view.idle)) == 9 and view.everything.isHidden()
    menu = QMenu()
    window._activity_menu(menu, view.idle.topLevelItem(0).data(0, 256).item.symbol)
    assert any("to the waves" in a.text() for a in menu.actions()) and len(menu.actions()) >= 4


def test_between_cursors(window):
    window.open_waves(str(DATA / "busy.vcd"))
    window.activity_action.setChecked(True)
    view, whole = window.activity_view, window.activity
    view.part.setChecked(True)
    view.again.click()
    assert window.activity is whole and "Cursor 2" in window.info.text()
    window.waves.canvas.set_cursor(200)
    window.waves.canvas.select_cursor(1)
    window.waves.canvas.set_cursor(100)
    view.again.click()
    assert (window.activity.start, window.activity.end) == (100, 200)
    assert "100 ns to 200 ns" in view.title.text() or "100 s to 200 s" in view.title.text()
    view.part.setChecked(False)
    window.reload()                                      # stays on
    assert window.activity_action.isChecked() and window.activity.end == window.dump.end
    window.messages.open(view)
    window.messages._clear()
    assert view.pages.currentIndex() == 0
    view.wanted.emit()
    assert view.pages.currentIndex() == 1

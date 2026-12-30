"""The longest paths of an estimate, by cells and by delay."""
import os
from pathlib import Path

import pytest

import estimate
import liberty
import model
from source_index import SourceIndex
from test_estimate import SOC, needs_yosys, result, wait, window      # noqa: F401

LIB = Path(__file__).resolve().parent / "timing.lib"


@pytest.fixture(scope="module")
def library():
    return liberty.load([LIB])


@pytest.fixture
def build(tmp_path):
    (tmp_path / "t.sv").write_text("module t(input logic a, b, c, output logic fast, slow, y);\nendmodule\n")
    design = model.load([str(tmp_path)])

    def read(cells, library=None, outputs=("fast", "slow", "y"), names=()):
        """`cells`: [(type, {pin: net})]. The nets are names; those of the ports are the ports."""
        bits = {}

        def bit(net):
            return net if net in ("0", "1") else bits.setdefault(net, len(bits) + 2)
        ports = {n: {"direction": "output" if n in outputs else "input", "bits": [bit(n)]}
                 for n in ("a", "b", "c", *outputs)}
        netlist = {str(i): {"type": kind, "parameters": {}, "attributes": {},
                            "port_directions": {p: "output" if p in "YQ" else "input" for p in pins},
                            "connections": {p: [bit(n)] for p, n in pins.items()}}
                   for i, (kind, pins) in enumerate(cells)}
        return estimate.read({"ports": ports, "cells": netlist,
                              "netnames": {n: {"bits": [bit(n)]} for n in (*ports, *names)}},
                             design.tops[0], SourceIndex(design), library=library)
    return read


def chain(kind, n, source, end):
    nets = [source, *(f"{end}{i}" for i in range(1, n)), end]
    return [(kind, {"A": a, "Y": y, **({"B": "1"} if kind == "NAND2" else {})}) for a, y in zip(nets, nets[1:])]


# ---- the tables

def test_tables(library):
    inv, nand = library.cells["INV"], library.cells["NAND2"]
    (edge, delay, slope), = inv.arcs["A", "Y", "rise"]
    assert edge == "fall" and library.timed() and inv.loads == {"A": pytest.approx(0.001)}
    # Times are in units of 10 ps, and capacitances in fF.
    assert (delay.slews, delay.loads) == ([0, pytest.approx(0.1)], [0, pytest.approx(0.01)])
    for at, value in (((0, 0), 0.01), ((0, 0.01), 0.02), ((0.1, 0), 0.03), ((0.05, 0.005), 0.025)):
        assert delay.at(*at) == (pytest.approx(value), False)
    assert delay.at(0, 0.02) == (pytest.approx(0.03), True) and delay.at(0.2, 0) == (pytest.approx(0.05), True)
    assert slope.at(5, 0.005) == (pytest.approx(0.06), False)            # does not depend on the slew
    assert slope.at(0, -1) == (0, False)                                  # never less than nothing
    (_, delay, slope), = nand.arcs["B", "Y", "rise"]                     # written the other way round
    assert delay.at(0.1, 0)[0] == pytest.approx(0.52) and delay.at(0, 0.01)[0] == pytest.approx(0.60)
    assert slope.at(9, 9) == (pytest.approx(0.04), False)
    assert not library.cells["BUF"].arcs and not library.cells["NOR2"].arcs      # no tables, or ones by wire length


def test_worst_of_several_conditions_and_unknown_sense(tmp_path):
    text = LIB.read_text().replace('function : "!A";', '''function : "!A";
      timing () { related_pin : "A"; when : "x"; timing_sense : non_unate;
        cell_rise (scalar) { values ("9"); } rise_transition (scalar) { values ("4"); } }
      timing () { related_pin : "A"; timing_type : hold_rising;
        cell_rise (scalar) { values ("99"); } rise_transition (scalar) { values ("4"); } }''')
    (tmp_path / "a.lib").write_text(text)
    arcs = liberty.load([tmp_path / "a.lib"]).cells["INV"].arcs
    assert [(e, d.at(0, 0)[0]) for e, d, _ in arcs["A", "Y", "rise"]] == [
        ("rise", pytest.approx(0.09)), ("fall", pytest.approx(0.09)), ("fall", pytest.approx(0.01))]


@pytest.mark.parametrize("old, new", [
    ('time_unit : "10ps"', 'time_unit : "soon"'), ('"1, 2", "3, 4"', '"1, 2", "3"'),
    ('index_1 ("0, 10"); index_2 ("0, 10"); }', 'index_1 ("0, 0"); index_2 ("0, 10"); }'),
    ("rise_transition (load)", "other (load)")])
def test_tables_that_cannot_be_used(tmp_path, old, new):
    assert old in LIB.read_text()
    (tmp_path / "a.lib").write_text(LIB.read_text().replace(old, new))
    cell = liberty.load([tmp_path / "a.lib"]).cells["INV"]
    assert cell.area == 1 and ("A", "Y", "rise") not in cell.arcs


def test_assumptions(library):
    slew, load = library.assumptions()
    assert load == pytest.approx(0.004) and slew == pytest.approx(0.05)      # four inverters; (1 + 4) × 10 ps


# ---- the paths

def test_slow_and_short_before_fast_and_deep(build, library):
    e = build(chain("INV", 6, "a", "fast") + chain("NAND2", 2, "b", "slow"), library)
    assert [(p.end.name, len(p.steps)) for p in e.paths.by_cells()] == [("fast", 6), ("slow", 2)]
    assert e.depth == 6 and e.end.name == "fast"
    slow, fast = e.paths.by_delay(0, 0.01)
    assert (slow.end.name, fast.end.name) == ("slow", "fast") and slow.delay > fast.delay
    assert (slow.start.name, slow.start.kind, fast.start.name) == ("b", "port", "a")
    assert not slow.missing and not fast.missing


def test_delays_add_up(build, library):
    p, = build(chain("NAND2", 1, "a", "n") + chain("INV", 1, "n", "slow"), library, ["slow"]).paths.by_delay(0.1, 0.01)
    nand, inv = p.steps
    # The first drives one inverter (1 fF), and gives it a slew of 40 ps. The second drives the assumed load.
    assert (nand.edge, inv.edge) == ("rise", "fall") and nand.load == pytest.approx(0.001) and nand.fanout == 1
    assert nand.delay == pytest.approx(0.53) and nand.slew == pytest.approx(0.04)
    assert inv.delay == pytest.approx(0.028) and inv.load == pytest.approx(0.01)
    assert p.delay == inv.total == pytest.approx(0.558) and p.outside == 0


def test_the_slower_edge(build, library):
    p, = build(chain("NAND2", 2, "a", "slow"), library, ["slow"]).paths.by_delay(0, 0)
    assert [s.edge for s in p.steps] in (["rise", "fall"], ["fall", "rise"])       # they alternate
    p, = build(chain("NAND2", 1, "a", "slow"), library, ["slow"]).paths.by_delay(0, 0)
    assert p.steps[0].edge == "rise" and p.delay == pytest.approx(0.50)


def test_a_missing_delay_is_not_free(build, library):
    cells = chain("INV", 3, "a", "fast") + [("NOR2", {"A": "b", "B": "c", "Y": "n"}), *chain("NAND2", 2, "n", "slow")]
    e = build(cells, library)
    fast, slow = e.paths.by_delay(0, 0.01)
    assert not fast.missing and slow.missing == 1 and slow.delay > fast.delay       # but ranked after it
    assert [s.delay is None for s in slow.steps] == [True, False, False]
    assert [p.end.name for p in e.paths.by_cells()] == ["fast", "slow"]


def test_complete_and_incomplete_to_the_same_end(build, library):
    e = build([("BUF", {"A": "a", "Y": "n"}), ("INV", {"A": "b", "Y": "m"}), ("NAND2", {"A": "n", "B": "m", "Y": "slow"})],
              library, ["slow"])
    whole, part = e.paths.by_delay(0, 0.01)
    assert (whole.start.name, whole.missing, part.start.name, part.missing) == ("b", 0, "a", 1)


def test_beyond_the_tables(build, library):
    cells = [("INV", {"A": "a", "Y": "n"}), *(("NAND2", {"A": "n", "B": "1", "Y": f"x{i}"}) for i in range(8)),
             ("INV", {"A": "n", "Y": "fast"})]
    p, = build(cells, library, ["fast"]).paths.by_delay(0, 0.01)
    assert p.steps[0].outside and p.steps[0].fanout == 9 and p.steps[0].load == pytest.approx(0.017)
    assert p.outside == 2                                # the slew that it makes is beyond the next table


def test_buffers_for_large_loads(build, tmp_path):
    slow, fast = '"10, 510", "10, 510"', '"1, 2", "3, 4"'                # the inverter takes 0.5 ns for each fF
    tables = "".join(f'cell_{e} (both) {{ values ({fast}); }} {e}_transition (scalar) {{ values ("4"); }}'
                     for e in ("rise", "fall"))
    text = LIB.read_text().replace('function : "A";', f"""function : "A";
      timing () {{ related_pin : "A"; timing_sense : positive_unate; {tables} }}""")
    text = text.replace('cell_rise (both) { values ("1, 2", "3, 4"); } rise_transition (load) { values ("1, 11"); }',
                        f'cell_rise (both) {{ values ({slow}); }} rise_transition (scalar) {{ values ("4"); }}', 1)
    (tmp_path / "a.lib").write_text(text)
    library = liberty.load([tmp_path / "a.lib"])

    def path(pins):
        cells = [("INV", {"A": "a", "Y": "n"}), *(("DFF", {"CK": "c", "D": "n", "Q": f"q{i}"}) for i in range(pins))]
        e = build(cells, library, ["y"])
        return [max(e.paths.by_delay(0, 0, b), key=lambda p: p.delay).steps[0] for b in (None, library.buffer)]
    without, few = path(8)
    assert without == few and not few.buffers                            # as many as a buffer may drive itself
    without, one = path(64)
    assert without.edge == one.edge == "rise" and without.load == one.load == pytest.approx(0.192)
    assert without.delay == pytest.approx(0.1 + 192 * 0.5) and without.outside
    # The cell drives 8 buffers (1 fF each), and each of these 8 registers (3 fF each) with a slew of 40 ps.
    assert one.buffers == 1 and one.delay == pytest.approx(0.1 + 8 * 0.5 + 0.018 + 0.024) and one.outside
    assert path(65)[1].buffers == 2


def test_without_a_library(build):
    e = build([("$_NOT_", {"A": "a", "Y": "n"}), ("$_NAND_", {"A": "n", "B": "b", "Y": "fast"}),
               ("$_NOT_", {"A": "c", "Y": "slow"})], outputs=["fast", "slow"], names=["n"])
    first, second = e.paths.by_cells()
    assert [(s.kind, s.pin, s.out, s.fanout) for s in first.steps] == [("$_NOT_", "A", "Y", 1), ("$_NAND_", "A", "Y", 1)]
    assert first.steps[0].signal.name == "n" and first.delay is None and len(second.steps) == 1
    assert all(p.missing for p in e.paths.by_delay(0.05, 0.001))         # never as if it were known


def test_registers_loops_and_constants(build, library):
    e = build([("DFF", {"CK": "c", "D": "slow", "Q": "q"}), *chain("INV", 2, "q", "slow"),
               ("NAND2", {"A": "y", "B": "l", "Y": "y"}), ("INV", {"A": "y", "Y": "l"}),
               ("INV", {"A": "0", "Y": "fast"})], library, names=["q"])
    assert e.depth is None and e.paths.looped == 2
    slow = next(p for p in e.paths.by_delay(0, 0.01) if p.end.name == "slow")
    assert (slow.start.name, slow.start.kind) == ("q", "register") and slow.steps[-1].fanout == 2
    assert slow.steps[-1].load == pytest.approx(0.013)                   # the register's pin and the port
    assert not any(p.end.name == "y" for p in e.paths.by_cells() + e.paths.by_delay(0, 0))
    assert not any(p.end.name == "fast" for p in e.paths.by_delay(0, 0))         # it never changes


def test_one_for_each_signal(tmp_path):
    (tmp_path / "t.sv").write_text("module t(input logic [2:0] a, output logic [2:0] y);\nendmodule\n")
    design = model.load([str(tmp_path)])
    cells = {str(i): {"type": "$_NOT_", "parameters": {}, "attributes": {}, "port_directions": {"A": "input", "Y": "output"},
                      "connections": {"A": [2 + i], "Y": [5 + i]}} for i in range(3)}
    e = estimate.read({"ports": {"a": {"direction": "input", "bits": [2, 3, 4]}, "y": {"direction": "output", "bits": [5, 6, 7]}},
                       "cells": cells, "netnames": {"a": {"bits": [2, 3, 4]}, "y": {"bits": [5, 6, 7]}}},
                      design.tops[0], SourceIndex(design))
    p, = e.paths.by_cells()
    assert p.others == 2 and p.end.name.startswith("y[")


# ---- the window

@needs_yosys
def test_the_tab(window, library):
    view = window.path_view
    window.open([str(SOC)])
    e = result(window, "soc_top.u_cpu")
    window.estimate_view.paths.click()
    assert view.isVisible() and view.list.topLevelItemCount() == len(e.paths.by_cells()) > 3
    first = view.list.topLevelItem(0)
    assert first.text(2) == str(e.depth) and view.list.isColumnHidden(1) and view.slew.isHidden()
    assert not view.rank.model().item(1).isEnabled()                     # simple gates have no delays
    assert len(view.diagram.boxes) == e.depth + 2
    view.list.itemClicked.emit(first, 0)
    assert e.end.module.path.startswith(window.here.path) and e.end.name in window.info.text()
    assert (window.source.file, window.source.editor.textCursor().blockNumber() + 1) == e.end.where
    gate = next(b.box for b in view.diagram.boxes if b.box.kind == "gate")
    view.diagram.box_clicked.emit(gate)
    assert "drives" in window.info.text()

    window.use_library([str(LIB)])
    assert view.estimate is None and not view.list.topLevelItemCount()
    wait(window)
    assert not window.told and view.rank.model().item(1).isEnabled()
    view.rank.setCurrentIndex(1)
    assert not view.slew.isHidden() and view.slew.value() == pytest.approx(50) and view.load.value() == pytest.approx(4)
    rows = [view.list.topLevelItem(i) for i in range(view.list.topLevelItemCount())]
    numbered = [r for r in rows if r.text(0)]
    assert rows[:len(numbered)] == numbered and all("incomplete" in r.text(5) for r in rows[len(numbered):])
    assert len(numbered) < len(rows) and rows[-1].text(1).startswith("more than ")       # NOR2 has no delays here
    assert "Usually higher than after real synthesis" in view.about.text()
    before = [r.text(1) for r in rows]
    view.load.setValue(9)
    assert [view.list.topLevelItem(i).text(1) for i in range(len(before))] != before

    window.use_library([])
    wait(window)
    assert view.rank.currentIndex() == 0 and view.list.isColumnHidden(1) and view.list.topLevelItemCount()
    window.reload()
    assert view.estimate is None and not view.list.topLevelItemCount()
    assert not window.told


@needs_yosys
def test_the_first_is_the_deepest_path_of_the_estimate(window):
    window.open([str(SOC)])
    for path in ("soc_top.u_cpu", "soc_top"):
        e = result(window, path)
        p = e.paths.by_cells()[0]
        assert (len(p.steps), p.start.name, p.end.name, p.end.where) == (e.depth, e.start.name, e.end.name, e.end.where)
        assert all(a.total <= b.total for a, b in zip(p.steps, p.steps[1:]))
        assert os.path.isfile(p.end.where[0])

"""FST files against the VCD file of the same simulation, data/mix.sv."""
import os
import shutil
import struct
from pathlib import Path

import pytest

import fst
import model
import sv_viewer
import waves

DATA = Path(__file__).parent / "data"
ICARUS = ["mix_zlib.fst", "mix_fastlz.fst", "mix_whole.fst"]


def everything(dump):
    return {f"{s.path}.{name}": (bits, wave) for s in dump.root.walk()
            for name, parts in s.vars.items() for bits, wave in parts.items()}


def history(wave, start=0):
    """[(time, bits)] without repeats."""
    found = []
    i = wave.first()
    while i is not None:
        if wave.time(i) >= start and (not found or found[-1][1] != wave.bits(i)):
            found.append((wave.time(i), wave.bits(i)))
        i = wave.next(i)
    return found


@pytest.fixture(scope="module")
def vcd():
    return waves.load(DATA / "mix.vcd")


@pytest.mark.parametrize("name", ICARUS)
def test_same_as_vcd(vcd, name):
    dump = waves.load(DATA / name)
    assert (dump.scale, dump.start, dump.end) == (vcd.scale, vcd.start, vcd.end)
    want, got = everything(vcd), everything(dump)
    assert want.keys() == got.keys() and len(got) > 20
    for path, (bits, wave) in want.items():
        other = got[path][1]
        assert got[path][0] == bits and other.real == wave.real
        assert wave.real or other.width == wave.width
        a, b = history(wave), history(other)
        if wave.real:                            # written with other digits
            a, b = ([(t, str(float(v))) for t, v in x] for x in (a, b))
        assert a == b, path
    assert not dump.problem


def test_verilator(vcd):
    dump = waves.load(DATA / "mix_lz4.fst")
    want, got = everything(vcd), everything(dump)
    found = [p for p in want if p in got and p.rpartition(".")[2] in ("clk", "d", "q", "wide", "lfsr")]
    assert len(found) >= 8
    for path in found:                           # it has no X, and does not pause
        a = [c for c in history(want[path][1], 300) if c[0] < 12000]
        assert a == [c for c in history(got[path][1], 300) if c[0] < 12000] and len(a) > 100, path


def test_values_are_read_when_needed(monkeypatch):
    read = []
    real = fst._Changes.__init__
    monkeypatch.setattr(fst._Changes, "__init__", lambda *a: read.append(1) or real(*a))
    design = model.load([DATA / "mix.sv"])
    link = waves.Link(waves.load(DATA / "mix_zlib.fst"), design)
    body = design.tops[0].symbol.body
    signals = [link.signal(body.lookupName(n)) for n in ("q", "d", "wide", "level")]
    assert all(signals) and not read
    assert signals[0].wave._wave.bits(signals[0].wave._wave.index(9000))
    assert len(read) == 1                        # one block, once
    states = link.signals(body.lookupName("u.state"))
    assert states[0].text(100) in ("IDLE", "RUN", "DONE")


def test_unknown_during_a_pause():
    dump = waves.load(DATA / "mix_zlib.fst")
    wave = dump.root.scopes["mix"].vars["lfsr"][(31, 0)]
    assert "x" not in wave.bits(wave.index(12100)) and wave.bits(wave.index(12500)) == "x" * 32
    assert "x" not in wave.bits(wave.index(14000))
    size = dump.root.scopes["mix"].vars["SIZE"][None]
    assert history(size) == [(0, format(5, "032b"))]


def number(value):
    """As in the file: 7 bits a byte."""
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes(out) + bytes([value])


@pytest.mark.parametrize("steps", [
    [1] * 1000, [0] + [5] * 600, [100] * 700, [40] * 300 + [900] + [40] * 300, [300, 1, 1], [0],
    [2, 0, 0, 3, 0, 1], [70000] * 520], ids=str)
def test_every_form_of_changes(steps):
    """Sums that are added up when needed, against the plain list."""
    times = fst._times(b"".join(map(number, steps)))
    sums = [sum(steps[:i + 1]) for i in range(len(steps))]
    assert list(times.all()) == sums == [times.at(i) for i in range(len(steps))]
    for t in {0, 1, 299, 300, sums[-1] - 1, sums[-1], sums[-1] + 9, *sums[250:260]}:
        assert times.find(t) == sum(s <= t for s in sums) - 1
    # One bit, twelve bits, twelve bits with an X, and a real; the last one at a time counts.
    kept = [i for i in range(len(steps)) if i + 1 == len(steps) or steps[i + 1]]
    for size, form in ((1, lambda i: (number(steps[i] << 2 | (i & 1) << 1), b"01"[i & 1:][:1])),
                       (12, lambda i: (number(steps[i] << 1) + (i << 4).to_bytes(2, "big"),
                                       b"%s" % format(i, "b").encode())),
                       (12, lambda i: (number(steps[i] << 1 | 1) + b"x%011d" % (i % 2),
                                       b"x%011d" % (i % 2))),
                       (0, lambda i: (number(steps[i] << 1 | 1) + struct.pack("<d", i / 4),
                                      b"%.16g" % (i / 4)))):
        made = [form(i) for i in range(len(steps))]
        found = fst._Changes(b"".join(m[0] for m in made), fst._Kind(size, "<"))
        assert found.count == len(kept)
        assert [(found.steps.at(j), found.raw(j)) for j in range(found.count)] == [
            (sums[i], made[i][1]) for i in kept]
        assert found.unknown == (made[0][1][:1] == b"x")


@pytest.mark.parametrize("kept", [1, fst.MAX_KEPT])
def test_moving_through_blocks(kept, monkeypatch):
    monkeypatch.setattr(fst, "MAX_KEPT", kept)   # 1: nothing stays, everything is read again
    monkeypatch.setattr(fst._File, "_read_pauses", lambda *a: None)
    dump, checked = waves.load(DATA / "mix_zlib.fst"), 0
    signals = [w for d in (dump, waves.load(DATA / "mix_lz4.fst")) for _, w in everything(d).values()]
    for wave in signals:
        times, values = wave.history()
        assert list(times) == sorted(set(times))
        i, at = wave.first(), []
        while i is not None:
            at.append(i)
            i = wave.next(i)
        assert [wave.time(i) for i in at] == list(times) and [wave.raw(i) for i in at] == values
        assert [wave.prev(i) for i in at] == [-1] + at[:-1] and at == sorted(at)
        for j in range(0, len(at), 7):
            assert wave.index(times[j]) == at[j] and wave.index(times[j] - 1) == ([-1] + at)[j]
            assert wave.after(times[j]) == (list(times) + [None])[j + 1]
            assert wave.before(times[j]) == ([None] + list(times))[j]
            checked += 1
        assert [len(b) for b in [wave.run(k)[i:j + 1] for k, i, j in wave.runs(at[0], at[-1])]]
        assert sum(j + 1 - i for _, i, j in wave.runs(at[0], at[-1])) == len(at)
    part = everything(dump)["mix.part"][1]
    assert checked > 200 and len(part._firsts) == 3
    assert everything(waves.load(DATA / "mix_lz4.fst"))["mix.clk"][1].unknown_near(9000) is None
    simple = waves.Wave(16)
    simple.times, simple.values = part.history()
    assert [part.unknown_near(t) for t in range(0, 16000, 331)] == [
        simple.unknown_near(t) for t in range(0, 16000, 331)]


def test_drawing_when_zoomed_out(app, monkeypatch):
    """What is drawn covers the same time, whether blocks are looked into or not."""
    monkeypatch.setattr(fst._File, "_read_pauses", lambda *a: None)          # they are read whole
    w = sv_viewer.Window()
    w.resize(1200, 800)
    w.show()
    assert w.open([str(DATA / "mix.sv")]) and w.open_waves(str(DATA / "mix_zlib.fst"))
    body = w.design.tops[0].symbol.body
    w._add_waves([body.lookupName(n) for n in ("clk", "wide", "rare", "never", "lfsr", "level")])
    c = w.waves.canvas
    for row in c.rows[-2:]:
        c.set_curve(row, True)
    c.fit()

    def pieces(row):
        return list(c._pieces(row.signal.wave, c.viewport().width()))
    exact = {r.path: pieces(r) for r in c.rows if r.signal}
    monkeypatch.setattr(fst.LazyWave, "_busy", lambda self, k, pixels: k % 2 == 1 and self._has(k))
    for row in c.rows:
        if row.signal and exact[row.path]:
            rough = pieces(row)
            assert any(b >= fst.LazyWave.BLOCK + fst.LazyWave.START for _, _, _, b in rough) \
                == any(row.signal.wave._has(k) for k in (1,))
            assert rough[0][0] == exact[row.path][0][0] and rough[-1][1] >= exact[row.path][-1][1] - 3
            joints = [(row.path, a, b) for a, b in zip(rough, rough[1:]) if not -0.01 <= a[1] - b[0] <= 3]
            assert not joints
    c.grab()
    w.close()


def test_a_name_ending_in_vcd(tmp_path):
    # vvp -fst writes FST whatever $dumpfile says.
    shutil.copy(DATA / "mix_zlib.fst", tmp_path / "mix.vcd")
    assert waves.load(tmp_path / "mix.vcd").end == 16000


def test_a_simulation_that_has_not_finished(tmp_path, vcd):
    data = (DATA / "mix_zlib.fst").read_bytes()
    blocks, at = [], 0
    while at < len(data):
        end = at + 1 + int.from_bytes(data[at + 1:at + 9], "big")
        blocks.append((data[at], at, end))
        at = end
    f = tmp_path / "cut.fst"
    second = [b for b in blocks if b[0] == fst.VALUES_ALIAS2][1]
    f.write_bytes(data[:second[2] + 100])        # in the middle of the third
    with pytest.raises(ValueError, match="may not have finished"):
        waves.load(f)
    names = next(data[a + 9:b] for kind, a, b in blocks if kind == fst.HIERARCHY)
    (tmp_path / "cut.fst.hier").write_bytes(fst._File._names(fst.HIERARCHY, names))
    dump = waves.load(f)
    assert 6000 < dump.end < 12000
    f.write_bytes(data[:second[2] + 500])        # it goes on
    want, got = everything(vcd), everything(dump)
    for path in ("mix.d", "mix.u.q", "mix.clk", "mix.level"):
        a, b = ([c[0] for c in history(x[path][1]) if c[0] <= dump.end] for x in (want, got))
        assert a == b and len(a) > 50
    assert not dump.problem


def test_a_file_that_changes_or_goes(tmp_path):
    f = tmp_path / "a.fst"
    shutil.copy(DATA / "mix_zlib.fst", f)
    dump, told = waves.load(f), []
    dump.on_problem = told.append
    mix = dump.root.scopes["mix"].vars
    before = list(mix["d"][(7, 0)].history()[0])
    f.write_bytes(b"\0" * 5000)
    assert list(mix["d"][(7, 0)].history()[0]) == before          # already read
    assert mix["q"][(7, 0)].index(100) == -1 and mix["wide"][(99, 0)].near(5) is None
    assert told == [dump.problem] and "has changed" in told[0]
    shutil.copy(DATA / "mix_zlib.fst", f)
    dump = waves.load(f)
    os.remove(f)                                 # the open file stays readable
    assert list(dump.root.scopes["mix"].vars["d"][(7, 0)].history()[0]) == before and not dump.problem


def test_damaged_files(tmp_path):
    """Every bad byte gives an error that is reported, never another exception."""
    data, f = (DATA / "mix_zlib.fst").read_bytes(), tmp_path / "bad.fst"
    found = 0
    for at in range(9, len(data), 97):
        f.write_bytes(data[:at] + bytes([data[at] ^ 0x5A]) + data[at + 1:])
        try:
            dump = waves.load(f)
        except ValueError as e:
            assert "bad.fst" in str(e)
            found += 1
            continue
        for _, wave in everything(dump).values():
            wave.history()
            wave.near(9000)
        found += bool(dump.problem)
    assert found > 20
    assert waves.load(DATA / "mix_zlib.fst", lambda part: False) is None
    assert waves.load(DATA / "mix_whole.fst", lambda part: False) is None


def test_unpacking():
    lz4 = b"\x4aabcd\x04\x00" + b"\xf0\x01" + b"0123456789ABCDEF"
    assert fst.unpack_lz4(lz4, 34) == (b"abcd" * 5)[:18] + b"0123456789ABCDEF"
    # Three characters, then 3 + 7 + 2 from 3 back; and the second version, with a longer count.
    assert fst.unpack_fastlz(b"\x02abc\xe0\x03\x02", 15) == b"abc" * 5
    assert fst.unpack_fastlz(b"\x22abc\xe0\xff\x03\x02", 3 + 9 + 255 + 3) == b"abc" * 90
    for unpack, data in ((fst.unpack_lz4, b"\x10a\x09\x00"), (fst.unpack_fastlz, b"\x00a\x20\x09"),
                         (fst.unpack_lz4, b"\x10a")):
        with pytest.raises(ValueError):
            unpack(data, 5)


def test_places_of_the_changes():
    # Lengths 4 and 6 at 1 and 5, two signals without changes, and copies of signals 0 and 3.
    new = bytes([1 << 1 | 1, 2 << 1, 4 << 1 | 1, 0x7F, 0x01, 0x79])
    places, lengths = fst._chain(new, fst.VALUES_ALIAS2, 7, 11)
    assert list(places) == [1, 0, 0, 5, 1, 1, 5] and list(lengths) == [4, 0, 0, 6, 4, 4, 6]
    old = bytes([1 << 1 | 1, 2 << 1, 4 << 1 | 1, 0, 1, 0, 1, 0, 4])
    assert [list(x) for x in fst._chain(old, fst.VALUES_ALIAS, 7, 11)] == [list(places), list(lengths)]


def test_in_the_window(app, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(sv_viewer.QMessageBox, "warning", lambda *a: shown.append(a[2]))
    f = tmp_path / "mix.fst"
    shutil.copy(DATA / "mix_zlib.fst", f)
    w = sv_viewer.Window()
    w.show()
    assert w.open([str(DATA / "mix.sv")]) and w.open_waves(str(f))
    body = w.design.tops[0].symbol.body
    w._add_waves([body.lookupName(n) for n in ("d", "q")])
    c = w.waves.canvas
    c.set_cursor(5000)
    w.grab()
    assert c.rows[0].signal.wave.near(5000) and not shown
    w.trace_back("q", body.lookupName("q"))
    assert w.flow_view.flow.root.name == "mix.q"
    f.write_bytes(b"\0" * 5000)                  # a new simulation starts
    w._add_waves([body.lookupName("part")])
    w.grab()
    app.processEvents()
    assert len(shown) == 1 and "has changed" in shown[0]
    shutil.copy(DATA / "mix_fastlz.fst", f)
    w.reload()
    w.grab()
    app.processEvents()
    assert len(shown) == 1 and c.rows[-1].signal.wave.near(5000)
    w.close()

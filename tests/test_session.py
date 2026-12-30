import json
import os
import shutil
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QLineEdit, QMessageBox

import bajic
import message_view
import model
import session
import session_view
import theme
import tracing
import waves
from test_waves import RTL, VCD


# ------------------------------------------------------------------ the file

LEAST = {"design": {"paths": ["rtl/"]}}


def saved(path, **contents):
    path.write_text(json.dumps({"bajic session": 1, **LEAST, **contents}))
    return path


def test_paths_move_with_the_file(tmp_path):
    (tmp_path / "a" / "rtl").mkdir(parents=True)
    there = tmp_path / "a" / "work" / "x.bajic"
    there.parent.mkdir()
    session.write(there, {"design": {"paths": [str(tmp_path / "a" / "rtl")]}})
    assert str(tmp_path) not in there.read_text()
    assert json.loads(there.read_text())["design"]["paths"] == ["../rtl/"]
    shutil.move(tmp_path / "a", tmp_path / "b")
    found, = session.read(tmp_path / "b" / "work" / "x.bajic")["design"]["paths"]
    assert found.endswith("/b/rtl/") and os.path.isdir(found)


def test_a_link_stays_one(tmp_path):
    (tmp_path / "run1.fst").write_text("")
    (tmp_path / "latest.fst").symlink_to("run1.fst")
    assert session.full(tmp_path / "latest.fst").endswith("/latest.fst")


def test_what_a_file_lacks_gets_its_usual_value(tmp_path):
    found = session.read(saved(tmp_path / "x.bajic"))
    assert found["view"]["clocks"] is True and found["recording"] is None and found["waves"]["signals"] == []


@pytest.mark.parametrize("text, why", [
    ("{", "damaged"), ("[]", "not a session"), ("{}", "not a session"), ("\xff", "damaged"), ("[" * 100000, "damaged"),
    ('{"bajic session": 2}', "newer"), ('{"bajic session": 1}', "names no design"),
    ('{"bajic session": true}', "not a session"),
    ('{"bajic session": 1, "design": {"paths": ["r"]}, "waves": {"cursors": ["1"]}}', "waves: cursors"),
    ('{"bajic session": 1, "design": {"paths": ["r"]}, "waves": {"view": {"start": NaN}}}', "view: start"),
    ('{"bajic session": 1, "design": {"paths": ["r"]}, "view": {"clocks": 1}}', "view: clocks"),
    ('{"bajic session": 1, "design": {"paths": [""]}}', "design: paths"),
    ('{"bajic session": 1, "design": 5}', "design")])
def test_unusable_files(tmp_path, text, why):
    (tmp_path / "x.bajic").write_bytes(text.encode("latin-1"))
    with pytest.raises(session.SessionError, match=why):
        session.read(tmp_path / "x.bajic")


def test_failed_save_keeps_the_old_file(tmp_path, monkeypatch):
    path = saved(tmp_path / "x.bajic")
    before = path.read_text()

    def full_disk(*_):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "replace", full_disk)
    with pytest.raises(OSError):
        session.write(path, LEAST)
    assert path.read_text() == before and os.listdir(tmp_path) == ["x.bajic"]


# ------------------------------------------------------------------ the window

@pytest.fixture
def files(tmp_path):
    (tmp_path / "p" / "rtl").mkdir(parents=True)
    (tmp_path / "p" / "rtl" / "t.sv").write_text(RTL)
    (tmp_path / "p" / "t.vcd").write_text(VCD)
    return tmp_path / "p"


@pytest.fixture
def told(monkeypatch):
    """The message boxes, which nobody closes here."""
    out = []
    for kind in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, kind, lambda _, title, text: out.append(f"{title}: {text}"))
    return out


def symbol(w, path):
    module = w._parent_of(path)
    return w.index.signals(module, path[len(module.path) + 1:])[0]


@pytest.fixture
def busy(app, files, told):
    """A window with a bit of everything."""
    w = bajic.Window(["WIDE=1"], [str(files / "rtl")])
    w.show()
    assert w.open([str(files / "rtl")]) and w.open_waves(str(files / "t.vcd"))
    w._add_waves([symbol(w, "top.a.err"), symbol(w, "top.mid")])
    rows = {r.path: r for r in w.waves.rows}
    w.waves.canvas.set_radix(rows["top.a.err"], waves.SIGNED)
    w.waves.canvas.set_curve(rows["top.mid"], True)
    w.waves.rows.reverse()
    w.waves.canvas.set_cursor(5)
    w.waves.canvas.select_cursor(2)
    w.trace("mid", [symbol(w, "top.mid")], tracing.LOADS)
    w.trace_active("q", symbol(w, "top.q"))
    w.trace_back("mid", symbol(w, "top.mid"))
    w.waves.canvas.set_cursor(15)
    w.waves.canvas.zoom(4)
    w.arrays.setChecked(True)
    line = next(i for i, t in enumerate(RTL.splitlines(), 1) if "leaf a" in t)
    w.show_hit(tracing.Hit(w.design.find("top"), "", "top.mid", (w.source.file, line), ""))
    w.domains_action.setChecked(True)
    w.clock_view.only.setChecked(True)
    w.nav.hide()
    w.sessions.note.setText("look at q")
    app.processEvents()
    return w


def look(w):
    """What a session is to bring back."""
    c = w.waves.canvas
    return {
        "here": w.here and w.here.path, "options": (w.defines, w.incdirs),
        "rows": [(r.path, r.base, r.radix, r.curve, r.signal is not None, c.value(r)) for r in c.rows],
        "waves": (c.cursors, c.active, c.start, c.per, c.current and c.current.path, c.names),
        "lit": sorted(x.net.name for x in w.diagram.wires if x.lit),
        "values": sorted((x.net.name, x.value) for x in w.diagram.wires),
        "source": (w.source.file, w.source.editor.textCursor().blockNumber(), w.source.module.path),
        "traces": [(t.title, t.value, t.time, t.note, [tuple(d) for d in t.details], [
            (h.module.path, h.kind, h.signal, h.where, h.text, h.box, h.code) for h in [t.signal, *t.hits]])
            for t in w.traces.kept()],
        "boxes": sorted(i.box.name for i in w.diagram.boxes),
        "colours": (w.domains_action.isChecked(), w.lint_action.isChecked(), w.activity_action.isChecked()),
        "view": (w.clocks.isChecked(), w.arrays.isChecked(), w.clock_view.only.isChecked(), w.nav.isHidden(),
                 w.messages.isHidden(), w.waves in w.messages.away),
        "note": w.sessions.note.text()}


def again(app, path, recording=None):
    w = bajic.Window()
    w.show()
    assert w.sessions.open(str(path), recording)
    app.processEvents()
    return w


def test_everything_comes_back(app, files, busy, told):
    before = look(busy)
    assert len(before["traces"]) == 3 and before["lit"] == ["mid"] and before["rows"][0][3]
    assert busy.sessions.save_to(str(files / "s.bajic"))
    after = look(again(app, files / "s.bajic"))
    before["options"] = (["WIDE=1"], [session.full(files / "rtl") + "/"])
    assert after == before
    assert not told
    data = json.loads((files / "s.bajic").read_text())
    data.pop("log")                              # says what was opened
    assert str(files) not in json.dumps(data)


def test_saving_again_changes_nothing(app, files, busy):
    busy.sessions.save_to(str(files / "s.bajic"))
    first = json.loads((files / "s.bajic").read_text())
    w = again(app, files / "s.bajic")
    assert w.sessions.save()
    second = json.loads((files / "s.bajic").read_text())
    for data in (first, second):                 # the style can round the sizes
        data["view"].pop("sizes")
    log = first.pop("log")
    assert second.pop("log")[:len(log)] == log   # what was done since then is below it
    assert second == first


def console(w):
    return w.messages.console.toPlainText().replace("\xa0", " ").splitlines()


def test_log_comes_back(app, files, busy):
    busy.messages.log("Two\nlines <b>", ["detail  a"], error=True)
    busy.sessions.save_to(str(files / "s.bajic"))
    before = console(busy)[:-1]                  # without "Saved"
    assert any(line.endswith("  Two") for line in before)
    w = bajic.Window()
    w.messages.log("of the design before")
    assert w.sessions.open(str(files / "s.bajic"))
    after = console(w)
    assert after[:len(before)] == before
    assert "of the design before" not in "".join(after) and after[-1].endswith("Opened s.bajic")
    assert [e.error for e in w.messages.entries if e.text.startswith("Two")] == [True]


def test_log_of_another_day_has_its_date(app, files):
    entry = {"time": "2020-02-03T04:05:06", "text": "old", "details": [], "error": False}
    log = [entry, {**entry, "text": "older"}, {**entry, "time": "soon", "text": "no time"}]
    w = again(app, saved(files / "s.bajic", log=log))
    lines = console(w)
    assert lines[:3] == ["2020-02-03", "04:05:06  old", "04:05:06  older"]
    assert lines[3] == str(date.today()) and "no time" not in "".join(lines)


def test_cleared_log_is_not_saved(app, files, busy):
    busy.messages.setCurrentWidget(busy.messages.console)
    busy.messages._clear()
    assert busy.sessions.contents()["log"] == [] and console(busy) == []


def test_long_log_keeps_the_newest(app, busy, monkeypatch):
    monkeypatch.setattr(message_view, "LINES", 10)
    for i in range(8):
        busy.messages.log(f"entry {i}", ["a", "b"])
    assert [e.text for e in busy.messages.entries] == ["entry 5", "entry 6", "entry 7"]


def test_log_does_not_name_the_home_folder(app, busy, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: Path("/Users/ann"))
    busy.messages.log("Open /Users/ann/p /Users/anna/q", ["/Users/ann"])
    last = busy.sessions.contents()["log"][-1]
    assert (last["text"], last["details"]) == ("Open ~/p /Users/anna/q", ["~"])


def test_waves_window_activity_and_plain_view(app, files, busy):
    busy.nav.show()
    busy.activity_view.part.setChecked(True)
    busy.waves.canvas.select_cursor(1)
    busy.activity_action.setChecked(True)
    busy._move_waves()
    busy.messages.hide()
    busy.sessions.save_to(str(files / "s.bajic"))
    w = again(app, files / "s.bajic")
    assert w.waves in w.messages.away and w.messages.isHidden() and not w.nav.isHidden()
    assert w.activity_action.isChecked() and w.activity.start == 5 and w.activity.end == 15
    w._move_waves()
    w.messages.setCurrentWidget(w.flow_view)
    w.show_plain()
    w.sessions.save()
    other = again(app, files / "s.bajic")
    assert other.waves not in other.messages.away and other.messages.currentWidget() is other.traces
    assert other.diagram.legend.isHidden()


def test_hidden_parts_have_room_later(app, files, busy):
    busy.sessions.save_to(str(files / "s.bajic"))
    w = again(app, files / "s.bajic")
    w.nav.show()
    app.processEvents()
    assert w.splitters[0][0].sizes()[0] > 100


def test_source_that_changed(app, files, busy, told):
    busy.sessions.save_to(str(files / "s.bajic"))
    text = RTL.replace("  logic [7:0] mid;", "  // new\n  // lines\n  logic [7:0] mid;").replace("err;", "error;")
    (files / "rtl" / "t.sv").write_text(text)
    w = again(app, files / "s.bajic")
    assert w.source.editor.textCursor().block().text() == "  leaf a (.clk, .d, .q(mid));"
    assert len(told) == 1 and "Not in the recording: top.a.err" in told[0]
    kept = w.traces.kept()
    assert all(text.splitlines()[h.where[1] - 1].strip() == h.text for t in kept for h in t.hits)


def test_module_and_places_that_are_gone(app, files, busy, told):
    busy.go(busy.design.find("top"))
    busy.sessions.save_to(str(files / "s.bajic"))
    data = json.loads((files / "s.bajic").read_text())
    data["place"]["module"] = "top.old.deep"
    data["traces"][0]["hits"][0]["module"] = "top.old"
    (files / "s.bajic").write_text(json.dumps(data))
    w = again(app, files / "s.bajic")
    assert w.here.path == "top"
    assert "top.old.deep is no longer in the design" in told[0] and "1 place in the list" in told[0]
    w.sessions.save()                            # and they are not forgotten
    assert json.loads((files / "s.bajic").read_text())["traces"] == data["traces"]


def test_recording_that_changed(app, files, busy, told):
    busy.sessions.save_to(str(files / "s.bajic"))
    (files / "t.vcd").write_text(VCD.replace("#15\n1!\nb0 \"\nb11111111 \"\n#40\n", "#12\n"))
    w = again(app, files / "s.bajic")
    assert w.waves.canvas.cursors == [5, None, 12] and w.waves.canvas.active == 2
    assert "Cursor 3 is at its end" in told[0] and "t.vcd has changed" in w.info.text()


def test_another_time_unit_and_recording(app, files, busy, told):
    busy.sessions.save_to(str(files / "s.bajic"))
    fine = VCD.replace("$timescale 10 ns", "$timescale 1 ns")
    for time in (40, 15, 10, 5):
        fine = fine.replace(f"#{time}\n", f"#{time}0\n")
    (files / "new.vcd").write_text(fine)
    w = again(app, files / "s.bajic", str(files / "new.vcd"))
    assert w.dump.path == str(files / "new.vcd") and w.waves.canvas.cursors == [50, None, 150]
    assert w.waves.canvas.start == pytest.approx(busy.waves.canvas.start * 10)
    assert not told and "changed" not in w.info.text()


def answer(monkeypatch, *answers):
    left = list(answers)
    monkeypatch.setattr(session_view.Sessions, "_ask", lambda self, file: left.pop(0))
    return left


def test_files_that_moved_are_asked_for_once(app, files, busy, told, monkeypatch, tmp_path):
    busy.sessions.save_to(str(tmp_path / "s.bajic"))
    before = look(busy)["traces"]
    shutil.move(files, tmp_path / "q")
    left = answer(monkeypatch, session_view._HERE)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path / "q" / "rtl"))
    w = again(app, tmp_path / "s.bajic")
    assert not left and not told                 # the recording was found beside it
    assert w.dump.path == session.full(tmp_path / "q" / "t.vcd")
    assert len(w.traces.kept()) == len(before) and w.traces.gone() == 0
    assert w.source.file.endswith("/q/rtl/t.sv")


def test_going_on_without_the_recording(app, files, busy, told, monkeypatch):
    busy.sessions.save_to(str(files / "s.bajic"))
    first = json.loads((files / "s.bajic").read_text())
    (files / "t.vcd").rename(files / "away.vcd")
    answer(monkeypatch, session_view._WITHOUT)
    w = again(app, files / "s.bajic")
    assert w.dump is None and "t.vcd was left out" in told[0]
    w.sessions.save()                            # does not lose the signals
    second = json.loads((files / "s.bajic").read_text())
    assert (second["waves"], second["recording"]) == (first["waves"], first["recording"])
    w.open_waves(str(files / "away.vcd"))        # and they come back
    assert look(w)["rows"] == look(busy)["rows"] and w.waves.canvas.cursors == [5, None, 15]
    w.close_waves()
    assert w.sessions.contents()["recording"] is None


def test_nothing_changes_if_it_cannot_be_opened(app, files, busy, told, monkeypatch, tmp_path):
    before, log = look(busy), console(busy)
    (tmp_path / "bad.bajic").write_text("{")
    assert not busy.sessions.open(str(tmp_path / "bad.bajic"))
    gone = saved(tmp_path / "gone.bajic")
    answer(monkeypatch, None, session_view._WITHOUT)
    assert not busy.sessions.open(str(gone))     # cancelled
    assert not busy.sessions.open(str(gone))     # nothing is left of it
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "x.sv").write_text("// nothing\n")
    assert not busy.sessions.open(str(gone))
    assert look(busy) == before and len(told) == 3 and console(busy)[:len(log)] == log


def test_schematic_opens_as_the_block_diagram(app, files, busy):
    leaf = busy.design.find("top.a")
    busy.schematic = bajic.Schematic(leaf, None)
    busy.here = leaf
    busy.sessions.save_to(str(files / "s.bajic"))
    w = again(app, files / "s.bajic")
    assert w.here.path == "top" and w.schematic is None
    assert [i.box.name for i in w.diagram.boxes if i.selected] == ["a"]


def test_library(app, files, busy, monkeypatch):
    used = []
    monkeypatch.setattr(bajic.liberty, "load", lambda paths: used.append(paths) or "library")
    (files / "x.lib").write_text("")
    busy.use_library([str(files / "x.lib")])
    busy.sessions.save_to(str(files / "s.bajic"))
    w = again(app, files / "s.bajic")
    assert w.library == "library" and used[1] == [session.full(files / "x.lib")]
    saved(files / "plain.bajic")
    assert w.sessions.open(str(files / "plain.bajic")) and w.library is None and w.dump is None


def test_another_design_is_another_session(app, files, busy, tmp_path):
    busy.sessions.save_to(str(files / "s.bajic"))
    assert busy.windowTitle() == "Bajic: rtl – s.bajic" and not busy.sessions.bar.isHidden()
    w = again(app, files / "s.bajic")
    assert w.defines == ["WIDE=1"]
    w.open([str(files / "rtl")])
    assert w.sessions.path is None and w.sessions.bar.isHidden() and w.windowTitle() == "Bajic: rtl"
    assert w.defines == () and w.sessions.note.text() == ""


def test_note_that_is_not_saved(app, files, busy, monkeypatch):
    s = busy.sessions
    s.save_to(str(files / "s.bajic"))
    s.note.selectAll()
    s.note.insert("new")
    assert busy.windowTitle().endswith("s.bajic*")
    kind = QMessageBox.StandardButton
    monkeypatch.setattr(QMessageBox, "question", lambda *_: kind.Cancel)
    assert not s.open(str(files / "s.bajic")) and not busy.close() and busy.isVisible()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: kind.Save)
    assert s.may_leave() and session.read(files / "s.bajic")["note"] == "new"
    assert not busy.windowTitle().endswith("*") and busy.close()


def test_menu_and_recent_sessions(app, files, busy, monkeypatch):
    s = busy.sessions
    texts = [a.text() for a in busy.menuBar().actions()]
    assert texts == ["File", "View"]
    empty = bajic.Window()
    assert not empty.sessions.save_action.isEnabled() and s.save_action.isEnabled()
    s._fill_recent()
    assert [a.text() for a in s.recent.actions()] == ["No sessions yet"]
    for name in ("one", "two", "one"):
        s.save_to(str(files / f"{name}.bajic"))
    s._fill_recent()
    assert [a.text() for a in s.recent.actions()] == ["one.bajic", "two.bajic", "", "Clear This List"]
    (files / "two.bajic").unlink()
    s._fill_recent()
    assert [a.text() for a in s.recent.actions()] == ["one.bajic", "", "Clear This List"]
    s.recent.actions()[-1].trigger()
    assert s._recent() == []


def test_save_dialog_adds_the_ending(app, files, busy):
    def fill():
        dialog = QApplication.activeModalWidget()
        assert dialog.selectedFiles()[0].endswith("/rtl.bajic")
        dialog.findChild(QLineEdit).setText(str(files / "mine"))
        dialog.accept()
    QTimer.singleShot(200, fill)
    assert busy.sessions.save() and (files / "mine.bajic").exists()
    assert theme.settings().value("sessions")


def test_folder_that_cannot_be_written(app, files, busy, told):
    assert not busy.sessions.save_to(str(files / "none" / "s.bajic"))
    assert "Could not save the session" in told[0] and busy.sessions.path is None


def test_ask(app, files, busy):
    def press(text):
        def go():
            box = QApplication.activeModalWidget()
            next(b for b in box.buttons() if b.text().replace("&", "") == text).click()
        QTimer.singleShot(100, go)
        return busy.sessions._ask("/x/run.fst")
    assert press("Find it…") == session_view._HERE and press("Open without it") == session_view._WITHOUT
    assert press("Cancel") is None


def test_references_to_an_old_design_are_dropped(app, files, busy):
    """The list of traces must not keep what slang read before."""
    (files / "rtl" / "t.sv").write_text(RTL.replace("assign q = g[0].x;", "assign q = mid;"))
    busy.reload()
    assert busy.traces.gone()
    for t in busy.traces.kept():
        for hit in t.hits:
            assert not isinstance(hit.module, model.Module) or hit.module.design is busy.design

"""Commands typed in the console of the window."""
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

import bajic
import commands
import message_view
import model
import queries
import waves

DATA = Path(__file__).parent / "data"


@pytest.fixture
def window(app):
    w = bajic.Window()
    w.show()
    yield w
    w.sessions.may_leave = lambda: True
    w.close()


@pytest.fixture
def pipe(window):
    window.open([str(DATA / "pipe.sv")])
    window.open_waves(str(DATA / "pipe.vcd"))
    window.messages.open(window.messages.console)
    return window


def type_in(window, text, key=Qt.Key.Key_Return):
    """Type a line as a user does. What the console shows for it, without the times."""
    entries, line = window.messages.entries, window.messages.console.line
    before = len(entries)
    QTest.keyClicks(line, text)
    QTest.keyClick(line, key)
    return [x for e in list(entries)[before:] for x in [e.text, *e.details]]


def state(window):
    canvas = window.waves.canvas
    return (window.here and window.here.path, len(window.history), list(canvas.cursors), canvas.active, canvas.start,
            [r.path for r in window.waves.rows], window.source.file, window.traces.topLevelItemCount(),
            window.messages.currentWidget())


# ------------------------------------------------------------------ questions

def test_the_same_answer_as_in_the_terminal(pipe):
    terminal = queries.Context(model.load([DATA / "pipe.sv"]), waves.load(DATA / "pipe.vcd"))
    for line in ("value pipe.q --at 60ns", "trace temporal pipe.q --at 60ns", "trace x pipe.fight --at 120ns",
                 "trace drivers pipe.q", "find q", "signal info pipe.q"):
        a, b = (commands.run(c, *commands.parse(line)) for c in (pipe.context(), terminal))
        assert a.pop("revision") != b.pop("revision") and a == b
    assert type_in(pipe, "value pipe.q --at 60ns") == [
        "> value pipe.q --at 60ns", "pipe.q[3:0] = 4'b0111 at 60 ns (last change 45 ns)"]


def test_a_question_changes_nothing(pipe):
    pipe.waves.canvas.set_cursor(30)
    before = state(pipe)
    for line in ("value pipe.q --at 60ns", "trace temporal pipe.q --at 60ns", "trace x pipe.bad --at 120ns --nearest",
                 "trace loads pipe.clk", "find u_alu", "design info", "help"):
        assert len(type_in(pipe, line)) > 1
    assert state(pipe) == before


def test_the_cursor_gives_the_time(pipe):
    pipe.waves.canvas.set_cursor(60)
    assert type_in(pipe, "value pipe.q")[0] == "> value pipe.q --at 60ns"
    assert "requested" not in type_in(pipe, "trace active pipe.q --at 35ns")[1]
    pipe.waves.canvas.select_cursor(1)
    pipe.waves.canvas.set_cursor(44)
    assert "4'b0000 at 44 ns" in type_in(pipe, "value pipe.q")[1]


def test_mistakes_leave_the_line_usable(pipe):
    for line, says in [("value pipe.no", "no signal"), ("nonsense", "no command"), ("value 'x", "quote"),
                       ("cursor", "missing"), ("value pipe.q --at 9s", "outside")]:
        shown = type_in(pipe, line)
        assert shown[0].startswith(f"> {line}") and says in " ".join(shown[1:])
        assert pipe.messages.entries[-1].error and not pipe.messages.entries[-2].error
    assert pipe.isVisible() and "0111" in type_in(pipe, "value pipe.q --at 60ns")[1]
    assert not pipe.info.signalsBlocked()


def test_a_mistake_in_bajic_leaves_the_line_usable(pipe, monkeypatch):
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr(commands, "run", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        pipe.command("design info")
    assert QApplication.overrideCursor() is None and not pipe.info.signalsBlocked()


def test_without_a_design_or_a_recording(window):
    assert "No design" in type_in(window, "design info")[1]
    assert len(type_in(window, "help")) > 5
    window.open([str(DATA / "pipe.sv")])
    assert "No recording is open. The Waves" in type_in(window, "value pipe.q")[1]
    assert "No recording" in type_in(window, "cursor 60ns")[1]


def test_the_same_command_twice_is_shown_twice(pipe):
    assert type_in(pipe, "find q") == type_in(pipe, "find q") != []


def test_another_design_or_recording_is_another_revision(pipe):
    seen = [pipe.context().revision]
    assert pipe.context().revision == seen[0]
    for change in (pipe.reload, lambda: pipe.open_waves(str(DATA / "pipe.vcd")), pipe.close_waves):
        change()
        seen.append(pipe.context().revision)
    assert len(set(seen)) == 4 and "No recording" in type_in(pipe, "value pipe.q")[1]


# ------------------------------------------------------------------ what changes the view

def test_show(pipe):
    assert type_in(pipe, "show pipe.u_alu")[1].startswith("instance pipe.u_alu, ")
    assert pipe.source.module.path == "pipe.u_alu"
    assert "signal pipe.u_alu.next" in type_in(pipe, "show u_alu.next")[1]
    assert pipe.source.editor.textCursor().blockNumber() + 1 == 9
    assert "signal pipe.y" in type_in(pipe, "show pipe.y")[1]
    assert any(w.lit for w in pipe.diagram.wires)
    assert "instance pipe.u_alu" in type_in(pipe, "show u_alu")[1]
    assert "no signal" in type_in(pipe, "show pipe.no")[1]


def test_cursor(pipe):
    assert type_in(pipe, "cursor 0.045us")[1] == "The cursor is at 45 ns"
    assert pipe.waves.cursor == 45
    assert "outside" in type_in(pipe, "cursor 161ns")[1] and pipe.waves.cursor == 45


def test_waves_add(pipe):
    pipe.waves.clear()
    assert type_in(pipe, "waves add pipe.y")[1] == "Added to the waves: pipe.y"
    assert "already" in type_in(pipe, "waves add pipe.y")[1]
    assert "all of pipe.q" in type_in(pipe, "waves add pipe.q[2]")[2]
    assert [r.path for r in pipe.waves.rows] == ["pipe.y", "pipe.q"]
    assert pipe.waves.rows[0].signal.text(60) == "7"


def test_typing_goes_on_after_a_command(pipe):
    pipe.activateWindow()
    line = pipe.messages.console.line
    line.setFocus()
    for text in ("show pipe.u_alu", "waves add pipe.y", "cursor 20ns", "value pipe.q"):
        type_in(pipe, text)
        assert pipe.focusWidget() is line and line.text() == "" and line.isVisible()


# ------------------------------------------------------------------ the line itself

def test_earlier_lines(pipe):
    line = pipe.messages.console.line
    for text in ("find a", "find b", "find b", "nonsense"):
        type_in(pipe, text)
    QTest.keyClicks(line, "dra")
    seen = []
    for key in "UUUUDDDD":
        QTest.keyClick(line, Qt.Key.Key_Up if key == "U" else Qt.Key.Key_Down)
        seen.append(line.text())
    assert seen == ["nonsense", "find b", "find a", "find a", "find b", "nonsense", "dra", "dra"]
    QTest.keyClick(line, Qt.Key.Key_Return)
    QTest.keyClick(line, Qt.Key.Key_Return)              # nothing in it
    assert line.history[-1] == "dra" and len(line.history) == 4


def test_tab_completes(pipe):
    line = pipe.messages.console.line
    line.setFocus()
    popup = line.offers.popup()
    QTest.keyClicks(line, "val")
    QTest.keyClick(line, Qt.Key.Key_Tab)
    QTest.keyClicks(line, "pi")
    QTest.keyClick(line, Qt.Key.Key_Tab)
    assert line.text() == "value pipe." and not popup.isVisible()
    QTest.keyClicks(line, "u_alu.")
    QTest.keyClick(line, Qt.Key.Key_Tab)                 # several: they are shown
    assert popup.isVisible() and popup.model().rowCount() == 7
    QTest.keyClick(popup, Qt.Key.Key_Escape)
    assert not popup.isVisible() and line.text() == "value pipe.u_alu."
    QTest.keyClick(line, Qt.Key.Key_Tab)
    QTest.keyClick(popup, Qt.Key.Key_Down)
    chosen = popup.currentIndex().data()
    QTest.keyClick(popup, Qt.Key.Key_Return)
    assert line.text() == f"value {chosen}" and not popup.isVisible()
    assert pipe.focusWidget() is line and not any(e.text.startswith(">") for e in pipe.messages.entries)


@pytest.mark.parametrize("how", ["Tab", "Return", "click"])
def test_taking_a_word_from_the_list(pipe, how):
    pipe.activateWindow()
    line = pipe.messages.console.line
    line.setFocus()
    popup = line.offers.popup()
    line.setText("value pipe.g --at 60ns")
    line.setCursorPosition(len("value pipe."))
    QTest.keyClick(line, Qt.Key.Key_Tab)
    QTest.keyClicks(popup, "b")                          # typing goes on in the line, and shortens the list
    assert line.text() == "value pipe.bg --at 60ns" and popup.isVisible()
    words = [popup.model().index(i, 0).data() for i in range(popup.model().rowCount())]
    assert words == ["pipe.b", "pipe.b1", "pipe.bad", "pipe.both", "pipe.bus"]
    if how == "click":
        QTest.mouseClick(popup.viewport(), Qt.MouseButton.LeftButton,
                         pos=popup.visualRect(popup.model().index(2, 0)).center())
    else:
        QTest.keyClick(popup, Qt.Key.Key_Down)
        QTest.keyClick(popup, Qt.Key.Key_Down)
        QTest.keyClick(popup, getattr(Qt.Key, f"Key_{how}"))
    assert line.text() == "value pipe.badg --at 60ns" and not popup.isVisible()
    assert line.cursorPosition() == len("value pipe.bad") and pipe.focusWidget() is line


def test_completing_inside_a_line(pipe):
    line = pipe.messages.console.line
    line.setText("value pipe.figh --at 60ns")
    line.setCursorPosition(len("value pipe.figh"))
    QTest.keyClick(line, Qt.Key.Key_Tab)
    assert line.text() == "value pipe.fight --at 60ns" and line.cursorPosition() == len("value pipe.fight")


def test_the_log_can_be_read_but_not_changed(pipe):
    log = pipe.messages.console.log
    before = log.toPlainText()
    QTest.keyClicks(log, "abc")
    assert log.toPlainText() == before and log.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse
    pipe.messages.console.line.setText("half a li")
    pipe.messages._clear()
    assert log.toPlainText() == "" and pipe.messages.console.line.text() == "half a li"


def test_a_saved_log_is_not_run(pipe, tmp_path, monkeypatch):
    type_in(pipe, "cursor 45ns")
    type_in(pipe, "cursor 20ns")
    pipe.waves.canvas.set_cursor(100)
    assert pipe.sessions.save_to(str(tmp_path / "s.bajic"))
    monkeypatch.setattr(bajic.Window, "command", lambda *a: pytest.fail("it was run"))
    assert pipe.sessions.open(str(tmp_path / "s.bajic"))
    assert pipe.waves.cursor == 100
    text = pipe.messages.console.toPlainText().replace("\xa0", " ")
    assert "> cursor 45ns" in text and pipe.messages.console.line.text() == ""
    assert message_view.LINES == pipe.messages.console.log.maximumBlockCount()

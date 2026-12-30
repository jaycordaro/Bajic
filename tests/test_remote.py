"""Other programs that run commands in the window."""
import gc
import json
import os
import re
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtWidgets import QApplication, QMessageBox

import bajic
import cli
import commands
import queries
import remote
import remote_view

DATA = Path(__file__).parent / "data"
ROOT = DATA.parent.parent


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(remote, "folder", lambda: tmp_path / "keys")
    return tmp_path


@pytest.fixture
def window(app, home):
    w = bajic.Window()
    w.show()
    w.open([str(DATA / "pipe.sv")])
    w.open_waves(str(DATA / "pipe.vcd"))
    assert w.remote.start() == ""
    yield w
    w.sessions.may_leave = lambda: True
    w.close()


class Program:
    """A connected program. It runs in the thread of the window, whose events are handled while it waits."""

    def __init__(self, window, key=None, name="tester", login=True):
        self.window, self.number, self.rest = window, 0, b""
        self.sock = socket.create_connection(("127.0.0.1", window.remote.server.port))
        self.sock.settimeout(0.01)
        self.hello = self.call("session.authenticate", key=key or window.remote.server.key, client=name) \
            if login else None

    def send(self, data):
        self.sock.sendall(data if isinstance(data, bytes) else json.dumps(data).encode() + b"\n")

    def ask(self, method, **params):
        self.number += 1
        self.send({"jsonrpc": "2.0", "id": self.number, "method": method, "params": params})
        return self.number

    def read(self, seconds=20):
        """The next answer; None if the connection was closed."""
        end = time.monotonic() + seconds
        while b"\n" not in self.rest:
            QApplication.processEvents()
            assert time.monotonic() < end, "no answer"
            try:
                more = self.sock.recv(1 << 20)
            except TimeoutError:
                continue
            except ConnectionError:
                return None
            if not more:
                return None
            self.rest += more
        line, _, self.rest = self.rest.partition(b"\n")
        return json.loads(line)

    def call(self, method, **params):
        number = self.ask(method, **params)
        answer = self.read()
        assert answer is None or answer["id"] == number and answer["jsonrpc"] == "2.0"
        return answer and answer.get("result", answer.get("error"))

    def fails(self, method, **params):
        error = self.call(method, **params)
        return error["code"], error["data"]["code"]


def until(true, seconds=10):
    end = time.monotonic() + seconds
    while not true():
        QApplication.processEvents()
        assert time.monotonic() < end
        time.sleep(0.002)


def log(window):
    return [x for e in window.messages.entries for x in [e.text, *e.details]]


# ------------------------------------------------------------------ who may connect

def test_nothing_listens_unless_it_is_wanted(app, home):
    w = bajic.Window()
    w.open([str(DATA / "pipe.sv")])
    assert w.remote.server is None and not w.remote.button.isVisibleTo(w) and not (home / "keys").exists()
    assert not [t for t in threading.enumerate() if t.name.startswith("Bajic listens")]
    w.close()


def test_only_this_computer(window):
    port = window.remote.server.port
    assert window.remote.server._socket.getsockname() == ("127.0.0.1", port)
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))                  # sends nothing; says which address we have
        own = probe.getsockname()[0]
    except OSError:
        pytest.skip("no network")
    finally:
        probe.close()
    if own.startswith("127."):
        pytest.skip("no network")
    with pytest.raises(OSError):
        socket.create_connection((own, port), timeout=2)


def test_the_key_is_needed(window):
    for method, params in [("session.authenticate", {"key": "x"}), ("session.authenticate", {}), ("design.info", {}),
                           ("session.authenticate", {"key": 5}), ("command.list", {}), ("ui.cursor", {"at": "45ns"}),
                           ("session.authenticate", {"key": "\ud800"})]:
        p = Program(window, login=False)
        assert p.fails(method, **params) == (-32001, "NOT_AUTHENTICATED")
        assert p.read() is None                          # closed
    assert window.remote.server.clients == [] and window.waves.cursor != 45
    assert Program(window).hello == {"api": "bajic.v1", "access": "view", "client": "tester",
                                     "instance": window.remote.server.instance}


def test_no_key_in_time(window, monkeypatch):
    monkeypatch.setattr(remote, "TO_START", 0.2)
    p = Program(window, login=False)
    p.send(b'{"jsonrpc":')
    assert p.read(5) is None


def test_an_old_key(window):
    old = window.remote.server.key
    p = Program(window)
    window.remote.stop()
    assert p.read() is None
    window.remote.start()
    assert window.remote.server.key != old
    assert Program(window, key=old).hello["code"] == -32001


def test_the_file_with_the_key(window, home):
    file, = (home / "keys").iterdir()
    assert file == window.remote.file and stat.S_IMODE(file.stat().st_mode) == 0o600
    assert stat.S_IMODE(file.parent.stat().st_mode) == 0o700
    d = json.loads(file.read_text())
    assert d == {"host": "127.0.0.1", "port": window.remote.server.port, "key": window.remote.server.key,
                 "instance": window.remote.server.instance, "api": "bajic.v1", "name": "", "pid": os.getpid(),
                 "edit": False}
    assert len(d["key"]) >= 43                           # 256 bits
    window.remote.stop()
    assert not file.exists()


def test_a_folder_that_is_not_safe(window, home, monkeypatch):
    window.remote.stop()
    (home / "keys").rmdir()
    (home / "elsewhere").mkdir()
    (home / "keys").symlink_to(home / "elsewhere")
    assert "only you" in window.remote.start()
    assert window.remote.server is None and not list((home / "elsewhere").iterdir())


def test_files_of_a_killed_bajic_are_removed(window, home):
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    old, other = home / "keys" / f"{ended.pid}-0123abcd.json", home / "keys" / "mine.json"
    old.write_text("{}")
    other.write_text("{}")
    window.remote.start()
    assert not old.exists() and other.exists() and window.remote.file.exists()


def test_a_named_session(window, home):
    window.remote.name = "pipe"
    assert window.remote.start() == "" and window.remote.file == home / "keys" / "pipe.json"
    first = remote.read_file(window.remote.file)
    assert window.remote.button.text().startswith("● pipe: 0 connected")
    assert window.remote.start() == "" and remote.read_file(window.remote.file)["key"] != first["key"]
    other = bajic.Window()
    other.remote.name = "pipe"
    assert "another window has the name pipe" in other.remote.start() and other.remote.server is None
    assert remote.read_file(window.remote.file)["port"] == window.remote.server.port   # still its own
    there = [Program(window) for _ in range(4)]          # no room to ask
    assert "another window" in other.remote.start()
    [p.sock.close() for p in there]
    left = window.remote.file.read_text()
    window.remote.stop()
    assert not (home / "keys" / "pipe.json").exists()
    (home / "keys" / "pipe.json").write_text(left)       # as if it had been killed
    (home / "keys" / "pipe.json").chmod(0o600)
    assert other.remote.start() == "" and remote.read_file(other.remote.file)["instance"] == other.remote.server.instance
    other.close()


def test_a_file_that_is_not_safe(window):
    file = window.remote.file
    file.chmod(0o644)
    with pytest.raises(ValueError, match="only you"):
        remote.read_file(file)
    file.chmod(0o600)
    good = json.loads(file.read_text())
    for change in ({"host": "192.0.2.1"}, {"port": "5"}, {"port": 0}, {"key": None}):
        file.write_text(json.dumps({**good, **change}))
        with pytest.raises(ValueError, match="how to connect"):
            remote.read_file(file)


def test_the_key_is_not_written_down(window, home, capfd):
    p = Program(window)
    p.call("design.info")
    p.fails("nothing")
    Program(window, key="wrong")
    assert window.sessions.save_to(str(home / "s.bajic"))
    key = window.remote.server.key
    assert key not in (home / "s.bajic").read_text() + "\n".join(log(window)) + "".join(capfd.readouterr())
    assert str(window.remote.server.port) not in window.windowTitle()


def test_only_so_many(window):
    there = [Program(window) for _ in range(4)]
    p = Program(window, login=False)
    assert p.read()["error"]["data"]["code"] == "BUSY" and p.read() is None
    there.pop().sock.close()
    until(lambda: len(window.remote.server.clients) == 3)
    assert Program(window).hello["access"] == "view"


# ------------------------------------------------------------------ requests and answers

def test_same_answers_as_in_the_console(window):
    p = Program(window)
    for line in ("value pipe.q --at 60ns", "trace temporal pipe.q --at 60ns", "trace x pipe.fight --at 120ns",
                 "trace drivers pipe.q", "find q", "signal info pipe.q", "design info", "waves list"):
        name, params = commands.parse(line)
        assert p.call(name, **params) == json.loads(json.dumps(window.perform(name, params)))
    assert p.call("wave.value", signal="pipe.q", at="60ns")["bits"] == "0111"


def test_pieces_and_several_at_once(window):
    p = Program(window)
    one = json.dumps({"jsonrpc": "2.0", "id": "a", "method": "wave.value",
                      "params": {"signal": "pipe.q", "at": "60ns"}}).encode() + b"\n"
    for i in range(0, len(one), 7):
        p.send(one[i:i + 7])
        time.sleep(0.001)
    assert p.read()["id"] == "a"
    p.send(one + one.replace(b'"a"', b"-7"))
    first, second = p.read(), p.read()
    assert (first["id"], second["id"]) == ("a", -7) and first["result"] == second["result"]


@pytest.mark.parametrize("data, code", [
    (b"nonsense\n", -32700), (b"\xff\xfe\n", -32700), (b"[" * 100_000 + b"\n", -32700), (b"\n", -32700), (b"[]\n", -32600),
    (b"5\n", -32600), (b'{"jsonrpc":"2.0","id":null,"method":"design.info"}\n', -32600),
    (b'{"jsonrpc":"2.0","id":true,"method":"design.info"}\n', -32600), (b'{"id":1,"method":"design.info"}\n', -32600),
    (b'[{"jsonrpc":"2.0","id":1,"method":"design.info"}]\n', -32600),
    (b'{"jsonrpc":"2.0","id":1,"method":"design.info","params":[1]}\n', -32602),
    (b'{"jsonrpc":"2.0","id":1,"method":"eval"}\n', -32601),
    (b'{"jsonrpc":"2.0","id":1,"method":"wave.value","params":{"signal":"pipe.q"}}\n', -32602),
    (b'{"jsonrpc":"2.0","id":1,"method":"wave.value","params":{"signal":3,"at":"1ns"}}\n', -32602),
    (b'{"jsonrpc":"2.0","id":1,"method":"wave.value","params":{"signal":"pipe.q","at":"9s"}}\n', -32602),
    (b'{"jsonrpc":"2.0","id":1,"method":"design.info","params":{"more":1}}\n', -32602),
    (b'{"jsonrpc":"2.0","id":1,"method":"wave.value","params":{"signal":"no","at":"1ns"}}\n', -32004),
    (b'{"jsonrpc":"2.0","id":1,"method":"ui.reveal","params":{"path":"\\ud800"}}\n', -32004),
    (b'{"jsonrpc":"2.0","id":1,"method":"ui.cursor","params":{"at":{"a":"\\"\'"}}}\n', -32602)])
def test_bad_requests(window, data, code):
    p = Program(window)
    p.send(data)
    assert p.read()["error"]["code"] == code
    assert p.call("wave.value", signal="pipe.q", at="60ns")["bits"] == "0111"        # it goes on


def test_a_notification_does_nothing(window):
    p = Program(window)
    p.send({"jsonrpc": "2.0", "method": "ui.cursor", "params": {"at": "45ns"}})
    assert p.call("ui.waves.list")["at"] != "45ns"


def test_too_much(window, monkeypatch):
    p = Program(window)
    p.send(b"x" * (remote.SIZE + 70_000))
    assert p.read()["error"]["data"]["code"] == "TOO_LARGE" and p.read() is None
    p = Program(window)
    monkeypatch.setattr(remote, "SIZE", 700)
    assert p.fails("design.find", pattern="*") == (-32006, "RESULT_TOO_LARGE")
    assert p.call("design.find", pattern="*", limit=1)["next_offset"] == 1


def test_a_mistake_in_bajic(window, monkeypatch, capfd):
    p = Program(window)
    monkeypatch.setattr(queries.Context, "_design_info", lambda self: 1 / 0)
    error = p.call("design.info")
    assert error["code"] == -32603 and "Zero" not in json.dumps(error)
    until(lambda: any(error["data"]["diagnostic"] in x and "ZeroDivisionError" in x for x in log(window)))
    monkeypatch.setattr(queries.Context, "_ui_cursor", lambda self, at: 1 / 0)
    assert p.call("ui.cursor", at="45ns")["code"] == -32603 and p.call("ui.waves.list")["signals"]


# ------------------------------------------------------------------ what they may do

def test_what_is_listed(window):
    p = Program(window)
    names = {c["name"] for c in p.call("command.list")["commands"]}
    assert {"ui.cursor", "ui.reveal", "ui.waves.add", "wave.value"} <= names and "session.reload" not in names
    window.remote.set_edit(True)
    names = {c["name"] for c in p.call("command.list")["commands"]}
    assert names == set(commands.COMMANDS)


def test_moving_the_view(window):
    p = Program(window, name="Ann's\n<b>helper")
    window.waves.clear()
    assert p.call("ui.cursor", at="45ns")["at"] == "45ns" and window.waves.cursor == 45
    assert p.call("ui.reveal", path="pipe.u_alu")["kind"] == "instance" and window.source.module.path == "pipe.u_alu"
    assert p.call("ui.waves.add", signal="pipe.y")["changed"] and not p.call("ui.waves.add", signal="pipe.y")["changed"]
    assert p.call("ui.waves.list")["signals"] == ["pipe.y"]
    assert "[Anns bhelper] cursor 45ns" in log(window) and "The cursor is at 45 ns" in log(window)


def test_changes_need_permission(window, home):
    p = Program(window)
    rows = [r.path for r in window.waves.rows]
    revision = window.context().revision
    edits = [("session.reload", {}), ("ui.waves.remove", {"signal": rows[0]}), ("session.save", {"file": str(home / "a.bajic")}),
             ("recording.open", {"file": str(DATA / "pipe.vcd")})]
    assert {n for n, _ in edits} == {c.name for c in commands.COMMANDS.values() if c.effect == "edit"}
    for name, params in edits:
        assert p.fails(name, **params) == (-32002, "PERMISSION_DENIED")
    assert window.context().revision == revision and [r.path for r in window.waves.rows] == rows
    assert not (home / "a.bajic").exists() and "[tester] may not change the session: reload" in log(window)
    window.remote.set_edit(True)
    assert p.call("ui.waves.remove", signal=rows[0])["removed"] == rows[:1]
    window.remote.set_edit(False)
    assert p.fails("ui.waves.remove", signal=rows[1])[0] == -32002


def test_edit_and_check_again(window, home):
    source, waves = home / "pipe.sv", home / "pipe.vcd"
    source.write_text((DATA / "pipe.sv").read_text())
    waves.write_bytes((DATA / "pipe.vcd").read_bytes())
    window.open([str(source)])
    assert window.remote.server is None                  # another design: it has to be allowed again
    window.open_waves(str(waves))
    window.remote.start(edit=True)
    p = Program(window)
    assert p.hello["access"] == "edit"
    old = p.call("design.info")
    p.call("trace.drivers", signal="pipe.u_alu.next")
    source.write_text(source.read_text().replace("next = a + b;", "next = a + b;\n    // more\n"))
    done = p.call("session.reload")
    assert done["errors"] == 0 and not done["recording_changed"] and done["revision"] != old["revision"]
    assert p.fails("trace.drivers", signal="pipe.u_alu.next", revision=old["revision"]) == (-32003, "STALE_REVISION")
    assert p.fails("ui.cursor", at="45ns", revision=old["revision"]) == (-32003, "STALE_REVISION")
    hits = p.call("trace.drivers", signal="pipe.u_alu.next", revision=done["revision"])["hits"]
    assert [h["location"]["line"] for h in hits] == [11, 14]
    source.write_text("module pipe(; endmodule")
    assert p.call("session.reload")["errors"] > 0        # it says so, and no box comes up
    source.unlink()
    assert p.fails("session.reload") == (-32004, "LOAD_FAILED")
    assert p.call("design.info")["tops"] and QApplication.activeModalWidget() is None


def test_opening_a_recording(window, home):
    window.remote.set_edit(True)
    p = Program(window)
    before = p.call("design.info")["revision"]
    (home / "other.vcd").write_bytes((DATA / "pipe.vcd").read_bytes())
    done = p.call("recording.open", file=str(home / "other.vcd"))
    assert done["recording"]["end"] == "160ns" and done["revision"] == p.call("design.info")["revision"] != before
    for bad in (str(DATA / "pipe.sv"), str(home / "no.vcd"), "a\0b"):
        assert p.call("recording.open", file=bad)["code"] in (-32004, -32602)
    assert Path(window.dump.path).name == "other.vcd"


def test_saving(window, home):
    window.remote.set_edit(True)
    p = Program(window)
    assert p.fails("session.save") == (-32602, "INVALID_ARGUMENT")
    (home / "mine.bajic").write_text("keep")
    for bad in ("mine.bajic", "x.txt", "nowhere/x.bajic"):
        assert p.call("session.save", file=str(home / bad))["data"]["code"] in ("INVALID_ARGUMENT", "SAVE_FAILED")
    assert (home / "mine.bajic").read_text() == "keep"
    p.call("session.save", file=str(home / "new.bajic"))
    first = (home / "new.bajic").read_text()
    p.call("ui.cursor", at="45ns")
    assert p.call("session.save")["file"].endswith("new.bajic") and (home / "new.bajic").read_text() != first
    assert p.call("session.save", file=str(home / "new.bajic"))["file"]


def test_no_source_text(window):
    p = Program(window)
    everything = json.dumps([p.call("trace.temporal", signal="pipe.q", at="60ns"), p.call("design.info"),
                             p.call("signal.info", signal="pipe.q"), p.call("trace.loads", signal="pipe.a")])
    assert "<=" not in everything and str(ROOT) not in everything and "always_ff @" not in everything


# ------------------------------------------------------------------ at the same time

def slow(monkeypatch, seconds=30):
    """Traces of drivers take long, but look now and then whether they are still needed."""
    began = threading.Event()

    def drivers(self, signal):
        began.set()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.tracer.tick()
            time.sleep(0.002)
        return {}
    monkeypatch.setattr(queries.Context, "_trace_drivers", drivers)
    return began


def test_the_window_stays_usable(window, monkeypatch):
    began = slow(monkeypatch, 0.5)
    a, b = Program(window), Program(window, name="other")
    a.ask("trace.drivers", signal="pipe.q")
    until(began.is_set)
    start = time.monotonic()
    assert b.call("ui.cursor", at="45ns")["at"] == "45ns"        # does not wait for the trace
    window.command("value pipe.q --at 60ns")
    assert time.monotonic() - start < 0.4 and "result" in a.read()


@pytest.mark.parametrize("change", ["recording", "reload", "remote"])
def test_a_change_during_a_trace(window, monkeypatch, change):
    began = slow(monkeypatch)
    p = Program(window)
    p.ask("trace.drivers", signal="pipe.q")
    until(began.is_set)
    if change == "recording":
        window.open_waves(str(DATA / "pipe.vcd"))
    elif change == "reload":
        window.reload()
    else:
        window.remote.set_edit(True)
        assert "revision" in Program(window, name="other").call("session.reload")
    assert p.read(5)["error"]["data"]["code"] == "STALE_REVISION"
    assert p.call("wave.value", signal="pipe.q", at="60ns")["bits"] == "0111"


def test_the_end_of_a_trace(window, monkeypatch):
    began = slow(monkeypatch)
    a, b = Program(window), Program(window)
    a.ask("trace.drivers", signal="pipe.q")
    until(began.is_set)
    a.sock.close()
    start = time.monotonic()
    assert b.call("design.info")["tops"] and time.monotonic() - start < 2           # nobody waits for it
    monkeypatch.setattr(remote, "TO_ANSWER", 0.2)
    assert b.fails("trace.drivers", signal="pipe.q") == (-32005, "TIMEOUT")
    monkeypatch.setattr(remote, "TO_ANSWER", 30)
    began.clear()
    b.ask("trace.drivers", signal="pipe.q")
    until(began.is_set)
    window.remote.stop()
    assert b.read(5) is None
    until(lambda: not [t for t in threading.enumerate() if t.name.startswith("Bajic")])


def test_not_while_a_question_is_open(window, monkeypatch):
    monkeypatch.setattr(remote, "TO_ANSWER", 0.3)
    p = Program(window)
    box = QMessageBox(window)
    box.setModal(True)
    box.show()
    assert p.fails("ui.cursor", at="45ns") == (-32005, "TIMEOUT")
    box.close()
    until(lambda: not window.remote._jobs)
    assert window.waves.cursor != 45                     # not done later on, either
    assert p.call("ui.cursor", at="45ns")["at"] == "45ns"


def test_many_questions_while_the_window_works(window):
    window.remote.set_edit(True)
    wrong, stop = [], threading.Event()
    port, key = window.remote.server.port, window.remote.server.key

    def ask(n):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=30) as s, s.makefile("rwb") as f:
                def call(method, **params):
                    f.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode() + b"\n")
                    f.flush()
                    return json.loads(f.readline())
                call("session.authenticate", key=key)
                for i in range(60):
                    r = call("trace.temporal", signal="pipe.q", at=f"{(i * 7 + n) % 160}ns") if i % 2 else \
                        call("wave.value", signal="pipe.q", at="60ns")
                    if "error" in r and r["error"]["data"]["code"] not in ("STALE_REVISION", "NO_SAMPLE"):
                        wrong.append(r)
                    if not i % 2 and "result" in r and r["result"]["bits"] != "0111":
                        wrong.append(r)
        except Exception as e:
            wrong.append(e)
    threads = [threading.Thread(target=ask, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    n = 0
    while any(t.is_alive() for t in threads):
        QApplication.processEvents()
        n += 1
        if n % 40 == 0:
            window.reload()
        elif n % 5 == 0:
            window.command("trace temporal pipe.q --at 60ns")
    assert wrong == []


# ------------------------------------------------------------------ switching it on

def test_arguments(capsys):
    a = cli.arguments(["--listen-local", "rtl"])
    assert (a.listen, a.edit, a.paths) == (0, False, ["rtl"])
    assert cli.arguments(["rtl", "--listen-local", "5555", "--edit"]).listen == 5555
    assert cli.arguments(["rtl", "--listen-local=5555"]).listen == 5555 and cli.arguments(["rtl"]).listen is None
    assert cli.arguments(["rtl", "--listen-local", "--name", "pipe"]).name == "pipe"
    for bad in (["--name", "a"], ["--listen-local", "--name", "../a"], ["--listen-local", "--name", "5-a"], ["--edit"], ["--listen-local", "70000"], ["--listen-local", "--command", "help"]):
        with pytest.raises(SystemExit):
            cli.arguments(bad)


def test_the_menu(window, monkeypatch):
    r = window.remote
    assert r.switch.isChecked() and r.button.isVisible() and not r.edit_action.isChecked()
    Program(window)
    until(lambda: "1 connected" in r.button.text())
    r.edit_action.trigger()
    assert r.edit and "can change the session" in r.button.text()
    r.copy_action.trigger()
    assert json.loads(QApplication.clipboard().text())["key"] == r.server.key
    r.path_action.trigger()
    assert QApplication.clipboard().text() == str(r.file)
    r.switch.trigger()
    assert r.server is None and not r.button.isVisible() and not r.edit
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a: asked.append(a[2]) or answer)
    answer = QMessageBox.StandardButton.Cancel
    r.switch.trigger()
    assert r.server is None and not r.switch.isChecked() and "language model" in asked[0]
    answer = QMessageBox.StandardButton.Ok
    r.switch.trigger()
    assert r.server and r.switch.isChecked() and not r.edit


def test_a_port_that_is_taken(window):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert "cannot connect" in window.remote.start(s.getsockname()[1])
    assert window.remote.server is None and window.remote.file is None and not window.remote.switch.isChecked()
    assert window.remote.start(0) == ""
    port = window.remote.server.port
    assert window.remote.start(port) == "" and window.remote.server.port == port       # again right away


def test_closing_the_window(window):
    p, file = Program(window), window.remote.file
    window.close()
    assert p.read() is None and not file.exists()


def test_socket_example_in_automation_guide(tmp_path):
    """Starts Bajic as a user does, and runs the program in the automation guide."""
    code = re.search(r"```python\n(import json.*?)```", (ROOT / "docs" / "automation.md").read_text(), re.S)[1]
    (tmp_path / "ask.py").write_text(code)
    env = {**os.environ, "HOME": str(tmp_path), "QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1"}
    bajic_ = subprocess.Popen([sys.executable, str(ROOT / "bajic.py"), "--listen-local", str(DATA / "pipe.sv"), "--waves",
                               str(DATA / "pipe.vcd")], stdout=subprocess.PIPE, text=True, env=env, cwd=ROOT)
    try:
        said = bajic_.stdout.readline()
        file = re.search(r"in (.*\.json)$", said.strip())[1]
        assert json.loads(Path(file).read_text())["key"] not in said
        out = subprocess.run([sys.executable, "-I", str(tmp_path / "ask.py"), file], capture_output=True, text=True, timeout=30)
        assert "0111" in out.stdout, out.stderr
    finally:
        bajic_.kill()
        bajic_.wait()


def test_garbage_is_collected_in_the_thread_of_the_window(window):
    """In another one, it would destroy what belongs to Qt."""
    where, old = set(), gc.get_threshold()

    def note(phase, info):
        where.add(threading.current_thread().name)
    gc.set_threshold(20, 2, 2)
    gc.callbacks.append(note)
    try:
        p = Program(window)
        for i in range(40):
            p.call("trace.temporal", signal="pipe.q", at="60ns")
        until(lambda: where)
        assert where == {"MainThread"} and not gc.isenabled()
        window.remote.stop()
        until(gc.isenabled)                              # as before, once no thread is left
        assert not [t for t in threading.enumerate() if t.name.startswith("Bajic")]
    finally:
        gc.callbacks.remove(note)
        gc.set_threshold(*old)


@pytest.mark.parametrize("destroyed", [False, True])
def test_a_window_that_goes_before_its_messages_arrive(app, home, destroyed):
    """Qt must not call it any more once it is destroyed, which used to crash. If it is only closed, no box may open."""
    for _ in range(4):
        w = bajic.Window()
        w.show()
        w.remote._log.emit("late", False)
        w.remote._changed.emit()
        w.unreadable.emit("late")
        w.close()
        if destroyed:
            shiboken6.delete(w)
        del w
        gc.collect()
        for _ in range(3):
            QApplication.processEvents()

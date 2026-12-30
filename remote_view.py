"""Connects remote.py with the window: switching it on, who may do what, and running the commands."""
import gc
import html
import json
import os
import sys
import threading
import time
import traceback
from collections import deque

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QApplication, QMessageBox, QToolButton

import command_text
import commands
import queries
import remote
from remote import BUSY, DENIED, STALE, Problem, Stop

COLLECT = 200                                 # ms between looking for garbage
WAIT = 50                                     # ms until the window is asked again, if it is busy
_ABOUT = """Programs on this computer that know the port and the session key can then ask about the design and the \
recording, and move what this window shows.

They learn names, connections and values, and can pass them on: a language model may run on another company's \
computers. They do not get the text of the source.

This ends when you switch it off, close the window or open another design."""


class _Job:
    """Something to do in the window's thread, for a client that waits in its own."""

    def __init__(self, do):
        self.do, self.done, self.lock = do, threading.Event(), threading.Lock()
        self.state, self.result, self.error = "waiting", None, None

    def start(self):
        with self.lock:
            if self.state == "waiting":
                self.state = "running"
            return self.state == "running"

    def cancel(self):
        """Whether it will not be done; else it is being done already."""
        with self.lock:
            if self.state == "waiting":
                self.state = "cancelled"
            return self.state == "cancelled"


class _Collector(QObject):
    """Collects Python's garbage in the thread of the window only.

    Python does so in the thread that happens to make the most of it. In that of a client, it would destroy
    what belongs to Qt, which is not safe. So it is off while there are clients, and done here instead."""

    def __init__(self):
        super().__init__()
        self.server = None                       # the last one
        self.timer = QTimer(self, interval=COLLECT)
        self.timer.timeout.connect(self.collect)

    def begin(self, server):
        self.server = server
        gc.disable()
        self.timer.start()

    def collect(self):
        for generation in (2, 1, 0):             # as Python would
            if gc.get_count()[generation] > gc.get_threshold()[generation] > 0:
                gc.collect(generation)
                break
        if self.server.closed and not self.server.working():
            self.timer.stop()
            self.server = None
            gc.enable()


_collector = None                                # outlives the window, as the threads of clients may


class Remote(QObject):
    _wanted = pyqtSignal(object)
    _changed = pyqtSignal()
    _log = pyqtSignal(str, bool)

    def __init__(self, window):
        super().__init__(window)
        self.window, self.server, self.file, self.edit = window, None, None, False
        self.name = ""                           # of the session, by which programs find it
        self._jobs = deque()
        self._busy = False
        self._asking = threading.Lock()          # one question at a time: they share what they look things up in
        self._context = None                     # queries.Context of the questions, not that of the window
        # From other threads. The slots are marked as such: Qt calls any other function also when the window
        # is gone by then, which crashes.
        queued = Qt.ConnectionType.QueuedConnection
        self._wanted.connect(self._add, queued)
        self._changed.connect(self._show, queued)
        self._log.connect(self._write, queued)
        self._timer = QTimer(self, singleShot=True, interval=WAIT)
        self._timer.timeout.connect(self._work)

    # ---- the menu and the status bar
    def fill(self, menu):
        menu.addAction("Connected programs").setEnabled(False)
        self.switch = menu.addAction("Let programs connect")
        self.switch.setCheckable(True)
        self.switch.triggered.connect(self._switched)
        self.edit_action = menu.addAction("Let them change the session")
        self.edit_action.setCheckable(True)
        self.edit_action.setToolTip("Read the source again, open recordings, remove waves and save the session. "
                                    "They never write to the source")
        self.edit_action.triggered.connect(self.set_edit)
        self.copy_action = menu.addAction("Copy the port and the session key", self._copy)
        self.path_action = menu.addAction("Copy the path of the file with the key", self._copy_path)
        self.button = QToolButton(autoRaise=True, popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        self.button.setMenu(menu)
        self.button.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        self.window.statusBar().addPermanentWidget(self.button)
        self._show()

    @pyqtSlot(str, bool)
    def _write(self, text, error):
        self.window.messages.log(text, error=error, again=True)

    @pyqtSlot()
    def _show(self):
        on = self.server is not None
        for a in (self.edit_action, self.copy_action):
            a.setEnabled(on)
        self.path_action.setEnabled(self.file is not None)
        self.switch.setChecked(on)
        self.edit_action.setChecked(self.edit)
        self.button.setVisible(on)
        if on:
            clients = self.server.clients
            self.button.setText(f"● {self.name or f'Port {self.server.port}'}: {len(clients)} connected"
                                + ", can change the session" * self.edit)
            self.button.setToolTip(html.escape(", ".join(c.name for c in clients)) or "No program is connected")

    def _switched(self, on):
        if not on:
            self.stop()
            return
        kind = QMessageBox.StandardButton
        if QMessageBox.question(self.window, "Let programs connect?", _ABOUT, kind.Ok | kind.Cancel,
                                kind.Cancel) == kind.Ok:
            self.start()
        self._show()

    def _copy(self):
        QApplication.clipboard().setText(json.dumps(remote.details(self.server)))

    def _copy_path(self):
        QApplication.clipboard().setText(str(self.file))

    # ---- on and off
    def start(self, port=0, edit=False):
        """Returns why it could not be done, or ""."""
        global _collector
        self.stop()
        _collector = _collector or _Collector()
        gc.disable()                             # before there is another thread
        try:
            self.server = remote.Server(self._answer, port, self._welcome, self._changed.emit, self._report)
            self.file = remote.write_file(self.server, edit, self.name)
        except (OSError, OverflowError) as e:
            if self.server:
                self.server.close()
                _collector.begin(self.server)
            elif _collector.server is None:
                gc.enable()
            self.server = None
            why = f"Programs cannot connect: {getattr(e, 'strerror', None) or e}"
            self.window.messages.log(why, error=True)
            self._show()
            return why
        _collector.begin(self.server)
        self.edit = edit
        self.window.messages.log(f"Programs can connect to {remote.HOST}:{self.server.port}"
                                 + (" and change the session" if edit else "") + " if they know the session key")
        self._show()
        return ""

    def stop(self, why=""):
        if self.server is None:
            return
        server, self.server, self.edit = self.server, None, False
        server.close()
        for job in self._jobs:
            job.cancel()
        self._jobs.clear()
        self.remove_file()
        self._context = None
        self.window.messages.log("Programs cannot connect any more" + (f": {why}" if why else ""))
        self._show()

    def remove_file(self):
        if self.file:
            self.file.unlink(missing_ok=True)
        self.file = None

    def set_edit(self, on):
        self.edit = on and self.server is not None
        self.window.messages.log("Connected programs can" + "not" * (not self.edit) + " change the session")
        self._show()

    # ---- in the thread of a client
    def _access(self):
        return "edit" if self.edit else "view"

    def _effects(self):
        return {"none", "view", "edit"} if self.edit else {"none", "view"}

    def _welcome(self, client):
        self._log.emit(f"[{client.name}] connected", False)
        self._changed.emit()
        return {"api": commands.SCHEMA, "access": self._access(), "client": client.name,
                "instance": client.server.instance}

    def _report(self, name, error):
        sys.__excepthook__(*error)
        self._log.emit(f"Error {name} in the viewer, for a connected program:\n"
                       + "".join(traceback.format_exception(*error)).rstrip(), True)

    def _answer(self, client, method, params, check):
        command = commands.COMMANDS.get(method)
        if command is None:
            raise commands.CommandError("UNKNOWN_COMMAND", f"There is no command “{method[:80]}”. command.list "
                                        "lists them.")
        params = dict(params)
        revision = params.pop("revision", None)
        if revision is not None and not isinstance(revision, str):
            raise Problem(remote.PARAMS, "INVALID_ARGUMENT", "revision must be a text.")
        if commands.WINDOW in command.needs:
            return self._in_window(lambda: self._change(client, command, params, revision), check)
        return self._ask(command, params, revision, check)

    def _in_window(self, do, check):
        """The result of do() in the window's thread."""
        job = _Job(do)
        self._wanted.emit(job)
        while not job.done.wait(0.05):
            try:
                check()
            except (Problem, Stop):              # what has begun is finished, and then answered
                if job.cancel():
                    raise
        if job.error:
            raise job.error
        return job.result

    def _ask(self, command, params, revision, check):
        """Answer a question here, so that the window can be used in the meantime."""
        last = 0

        def tick():
            nonlocal last
            now = time.monotonic()
            if now - last > 0.05:
                last = now
                check()
                if self.window._serial != serial:
                    raise _stale()
        while not self._asking.acquire(timeout=0.05):
            check()
        try:
            serial, given = self._in_window(self.window.context_parts, check)
            if self._context is None or self._context.serial != serial:
                self._context = None             # let go of the old design first
                self._context = queries.Context(**given)
            context = self._context
            context.window = self                # for the list of commands; none of them comes here
            context.effects = self._effects()
            if revision not in (None, context.revision):
                raise _stale()
            if context.tracer:
                context.tracer.tick = tick
            result = commands.run(context, command.name, params)
            if self.window._serial != serial:
                raise _stale()
            return result
        finally:
            self._asking.release()

    # ---- in the thread of the window
    @pyqtSlot(object)
    def _add(self, job):
        self._jobs.append(job)
        self._work()

    @pyqtSlot()
    def _work(self):
        """Do what is wanted, but not while the window reads a file or asks the user something."""
        while self._jobs:
            if self._busy or self.window.loading or QApplication.activeModalWidget():
                self._timer.start()
                return
            job = self._jobs.popleft()
            if not job.start():
                continue
            self._busy = True
            try:
                job.result = job.do()
            except Exception as e:               # for the thread that waits
                job.error = e
            finally:
                self._busy = False
                job.done.set()

    def _change(self, client, command, params, revision):
        """Run a command that needs the window."""
        window, log = self.window, self.window.messages.log
        if self.server is None or client.closed:
            raise Stop
        if command.effect == "edit" and not self.edit:
            log(f"[{client.name}] may not change the session: {command.words}", error=True)
            raise Problem(DENIED, "PERMISSION_DENIED", "Programs may not change this session. Bajic must be started "
                          "with --edit, or the user can allow it in the settings menu.")
        if revision not in (None, window.context().revision):
            raise _stale()
        if command.effect == "none":
            return window.perform(command.name, params)
        try:
            line = commands.write(command.name, params)
        except Exception:                        # not what the command takes; perform() says so
            line = command.words
        log(f"[{client.name}] {line}", again=True)
        try:
            result = window.perform(command.name, params)
        except commands.CommandError as e:
            log(e.message, error=True, again=True)
            raise
        first, *rest = command_text.show(command.name, result).split("\n")
        log(first, rest, again=True)
        return result


def _stale():
    return Problem(STALE, "STALE_REVISION", "The design or the recording has changed. Read design.info again.")

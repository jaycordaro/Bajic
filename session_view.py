"""Saving and opening debug sessions: the File menu, the bar with the note, and what a session keeps of the
window. session.py has the file."""
import base64
import html
import os
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QByteArray
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                             QWidget)

import session
import theme
from message_view import Entry
from trace_view import Absent, Trace, closest, lines_of
from tracing import Hit
from wave_view import RADIXES, Row

RECENT = 8
_FILTER = f"Bajic sessions (*{session.SUFFIX})"
_HERE, _WITHOUT = "Find it", "Open without it"


def _some(names):
    return ", ".join(names[:5]) + (f" and {len(names) - 5:,} more" if len(names) > 5 else "")


def _is(count):
    return "is" if count == 1 else "are"


class Sessions:
    """What the window has to do with sessions. It uses the window's own functions for everything else."""

    def __init__(self, window):
        self.window = window
        self.path = None                         # of the session that is open
        self.unopened = None                     # its (recording, waves), if that was not found
        self.actions = []
        self.bar = QWidget()
        self.name = QLabel()
        self.note = QLineEdit(placeholderText="A note for this session")
        self.note.textEdited.connect(self._noted)
        self.changed = False                     # the note, since the session was saved
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(10, 0, 10, 6)
        row.addWidget(self.name)
        row.addWidget(self.note, 1)
        self.bar.hide()

    # ---- the menu
    def fill(self, menu):
        w = self.window

        def action(text, slot, key=None):
            a = QAction(text, w)
            a.triggered.connect(lambda: slot())
            if key:
                a.setShortcut(QKeySequence(key))
            self.actions.append(a)
            menu.addAction(a)
            return a
        action("Open Session…", self.choose)
        self.recent = menu.addMenu("Recent Sessions")
        self.recent.aboutToShow.connect(self._fill_recent)
        self.save_action = action("Save Session", self.save, "Ctrl+S")
        self.save_as_action = action("Save Session As…", self.save_as, "Ctrl+Shift+S")

    def update_actions(self):
        for a in (self.save_action, self.save_as_action):
            a.setEnabled(self.window.design is not None)

    def _recent(self):
        found = theme.settings().value("sessions") or []
        return [found] if isinstance(found, str) else list(found)        # a file with one has no list

    def _fill_recent(self):
        self.recent.clear()
        there = [p for p in self._recent() if os.path.exists(p)]
        for path in there:
            a = self.recent.addAction(Path(path).name.replace("&", "&&"), lambda p=path: self.open(p))
            a.setToolTip(path)
        if there:
            self.recent.addSeparator()
            self.recent.addAction("Clear This List", lambda: theme.settings().remove("sessions"))
        else:
            self.recent.addAction("No sessions yet").setEnabled(False)
        self.recent.setToolTipsVisible(True)

    def _use(self, path):
        """This is the open session from now on."""
        self.path, self.changed = session.full(path), False
        theme.settings().setValue("sessions", [self.path, *(p for p in self._recent() if p != self.path)][:RECENT])
        self.bar.show()
        self.show_title()

    def leave(self):
        """Another design was opened."""
        self.path, self.unopened, self.changed = None, None, False
        self.note.clear()
        self.bar.hide()

    def show_title(self):
        w = self.window
        title = f"Bajic: {Path(w.paths[0]).name}" if w.paths else "Bajic"
        if self.path:
            name = Path(self.path).name
            title += f" – {name}{'*' * self.changed}"
            self.name.setText(f"<b>{html.escape(Path(name).stem)}</b>")
            self.name.setToolTip(html.escape(self.path))
        w.setWindowTitle(title)

    def _noted(self):
        self.changed = True
        self.show_title()

    def may_leave(self):
        """Ask what to do with a note that is not saved. Returns whether to go on."""
        if not self.changed:
            return True
        kind = QMessageBox.StandardButton
        answer = QMessageBox.question(self.window, "The note has changed",
                                      f"Save {Path(self.path).name} with the new note?",
                                      kind.Save | kind.Discard | kind.Cancel, kind.Save)
        if answer == kind.Save:
            return self.save()
        if answer == kind.Discard:
            self.changed = False
        return answer == kind.Discard

    # ---- saving
    def save(self):
        """Returns whether it was saved."""
        return self.save_to(self.path) if self.path else self.save_as()

    def save_as(self):
        first = Path(session.full(self.window.paths[0]))
        dialog = QFileDialog(self.window, "Save the session", self.path or
                             str(first.with_name(first.stem + session.SUFFIX)), _FILTER)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix(session.SUFFIX[1:])
        return bool(dialog.exec()) and self.save_to(dialog.selectedFiles()[0])

    def save_to(self, path):
        """Returns whether it was saved."""
        try:
            session.write(path, self.contents())
        except OSError as e:
            self.window.tell(QMessageBox.warning, "Could not save the session", f"{path}: {e.strerror}")
            return False
        self._use(path)
        self.window.info.setText(f"Saved {html.escape(self.path)}")
        return True

    def contents(self):
        """What session.write() saves."""
        w = self.window
        recording, shown = self.unopened or (None, w.waves.state())
        if w.dump:
            modified, size = w.dump.stamp
            recording = {"file": str(w.dump.path), "size": size, "modified": modified, "scopes": dict(w.scopes)}
        return {"note": self.note.text(),
                "design": {"paths": [str(p) for p in w.paths], "defines": list(w.defines),
                           "includes": [str(p) for p in w.incdirs], "library": [str(p) for p in w.library_paths]},
                "recording": recording,
                "waves": shown,
                "place": self._place(), "view": self._view(),
                "traces": [{**asdict(_plain(t)), "signal": _saved(t.signal), "hits": [_saved(h) for h in t.hits],
                            "details": [list(d) for d in t.details]} for t in w.traces.kept()],
                "log": [{"time": e.time.isoformat(), "text": _short(e.text),
                         "details": [_short(d) for d in e.details], "error": e.error} for e in w.messages.entries]}

    def _place(self):
        w = self.window
        box = next((i.box for i in w.diagram.boxes if i.selected), None)
        lit = [wire.net for wire in w.diagram.wires if wire.lit]
        source = None
        if w.source.file:
            block = w.source.editor.textCursor().block()
            source = {"file": w.source.file, "line": block.blockNumber() + 1, "text": block.text().strip(),
                      "module": w.source.module.path if w.source.module else ""}
        return {"module": w.here.path if w.here else "",
                "signals": [p for net in lit for p in [s.hierarchicalPath for s in net.symbols] + net.paths],
                "box": "" if box is None or w.schematic else box.paths[0] if box.paths else box.id,
                "source": source}

    def _view(self):
        w = self.window
        tab = w.messages.currentWidget()
        if tab is w.flow_view:                   # not saved, but each flow is in the list of traces
            tab = w.traces
        window = w.messages.away.get(w.waves)
        sizes = []
        for splitter, usual in w.splitters:      # what is hidden has no size
            sizes.append([u if splitter.widget(i).isHidden() else size
                          for i, (size, u) in enumerate(zip(splitter.sizes(), usual))])
        return {"colors": next((name for name, a in self._colors().items() if a.isChecked()), ""),
                "tab": w.messages.tabText(w.messages.indexOf(tab)),
                "panel": not w.messages.isHidden(), "hierarchy": not w.nav.isHidden(), "sizes": sizes,
                "clocks": w.clocks.isChecked(), "arrays": w.arrays.isChecked(), "symbols": w.symbols.isChecked(),
                "only": {name: box.isChecked() for name, box in self._only().items()},
                "between": w.activity_view.part.isChecked(),
                "waves window": base64.b64encode(bytes(window.saveGeometry())).decode() if window else None}

    def _colors(self):
        w = self.window
        return {"clocks": w.domains_action, "activity": w.activity_action, "lint": w.lint_action}

    def _only(self) -> dict[str, QCheckBox]:
        w = self.window
        return {"clocks": w.clock_view.only, "activity": w.activity_view.only, "lint": w.lint_view.only}

    # ---- opening
    def choose(self):
        start = str(Path(self.path).parent) if self.path else ""
        path, _ = QFileDialog.getOpenFileName(self.window, "Open a session", start, _FILTER)
        if path:
            self.open(path)

    def open(self, path, recording=None):
        """Go back to a saved session, with another `recording` if one is given. Returns whether that was
        done; if not, everything stays as it is."""
        w = self.window
        if not self.may_leave():
            return False
        since = datetime.now()
        try:
            saved = session.read(path)
        except session.SessionError as e:
            w.tell(QMessageBox.warning, "Cannot open the session", str(e))
            return False
        lost, moves = [], session.Moves()
        design, old = saved["design"], saved["recording"]
        for kind in ("paths", "includes", "library"):
            files = [self._find(f, moves, lost) for f in design[kind]]
            if None in files:
                return False                     # cancelled
            design[kind] = [f for f in files if f]
        if not design["paths"]:
            w.tell(QMessageBox.warning, "Cannot open the session", "None of its source files were found.")
            return False
        given = recording is not None
        if not given and old:
            recording = self._find(old["file"], moves, lost)
            if recording is None:
                return False
        read = w.load(design["paths"], design["defines"], design["includes"])
        if read is None:
            return False
        dump = w.load_waves(recording) if recording else None

        w.show_plain()                           # nothing is worked out for the wrong design or recording
        self.leave()
        w.messages.bring_back(_entries(saved["log"]), since)
        if old and dump is None:                 # stays in the file, for when it is there again
            self.unopened = old, saved["waves"]
        w.dump, w.scopes = dump, dict(old["scopes"]) if old else {}
        self._set_boxes(saved["view"])
        w.waves.rows[:] = _rows(saved["waves"]) if dump else []
        here, box = self._module(read, saved["place"], lost)
        w.take(read, design["paths"], design["defines"], design["includes"], here)
        if design["library"] != w.library_paths:
            w.library, w.library_paths = None, []
            w.use_library(design["library"])
        self._restore_waves(saved, dump, lost)
        self._restore_traces(saved["traces"], moves, lost)
        self._restore_view(saved["view"])
        self._restore_place(saved["place"], box, moves, lost)
        self.note.setText(saved["note"])
        self._use(path)
        text = f"Opened {Path(path).name}"
        if dump and not given and dump.stamp != (old["modified"], old["size"]):
            text += f"; {Path(dump.path).name} has changed since it was saved"
        w.info.setText(html.escape(text))
        if lost:
            w.tell(QMessageBox.information, "Not everything is as it was", "\n".join(f"• {t}" for t in lost))
        return True

    def _find(self, file, moves, lost):
        """Where a file is now; "" to go on without it, None to stop."""
        file = moves.find(file)
        while not os.path.exists(file):
            answer = self._ask(file)
            if answer == _WITHOUT:
                lost.append(f"{file} was left out")
                return ""
            if answer != _HERE:
                return None
            if file.endswith("/"):
                found = QFileDialog.getExistingDirectory(self.window, f"Where is {Path(file).name}?")
                found += "/" * bool(found)
            else:
                found, _ = QFileDialog.getOpenFileName(self.window, f"Where is {Path(file).name}?", "",
                                                       f"*{Path(file).suffix};;All files (*)")
            if found:
                moves.add(file, found)
                return found
        return file

    def _ask(self, file):
        box = QMessageBox(QMessageBox.Icon.Question, "A file was not found",
                          f"The session uses {Path(file).name}, which is no longer here:\n{file}",
                          QMessageBox.StandardButton.Cancel, self.window)
        find = box.addButton(_HERE + "…", QMessageBox.ButtonRole.AcceptRole)
        without = box.addButton(_WITHOUT, QMessageBox.ButtonRole.ActionRole)
        box.setDefaultButton(find)
        box.exec()
        return {find: _HERE, without: _WITHOUT}.get(box.clickedButton())

    def _set_boxes(self, view):
        """Before the design is drawn, so that it is drawn once."""
        w = self.window
        for name in ("clocks", "arrays", "symbols"):
            box = getattr(w, name)
            box.blockSignals(True)
            box.setChecked(view[name])
            box.blockSignals(False)
        for name, box in self._only().items():
            box.setChecked(view["only"][name])
        w.activity_view.part.setChecked(view["between"])

    def _module(self, design, place, lost):
        """(Module to open or None for the top modules, path of a box to select in it)."""
        path = place["module"]
        here = design.find(path) if path else None
        while path and here is None:
            path = path.rpartition(".")[0]
            here = design.find(path) if path else None
        if place["module"] and path != place["module"]:
            lost.append(f"{place['module']} is no longer in the design")
        if here and not here.has_submodules():   # it was a schematic; the block diagram says nothing
            box, here = here.path, None
            path = box
            while "." in path and here is None:
                path = path.rpartition(".")[0]
                here = design.find(path)
            return here, box
        return here, place["box"]

    def found_recording(self):
        """The user opens a recording. If the one of the session was missing, its signals come back:
        returns (scopes, rows, function to call when they are linked), or None."""
        if self.unopened is None:
            return None
        (recording, state), self.unopened = self.unopened, None
        return dict(recording["scopes"]), _rows(state), lambda: self.window.waves.restore(state)

    def _restore_waves(self, saved, dump, lost):
        w = self.window
        moved = w.waves.restore(saved["waves"])
        if dump is None:
            return
        gone = [r.path for r in w.waves.rows if r.signal is None]
        if gone:
            lost.append(f"Not in the recording: {_some(gone)}")
        if moved:
            lost.append(f"The recording is shorter now, so {_some([f'Cursor {n + 1}' for n in moved])} "
                        f"{_is(len(moved))} at its end")

    def _restore_traces(self, traces, moves, lost):
        def hit(h):
            return h and Hit(Absent(h["module"]), h["kind"], h["signal"], (moves.find(h["file"]), h["line"]),
                             h["text"], h["box"], h["code"])
        view = self.window.traces
        for t in traces:
            details = [tuple(d) for d in t["details"]]
            hits = [hit(h) for h in t["hits"]]
            if len(details) != len(hits) or any(len(d) != 2 for d in details):
                details = []
            view.add(Trace(t["title"], hit(t["signal"]), hits, t["value"], t["time"], t["note"], details), go=False)
        view.follow(self.window.design)
        if gone := view.gone():
            lost.append(f"{gone:,} place{'s' * (gone != 1)} in the list of traces {_is(gone)} no longer in the source")

    def _restore_view(self, view):
        w = self.window
        if view["colors"] in self._colors():
            self._colors()[view["colors"]].setChecked(True)
        if view["waves window"] is None:
            w.messages.attach(w.waves)
        else:
            try:
                geometry = QByteArray(base64.b64decode(view["waves window"]))
            except ValueError:
                geometry = None
            w.messages.detach(w.waves, geometry)
        w.messages.setCurrentWidget(w.messages.named(view["tab"]) or w.messages.console)
        for (splitter, usual), sizes in zip(w.splitters, view["sizes"]):
            if len(sizes) == len(usual) and min(sizes) >= 0 and 0 < sum(sizes) < 100_000:
                splitter.setSizes(sizes)
        w.nav.setVisible(view["hierarchy"])
        w.messages.setVisible(view["panel"])

    def _restore_place(self, place, box, moves, lost):
        """The source and what is highlighted. The diagram is there already."""
        w = self.window
        if box or place["signals"]:
            w.diagram.reveal(place["signals"], box)
            if box and any(i.box.id == box for i in w.diagram.boxes):
                w.diagram.select(box)
            if "." in box:
                w.nav.select(box)
        source = place["source"]
        if source is None:
            return
        file = moves.find(source["file"])
        lines = lines_of(file)
        if not lines:
            lost.append(f"{file} cannot be read")
            return
        line = closest(lines, source["text"], source["line"]) or min(max(source["line"], 1), len(lines))
        module = w.design.find(source["module"]) if source["module"] else None
        w.source.show_file(file, line, html.escape(module.module if module else Path(file).stem), module)


def _rows(waves):
    radixes = {radix for _, radix in RADIXES}
    rows = {r["path"]: Row(r["path"], None, r["base"], r["radix"] if r["radix"] in radixes else "", r["curve"])
            for r in waves["signals"]}
    return list(rows.values())


def _short(text):
    """Text of the log without the name of the user's folder: a session can be shared."""
    home = str(Path.home())
    return re.sub(re.escape(home) + r"(?![\w.-])", "~", text) if len(home) > 1 else text


def _entries(log):
    out = []
    for e in log:
        try:
            time = datetime.fromisoformat(e["time"]).replace(tzinfo=None)
        except ValueError:
            continue
        out.append(Entry(time, e["text"], e["details"], e["error"]))
    return out


def _plain(trace):
    return Trace(trace.title, None, [], trace.value, trace.time, trace.note)


def _saved(hit):
    return hit and {"module": hit.module.path, "kind": hit.kind, "signal": hit.signal, "file": hit.where[0],
                    "line": hit.where[1], "text": hit.text, "box": hit.box, "code": hit.code}

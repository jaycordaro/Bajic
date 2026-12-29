"""Runs Verilator in its lint mode, if that is installed, and reads its warnings.

    checker = Checker()
    checker.done.connect(...)            # Design, list of Report, a problem or ""
    checker.start(design)                # returns False if there is no Verilator

It runs beside the window, in a folder of its own, and writes nothing into the design.
"""
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, QTemporaryDir, pyqtSignal

from yosys_link import stubs

_FIRST = re.compile(r"%(Warning|Error)(?:-(\w+))?: (?:(.+?):(\d+):(?:\d+:)? )?(.*)")
_MORE = re.compile(r"\s*: \.\.\. (.*)")
_INSTANCE = re.compile(r"note: In instance '([^']+)'")
_SUMMARY = re.compile(r"Exiting due to|Command Failed|Cannot continue|See the manual")


@dataclass
class Report:
    code: str                # "WIDTHTRUNC", or "" for an error without one
    error: bool
    where: tuple             # (file, line), or None
    text: str
    instance: str = ""       # path of the instance, if Verilator names it


def program():
    """Where Verilator is, or None. $VERILATOR wins."""
    return os.environ.get("VERILATOR") or shutil.which("verilator")


def arguments(design):
    """The options to check a design. Packages come first: Verilator reads the files in order."""
    files = [f for f in design.with_packages(*design.files) if f in design.files]
    found = ["--lint-only", "-Wall", "-Wno-fatal", "--timing"]
    if len(design.tops) == 1:
        found += ["--top-module", design.tops[0].module]
    else:
        found.append("-Wno-MULTITOP")
    found += [f"-D{d}" for d in design.defines]
    found += [f"-I{Path(d).resolve()}" for d in design.incdirs]
    return found + files


def read(output):
    """The Reports in what Verilator printed."""
    found = []
    for line in output.splitlines():
        if m := _FIRST.match(line):
            kind, code, file, number, text = m.groups()
            if _SUMMARY.search(text) and not file:
                continue
            found.append(Report(code or "", kind == "Error", (file, int(number)) if file else None, text.strip()))
        elif found and (m := _MORE.match(line)):
            if at := _INSTANCE.match(m[1]):
                found[-1].instance = at[1]
            elif not m[1].startswith(("For ", "Use ")):
                found[-1].text += f". {m[1]}"
    return found


class Checker(QObject):
    done = pyqtSignal(object, list, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = self._folder = None

    @property
    def running(self):
        return self._process is not None

    def start(self, design):
        self.cancel()
        verilator = program()
        if not verilator:
            return False
        self._folder = QTemporaryDir()
        folder, options = Path(self._folder.path()), arguments(design)
        missing = stubs(design)                  # without these, Verilator stops at the first one
        if missing:
            (folder / "stubs.sv").write_text(missing, encoding="utf-8")
            options.append("stubs.sv")
        process = self._process = QProcess(self)
        process.setWorkingDirectory(str(folder))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.finished.connect(lambda code, status: self._finished(
            design, code, status == QProcess.ExitStatus.NormalExit))
        process.errorOccurred.connect(lambda error: error == QProcess.ProcessError.FailedToStart
                                      and self._finished(design, 0, False, process.errorString()))
        process.start(verilator, options)
        return True

    def cancel(self):
        process, self._process = self._process, None
        if process is not None:
            process.blockSignals(True)
            process.kill()
            process.waitForFinished(2000)
            process.deleteLater()

    def _finished(self, design, code, ok, problem=""):
        process, self._process = self._process, None
        output = bytes(process.readAll()).decode(errors="replace")
        process.deleteLater()
        found = [r for r in read(output) if not r.where or Path(r.where[0]).name != "stubs.sv"]
        errors = [r for r in found if r.error]
        if not ok:
            problem = problem or "it crashed"
        elif errors and not any(r.where for r in errors):
            problem = errors[0].text             # such as an option that an old version does not have
        elif code and not errors:
            problem = output.strip()[-300:] or f"it ended with code {code}"
        self.done.emit(design, [r for r in found if r.where], problem)

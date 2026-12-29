"""Compiles one module with Yosys, if that is installed, and returns its netlist.

    compiler = Compiler()
    compiler.done.connect(...)           # model.Module, netlist from Yosys's JSON, note
    compiler.failed.connect(...)         # model.Module, reason
    compiler.start(module)               # as a schematic; or compiler.start(module, GATES)
    compiler.output("adders.json")       # when done: another netlist that the script wrote
    compiler.locate(name)                # the real path of a file that the netlist names

The whole design is elaborated, so that the module gets the parameters and interfaces of its place in
it. If other code stops that, the module is compiled alone where this gives the same result.
"""
import functools
import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QTemporaryDir, pyqtSignal

from model import K, Module, _children

NOT_FOUND = """This needs Yosys 0.67 or later. Either install it in the Python that runs this program:

    "{python}" -m pip install yowasp-yosys

or in a .venv folder beside bajic.py, or install Yosys itself (for example: brew install yosys). $YOSYS can name the program to use.""".format(python=sys.executable)

# Registers with their enables and resets, constants removed, and each memory as one cell. This is
# `opt` without opt_merge, which would draw two registers that hold the same value as one.
_TIDY = """opt_expr -mux_bool
opt_muxtree
opt_reduce
opt_dff
opt_clean
"""
SCHEMATIC = """read_slang -f options.f
cd {name}
proc
""" + 3 * _TIDY + """memory_collect
opt_clean
write_json -selected netlist.json
"""

# The module with everything below it, as simple gates and one-bit registers. State machines keep their
# encoding, so that registers can be found in the source. Large memories stay whole: as registers
# they would take minutes and say nothing, because a chip has RAM for them. "cd" is for its message
# if there is no such module.
_SIMPLE = """read_slang -f options.f
cd {name}
cd ..
synth -run begin:fine -nofsm -flatten -top {name}
opt -fast -full
select -set small t:$mem_v2 r:SIZE<=64 %i r:WIDTH<=128 %i
memory_map @small
opt -undriven -fine
techmap
opt -fast
"""
GATES = _SIMPLE + """abc -g cmos2
opt -fast
opt_clean
cd {name}
write_json -selected netlist.json
"""

# The same with the cells of a library: liberty.Library.files(). Mapping can lose the names of
# registers, so these are written before it. registers.ys maps those that the library has.
_MAP = """script registers.ys
opt -fast
abc -genlib cells.genlib
opt_clean
cd {name}
"""
CELLS = _SIMPLE + """cd {name}
select t:$_*FF*_ t:$_*LATCH*_ t:$_SR_*_ w:*
write_json -selected registers.json
select -clear
cd ..
design -save simple
""" + _MAP + "write_json -selected netlist.json\n"
# Full adders make multipliers smaller, but not every adder, so the module is mapped with and
# without them. They must be found after constants are removed, or many add a constant 0.
ADDERS = CELLS + """design -load simple
read_verilog -lib -nooverwrite cells.v
extract_fa -fa
opt_clean
techmap -map adder.v t:$fa
techmap
opt -fast
""" + _MAP + "write_json -selected adders.json\n"

# The Python build of Yosys sees an empty folder in place of /tmp. It gets the real one with this name.
_TMP, _TMP_NAME = "/tmp", "/bajic-tmp"


def programs():
    """The ways to start Yosys, best first: [[program, argument, ...]]."""
    found = []
    if os.environ.get("YOSYS"):
        found.append([os.environ["YOSYS"]])
    if shutil.which("yosys"):
        found.append([shutil.which("yosys")])
    if importlib.util.find_spec("yowasp_yosys"):
        found.append([sys.executable, "-c", "import sys, yowasp_yosys as y; "
                                            "sys.exit(y.run_yosys(sys.argv[1:]))"])
    # The viewer may run in another environment than the one Yosys was installed in.
    here = Path(__file__).resolve().parent
    places = [here / env / script for env in (".venv", "venv")
              for script in ("bin/yowasp-yosys", "Scripts/yowasp-yosys.exe")]
    places.append(shutil.which("yowasp-yosys"))
    return found + [[str(p)] for p in places if p and Path(p).is_file()]


def _quote(text):
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _overridden(instance):
    return [p for p in instance.body
            if p.kind in (K.Parameter, K.TypeParameter) and p.isOverridden and not p.isLocalParam]


def can_stand_alone(module):
    """Whether compiling the module by itself gives the same netlist as in the design.

    Not with type parameters or with an interface that has parameters: they cannot be passed on."""
    if any(p.kind == K.TypeParameter for p in _overridden(module.symbol)):
        return False
    for port in module.symbol.body.portList:
        if port.kind == K.InterfacePort:
            actual = (port.connection or (None,))[0]
            if actual is None or actual.kind != K.Instance or _overridden(actual):
                return False
    return True


def stubs(design):
    """Empty modules for the ones whose source is missing. Port directions are a guess."""
    missing = {}                 # module name -> (parameter names, {port: (direction, width)})

    def visit(symbol):
        unknown = []
        for s in _children(symbol.body):
            if s.kind == K.UninstantiatedDef:
                unknown.append(s)
            else:
                visit(s)
        if not unknown:
            return
        boxes = {b.id: b for b in Module(design, symbol).contents(True).boxes}
        for s in unknown:
            params, ports = missing.setdefault(s.definitionName, ({}, {}))
            values = getattr(s.syntax.parent, "parameters", None) if s.syntax is not None else None
            for i, p in enumerate(getattr(values, "parameters", None) or ()):
                if hasattr(p, "name") or hasattr(p, "expr"):
                    params[p.name.valueText if hasattr(p, "name") else f"P{i + 1}"] = None
            pins = boxes[s.hierarchicalPath].pins if s.hierarchicalPath in boxes else []
            for i, c in enumerate(s.portConnections):
                name = s.portNames[i] or f"port_{i + 1}"
                expr = getattr(c, "expr", None)
                width = expr.type.bitstreamWidth if expr is not None else 0
                out = i < len(pins) and pins[i].dir == "out"
                was = ports.get(name, (False, 1))
                ports[name] = (was[0] or out, max(was[1], width))
    for top in design.tops:
        visit(top.symbol)

    text = ""
    for name, (params, ports) in missing.items():
        shown = f" #({', '.join(f'parameter {p} = 0' for p in params)})" if params else ""
        pins = ", ".join(f"{'output' if out else 'input'} logic [{width - 1}:0] {port}"
                         for port, (out, width) in ports.items())
        text += f"(* blackbox *) module {name}{shown} ({pins}); endmodule\n"
    return text


def _mounts(folder):
    """$YOWASP_MOUNT: the folders that the Python build sees. As without it, but with _TMP_NAME, and with
    the working `folder` as the root, because relative names start there."""
    places = [f"/={folder}", f"{_TMP_NAME}={_TMP}"]
    for d in sorted(os.scandir("/"), key=lambda d: d.name):
        if d.path != _TMP and d.is_dir() and os.access(d.path, os.R_OK | os.X_OK) and not set(d.name) & set(":="):
            places.append(f"{d.path}={d.path}")
    return ":".join(places)


def _needs_mounts(program, design, folder):
    """Whether this is the Python build, and it would not find files of the design."""
    return ("yowasp" in " ".join(program) and "YOWASP_MOUNT" not in os.environ and ":" not in folder
            and any(str(p).startswith(_TMP + "/") or str(p) == _TMP
                    for p in [*design.files, *(Path(d).resolve() for d in design.incdirs)]))


def options(module, alone=False, rename=str):
    """The slang options that read the design, one on each line. `rename(path)`: its name for Yosys."""
    design = module.design
    top = module.module if alone else module.path.split(".")[0]
    lines = ["--threads 1",              # the build of Yosys for Python has no threads
             "--best-effort-hierarchy", "--allow-toplevel-iface-ports",
             "--ignore-timing", "--ignore-initial", "--ignore-assertions", f"--top {_quote(top)}"]
    if design.single_unit:
        lines.append("--single-unit")
    if alone:
        lines += [f"-G {_quote(f'{name}={value}')}" for name, value in module.overrides().items()]
    lines += [f"-D {_quote(d)}" for d in design.defines]
    lines += [f"-I {_quote(rename(Path(d).resolve()))}" for d in design.incdirs]
    lines += [_quote(rename(f)) for f in design.files]
    return "\n".join(lines) + "\n"


def _renamed(path):
    """The name of a file for the Python build, if it has _mounts()."""
    path = str(path)
    return _TMP_NAME + path[len(_TMP):] if path == _TMP or path.startswith(_TMP + "/") else path


def source_file(design, name, folder):
    """The real path of a file as Yosys names it: relative to the `folder` it ran in, or without the
    leading slash if it is the Python build."""
    if os.path.isabs(name):
        return name
    whole = "/" + name
    if whole.startswith(_TMP_NAME + "/"):
        whole = _TMP + whole[len(_TMP_NAME):]
    beside = os.path.normpath(os.path.join(folder, name))
    if whole in design.files or beside not in design.files and not name.startswith(".."):
        return whole
    return beside


def _reason(design, output, locate):
    """The errors in Yosys's output, with full file names."""
    lines = [line for line in dict.fromkeys(output.splitlines()) if "ERROR" in line]
    if len(lines) > 1:
        lines = [line for line in lines if "see full log for details" not in line]

    def short(m):
        return Path(m[1]).name if locate(m[1]) in design.files else m[1]
    lines = [re.sub(r"^(.+?)(?=:\d)", short, line) for line in lines]
    more = f"\n… and {len(lines) - 8} more" if len(lines) > 8 else ""
    return "\n".join(lines[:8]) + more or output.strip()[-1000:] or "Yosys stopped without a message"


class Compiler(QObject):
    done = pyqtSignal(object, object, str)
    failed = pyqtSignal(object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = self._folder = None
        self.script = SCHEMATIC
        self._stubs = (None, "")                 # for which design, text
        self.locate = str

    @property
    def running(self):
        return self._process is not None

    def start(self, module, script=SCHEMATIC, files=None):
        """Compile a module; stops a compilation that is still running.

        `files`: what the script reads, {file name: text}."""
        self.cancel()
        self.script, self._files = script, files or {}
        self._programs = programs()
        if not self._programs:
            self.failed.emit(module, NOT_FOUND)
            return
        self._why = None                         # why the whole design did not compile
        self._run(module, alone=False)

    def cancel(self):
        process, self._process = self._process, None
        if process is not None:
            process.blockSignals(True)
            process.kill()
            process.waitForFinished(2000)
            process.deleteLater()

    def output(self, name):
        """A netlist that the last script wrote. OSError or ValueError if it cannot be read."""
        text = (Path(self._folder.path()) / name).read_text(encoding="utf-8")
        data, = json.loads(text)["modules"].values()
        return data

    def _run(self, module, alone):
        design = module.design
        if self._stubs[0] is not design:
            self._stubs = design, stubs(design)
        self._folder = QTemporaryDir()
        folder = Path(self._folder.path()).resolve()
        self.locate = functools.cache(lambda name: source_file(design, name, str(folder)))
        program, *arguments = self._programs[0]
        mounts = _needs_mounts(self._programs[0], design, str(folder))
        text = options(module, alone, _renamed if mounts else str)
        if self._stubs[1]:
            (folder / "stubs.sv").write_text(self._stubs[1], encoding="utf-8")
            text += "stubs.sv\n"
        for file, content in self._files.items():
            (folder / file).write_text(content, encoding="utf-8")
        name = module.module if alone or "." not in module.path else f"{module.module}${module.path}"
        (folder / "options.f").write_text(text, encoding="utf-8")
        (folder / "script.ys").write_text(self.script.format(name=name), encoding="utf-8")

        process = self._process = QProcess(self)
        process.setWorkingDirectory(str(folder))
        if mounts:
            environment = QProcessEnvironment.systemEnvironment()
            environment.insert("YOWASP_MOUNT", _mounts(folder))
            process.setProcessEnvironment(environment)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.finished.connect(lambda code, status: self._finished(
            module, alone, code == 0 and status == QProcess.ExitStatus.NormalExit))
        process.errorOccurred.connect(
            lambda error: error == QProcess.ProcessError.FailedToStart
            and self._finished(module, alone, False, process.errorString()))
        process.start(program, [*arguments, "-Q", "-q", "-s", "script.ys"])

    def _finished(self, module, alone, ok, problem=""):
        process, self._process = self._process, None
        output = problem or bytes(process.readAll()).decode(errors="replace")
        process.deleteLater()
        if ok:
            try:
                data = self.output("netlist.json")
            except (OSError, ValueError) as e:
                self.failed.emit(module, f"Cannot read what Yosys wrote: {e}")
                return
            note = "compiled alone, because the whole design does not compile" if alone else ""
            self.done.emit(module, data, note)
            return
        if "No such command: read_slang" in output or problem:       # too old, or did not start
            if len(self._programs) > 1:
                self._programs.pop(0)
                self._run(module, alone)
                return
            if not problem:
                output = f"ERROR: {self._programs[0][0]} is too old.\n{NOT_FOUND}"
                self.failed.emit(module, output.removeprefix("ERROR: "))
                return
        if "No such module" in output:           # Yosys made it part of its parent
            self.failed.emit(module, f"Yosys can only compile {module.module} as part of the module "
                             "around it, usually because an interface port names no modport. "
                             "Its logic is included when you choose that module.")
            return
        if alone or "." not in module.path or not can_stand_alone(module):
            self.failed.emit(module, self._why or _reason(module.design, output, self.locate))
            return
        self._why = _reason(module.design, output, self.locate)
        self._run(module, alone=True)

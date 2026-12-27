"""Reads the cells of a chip process from Liberty (.lib) files.

    library = load(["cells.lib"])        # -> Library; ValueError if it cannot be used
    library.files()                      # what Yosys needs of it: {file name: text}

Only names, areas, pins and functions are used. Real files can be hundreds of megabytes of timing tables,
so Yosys gets small files with the cells it can choose from instead.

No Qt in here.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

# In a group: `name : value;`, `name (values);`, the start of a group `name (values) {`, or its end.
_ITEM = re.compile(r'''\s*(?:([\w.]+)\s*:\s*("(?:[^"\\]|\\.)*"|[^;\n{}]*)\s*;?
                         |([\w.]+)\s*\(((?:"(?:[^"\\]|\\.)*"|[^)"])*)\)\s*([{;]?)
                         |([};]))''', re.X)
_BRACE = re.compile(r"[{}]")
_WANTED = {"cell", "pin", "ff", "latch"}
_COMPLEX = {"bus", "bundle", "ff_bank", "latch_bank", "statetable"}      # cells Yosys is not offered
_TOKEN = re.compile(r"\s*([\w.\[\]]+|[!'^*&+|()])")
_MOST_INPUTS = 6                         # of the cells for logic: as many as ABC accepts


# ---- functions, as ("var", name), ("const", 0), ("not", a), ("and", a, b), ("or", a, b), ("xor", a, b)

def parse(text):
    """The function in a string such as "!((A1 & A2) | B)" or "(A1 A2 + B)'"."""
    tokens, at = [], 0
    text = text.strip()
    while at < len(text):
        m = _TOKEN.match(text, at)
        if not m:
            raise ValueError(f"cannot read the function {text}")
        tokens.append(m[1])
        at = m.end()
    tokens.append("")

    def operand():
        token = tokens.pop(0)
        if token == "!":
            return "not", operand()
        if token == "(":
            found = either()
            if tokens.pop(0) != ")":
                raise ValueError(f"cannot read the function {text}")
        elif token in ("0", "1"):
            found = "const", int(token)
        elif re.match(r"\w", token):
            found = "var", token
        else:
            raise ValueError(f"cannot read the function {text}")
        while tokens[0] == "'":
            tokens.pop(0)
            found = "not", found
        return found

    def exclusive():
        found = operand()
        while tokens[0] == "^":
            tokens.pop(0)
            found = "xor", found, operand()
        return found

    def both():
        found = exclusive()
        while tokens[0] in ("*", "&") or re.match(r"[\w!(]", tokens[0]):      # a space is an "and"
            if tokens[0] in ("*", "&"):
                tokens.pop(0)
            found = "and", found, exclusive()
        return found

    def either():
        found = both()
        while tokens[0] in ("+", "|"):
            tokens.pop(0)
            found = "or", found, both()
        return found

    found = either()
    if tokens != [""]:
        raise ValueError(f"cannot read the function {text}")
    return found


def variables(f):
    if f[0] == "var":
        return {f[1]}
    return set().union(*(variables(a) for a in f[1:])) if f[0] != "const" else set()


def table(f, names):
    """The truth table as a number: bit i is the value when names[k] is bit k of i."""
    size = 1 << len(names)
    every = (1 << size) - 1
    if f[0] == "const":
        return every * f[1]
    if f[0] == "var":
        k = names.index(f[1])
        return sum(1 << i for i in range(size) if i >> k & 1)
    values = [table(a, names) for a in f[1:]]
    if f[0] == "not":
        return every ^ values[0]
    a, b = values
    return a & b if f[0] == "and" else a | b if f[0] == "or" else a ^ b


def _genlib(f):
    """The function as ABC reads it: it has no exclusive or."""
    if f[0] == "var":
        return f[1]
    if f[0] == "not":
        return f"!{_genlib(f[1])}"
    a, b = (_genlib(x) for x in f[1:])
    if f[0] == "xor":
        return f"(({a}*!{b})+(!{a}*{b}))"
    return f"({a}{'*' if f[0] == 'and' else '+'}{b})"


# ---- cells

@dataclass
class Cell:
    name: str
    area: float
    inputs: list = field(default_factory=list)
    outputs: dict = field(default_factory=dict)      # name -> function, or None if it has none
    kind: str = "other"              # "gate", "register", "latch", or "other": anything else
    roles: dict = field(default_factory=dict)        # pin -> "clock", "enable", "reset" or "set"
    usable: bool = True              # whether Yosys may choose it
    state: dict = field(default_factory=dict)        # of a register or latch: its attributes
    names: tuple = ()                # what the functions call its value and the inverse of that


@dataclass
class Library:
    name: str
    cells: dict                      # name -> Cell
    nand: Cell                       # the smallest NAND2
    adder: tuple = None              # (Cell, sum pin, whether inverted, carry pin, whether inverted)

    def files(self):
        gates, best = [], {}
        for c in self.cells.values():
            if c.usable and c.kind == "gate" and len(c.outputs) == 1 \
                    and 0 < len(c.inputs) <= _MOST_INPUTS:
                (_, f), = c.outputs.items()
                key = len(c.inputs), table(f, sorted(c.inputs))
                if key not in best or c.area < best[key].area:
                    best[key] = c
        for (n, values), c in best.items():
            (out, f), = c.outputs.items()
            if variables(f) == set(c.inputs):
                delay, phase = _delay(values, n)
                gates.append(f"GATE {c.name} {c.area} {out}={_genlib(f)}; "
                             f"PIN * {phase} 1 999 {delay} 0 {delay} 0\n")
        made = {"registers.ys": self._registers(),
                "cells.genlib": "GATE _ZERO 0 Y=CONST0;\nGATE _ONE 0 Y=CONST1;\n" + "".join(gates),
                "cells.lib": "library(cells) {\n" + "".join(
                    _liberty(c) for c in self.cells.values()
                    if c.usable and c.kind in ("register", "latch")) + "}\n"}
        if self.adder:
            cell, total, inverted, carry, carry_inverted = self.adder
            pins = "".join(f".{p}({w}[i]), " for p, w in zip(cell.inputs, "ABC"))
            made["adder.v"] = f"""module \\$fa (A, B, C, X, Y);
parameter WIDTH = 1;
input [WIDTH-1:0] A, B, C;
output [WIDTH-1:0] X, Y;
genvar i;
generate for (i = 0; i < WIDTH; i = i + 1) begin : bits
wire s, c;
{cell.name} adder ({pins}.{total}(s), .{carry}(c));
assign Y[i] = {'~' * inverted}s;
assign X[i] = {'~' * carry_inverted}c;
end endgenerate
endmodule
"""
            made["cells.v"] = (f"(* blackbox *) module {cell.name} (input {', '.join(cell.inputs)}, "
                               f"output {total}, {carry}); endmodule\n")
        return made


    def _registers(self):
        """Makes the registers and latches of ones that are here, then maps them. Yosys stops at one for
        which that is impossible, so those are not selected; the estimate has a size for them."""
        types, kinds = [], set()
        for c in self.cells.values():
            if not c.usable or c.kind not in ("register", "latch"):
                continue
            flop = c.kind == "register"

            def level(name):
                return "N" if c.state[name][0] == "!" else "P"
            clear, preset = "clear" in c.state, "preset" in c.state
            pins = level("clocked_on" if flop else "enable")
            if clear and preset:
                pins += level("preset") + level("clear")
            elif clear or preset:
                pins += level("clear" if clear else "preset") + "01"[preset]
            enable = flop and c.state["next_state"][0] == "("
            if enable:
                pins += "N" if c.state["next_state"][1] == "!" else "P"
            types.append(f"$_{'DFF' if flop else 'DLATCH'}{'SR' * (clear and preset)}{'E' * enable}"
                         f"_{pins}_")
            kinds.add((flop, clear + preset))
        chosen = ["t:$_DFF_?_", "t:$_DFFE_??_", "t:$_SDFF*"]
        if (True, 1) in kinds or (True, 2) in kinds:
            chosen += ["t:$_DFF_???_", "t:$_DFFE_????_"]
        if (True, 2) in kinds:
            chosen += ["t:$_DFFSR*", "t:$_ALDFF*"]
        if (False, 0) in kinds:
            chosen.append("t:$_DLATCH_?_")
            if (False, 1) in kinds or (False, 2) in kinds:
                chosen.append("t:$_DLATCH_???_")
        if (False, 2) in kinds:
            chosen += ["t:$_DLATCHSR*", "t:$_SR_*"]
        cells = " ".join(f"-cell {t} x" for t in dict.fromkeys(types))
        return (f"dfflegalize {cells} {' '.join(chosen)}\n"
                "dfflibmap -map-only -liberty cells.lib\n")


def _delay(values, n):
    """A guess, only to choose between cells: inverting gates are the fastest, exclusive ors slow."""
    rises = falls = False                # with an input
    for k in range(n):
        for i in range(1 << n):
            if not i >> k & 1:
                low, high = values >> i & 1, values >> (i | 1 << k) & 1
                rises |= high > low
                falls |= high < low
    if rises and falls:
        return 2, "UNKNOWN"
    delay = round(1 + 0.15 * max(n - 2, 0) + 0.6 * rises, 2)
    return delay, "NONINV" if rises else "INV"


def _liberty(cell):
    group = "ff" if cell.kind == "register" else "latch"
    state = " ".join(f'{name} : "{f}";' for name, f in cell.state.items())
    pins = "".join(f"pin({p}) {{ direction : input; "
                   f"{'clock : true; ' * (cell.roles.get(p) == 'clock')}}}\n" for p in cell.inputs)
    pins += "".join(f'pin({p}) {{ direction : output; function : "{f[1]}"; }}\n'
                    for p, f in cell.outputs.items())
    return (f"cell({cell.name}) {{ area : {cell.area};\n"
            f"{group}({', '.join(cell.names)}) {{ {state} }}\n{pins}}}\n")


# ---- reading

@dataclass
class _Group:
    kind: str
    names: list
    values: dict = field(default_factory=dict)
    groups: list = field(default_factory=list)
    skipped: set = field(default_factory=set)


def _skip(text, at):
    """The place after the group whose { is before `at`."""
    depth = 1
    for m in _BRACE.finditer(text, at):
        depth += 1 if m[0] == "{" else -1
        if not depth:
            return m.end()
    raise ValueError("it ends in the middle of a group")


def _read(text, group, at):
    """Fill the group from its text, which starts at `at`; returns where it ends."""
    while True:
        m = _ITEM.match(text, at)
        if not m:
            line = text.count("\n", 0, at) + 1
            raise ValueError(f"cannot read line {line}")
        at = m.end()
        if m[6]:
            if m[6] == "}":
                return at
        elif m[1]:
            group.values[m[1]] = m[2].strip().strip('"')
        elif m[5] == "{":
            if m[3] in _WANTED:
                names = [n.strip().strip('"') for n in m[4].split(",")]
                inner = _Group(m[3], names)
                group.groups.append(inner)
                at = _read(text, inner, at)
            else:
                group.skipped.add(m[3])
                at = _skip(text, at)


def _single(text):
    """(pin, whether inverted) of a function that is one pin, else None."""
    f, inverted = parse(text), False
    while f[0] == "not":
        f, inverted = f[1], not inverted
    return (f[1], inverted) if f[0] == "var" else None


def _cell(group):
    cell = Cell(group.names[0], float(group.values["area"]))
    cell.usable = group.values.get("dont_use") != "true" and cell.area > 0 \
        and not group.skipped & _COMPLEX
    state = None
    for g in group.groups:
        if g.kind != "pin":
            cell.usable &= state is None
            state = g
            continue
        direction = g.values.get("direction", "input")
        for name in g.names:
            if direction == "input":
                cell.inputs.append(name)
                if g.values.get("clock") == "true":
                    cell.roles[name] = "clock"
            elif direction in ("output", "inout"):
                try:
                    f = parse(g.values["function"]) if "three_state" not in g.values else None
                except (KeyError, ValueError):
                    f = None
                cell.outputs[name] = f
                cell.usable &= f is not None and direction == "output"
    if state:
        try:
            cell.kind, cell.usable = _state(cell, state, cell.usable)
        except (KeyError, ValueError):
            cell.usable = False
    elif cell.outputs and not group.skipped & _COMPLEX and all(
            f and variables(f) <= set(cell.inputs) for f in cell.outputs.values()):
        cell.kind = "gate"
    return cell


def _state(cell, group, usable):
    """Find what the pins of a register or latch do: (its kind, whether Yosys can choose it)."""
    kind = "register" if group.kind == "ff" else "latch"
    value, inverse = cell.names = (*group.names, "", "")[:2]
    clock, data = ("clocked_on", "next_state") if kind == "register" else ("enable", "data_in")
    controls = set()
    for name, role in ((clock, "clock" if kind == "register" else "enable"),
                       ("clear", "reset"), ("preset", "set")):
        if name not in group.values:
            continue
        pin = _single(group.values[name])
        if pin:
            cell.state[name] = "!" * pin[1] + pin[0]
            cell.roles[pin[0]] = role
            controls.add(pin[0])
        usable &= pin is not None
    f = parse(group.values[data])
    pins = sorted(variables(f) - {value, inverse})
    usable &= controls | set(pins) == set(cell.inputs) and not controls & set(pins)
    usable &= all(f in (("var", value), ("var", inverse)) for f in cell.outputs.values())
    if len(pins) == 1 and f == ("var", pins[0]):
        cell.state[data] = pins[0]
        return kind, usable
    if kind == "register" and len(pins) == 2:            # perhaps D, or the old value without E
        names = [*pins, value, inverse]
        real = [i for i in range(16) if (i >> 2 & 1) != (i >> 3 & 1)]
        for e, d in (pins, pins[::-1]):
            for on, off in ((e, f"!{e}"), (f"!{e}", e)):
                text = f"({on}&{d})|({off}&{value})"
                if all((table(f, names) ^ table(parse(text), names)) >> i & 1 == 0 for i in real):
                    cell.state[data] = text
                    cell.roles[e] = "enable"
                    return kind, usable
    return kind, False                                   # scan, synchronous reset, ...


def _adder(cells):
    """The smallest full adder."""
    found = None
    for c in cells:
        if not (c.usable and c.kind == "gate" and len(c.inputs) == 3 and len(c.outputs) == 2):
            continue
        what = {}
        for pin, f in c.outputs.items():
            values = table(f, c.inputs)
            for part, odd in (("sum", 0b10010110), ("carry", 0b11101000)):
                if values in (odd, odd ^ 0xFF):
                    what[part] = pin, values != odd
        if len(what) == 2 and (found is None or c.area < found[0].area):
            found = (c, *what["sum"], *what["carry"])
    return found


def load(paths):
    """The Library with the cells of some files, which may each have a part of them."""
    cells, names = {}, []
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise ValueError(f"Cannot read {path}: {e.strerror}") from None
        text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
        text = re.sub(r"\\[ \t\r]*\n", " ", text)
        start = re.search(r'\blibrary\s*\(\s*"?([^")]*?)"?\s*\)\s*\{', text)
        if not start:
            raise ValueError(f"{Path(path).name} is not a Liberty file: it has no library group.")
        top = _Group("library", [start[1]])
        try:
            _read(text, top, start.end())
        except ValueError as e:
            raise ValueError(f"Cannot read {Path(path).name}: {e}.") from None
        names.append(start[1])
        for group in top.groups:
            if group.kind == "cell" and re.fullmatch(r"[\d.eE+-]+", group.values.get("area", "")):
                cells[group.names[0]] = _cell(group)

    def smallest(inputs, values):
        return min((c for c in cells.values() if c.usable and c.kind == "gate"
                    and len(c.inputs) == inputs and len(c.outputs) == 1
                    and table(*c.outputs.values(), c.inputs) == values),
                   key=lambda c: c.area, default=None)
    nand = smallest(2, 0b0111)
    lacking = [what for what, has in (
        ("inverter", smallest(1, 0b01)), ("buffer", smallest(1, 0b10)),     # ABC crashes without
        ("2-input NAND gate", nand),
        ("D flip-flop", any(c.usable and c.kind == "register" for c in cells.values()))) if not has]
    if lacking:
        raise ValueError(f"{' and '.join(names)} has no {' and no '.join(lacking)} that can be used. If "
                         "the cells are divided over several files, choose all of them.")
    return Library(" + ".join(names), cells, nand, _adder(cells.values()))

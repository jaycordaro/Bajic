"""Reads the cells of a chip process from Liberty (.lib) files.

    library = load(["cells.lib"])        # -> Library; ValueError if it cannot be used
    library.files()                      # what Yosys needs of it: {file name: text}

Real files can be hundreds of megabytes of timing tables, so Yosys gets small files with the names, areas, pins and
functions of the cells it can choose from instead. For paths.py, the delays of those that it can choose are read, too.

No Qt in here.
"""
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path

# In a group: `name : value;`, `name (values);`, the start of a group `name (values) {`, or its end.
_ITEM = re.compile(r'''\s*(?:([\w.]+)\s*:\s*("(?:[^"\\]|\\.)*"|[^;\n{}]*)\s*;?
                         |([\w.]+)\s*\(((?:"(?:[^"\\]|\\.)*"|[^)"])*)\)\s*([{;]?)
                         |([};]))''', re.X)
_BRACE = re.compile(r"[{}]")
_WANTED = {"cell", "pin", "ff", "latch", "lu_table_template"}
_TIMING = {"pin", "timing", "cell_rise", "cell_fall", "rise_transition", "fall_transition"}
_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_SENSE = {"positive_unate": {"rise": ("rise",), "fall": ("fall",)}, "negative_unate": {"rise": ("fall",), "fall": ("rise",)}}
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
class Table:
    """A delay, or how long a change takes (slew), by the slew of the input and the load of the output."""
    slews: list                      # ns
    loads: list                      # pF
    values: list                     # ns: a row of all loads for each slew

    def at(self, slew, load):
        """(value, whether the table ends before there). Between its points, and outside, it is a straight line."""
        i, a, far = self._between(self.slews, slew)
        j, b, far_too = self._between(self.loads, load)
        columns = len(self.loads)
        row, step, side = i * columns + j, columns * (len(self.slews) > 1), columns > 1
        v = self.values
        low = v[row] + (v[row + side] - v[row]) * b
        high = v[row + step] + (v[row + step + side] - v[row + step]) * b
        return max(low + (high - low) * a, 0.0), far or far_too

    @staticmethod
    def _between(points, x):
        if len(points) == 1:
            return 0, 0.0, False
        i = min(max(bisect_right(points, x) - 1, 0), len(points) - 2)
        return i, (x - points[i]) / (points[i + 1] - points[i]), x > points[-1]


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
    loads: dict = field(default_factory=dict)        # input pin -> its capacitance in pF, if known
    # (input, output, edge of the output) -> [(edge of the input, Table of the delay, Table of the slew)]. Only for the
    # cells that Yosys can choose, and only where the file has both tables.
    arcs: dict = field(default_factory=dict)


@dataclass
class Library:
    name: str
    cells: dict                      # name -> Cell
    nand: Cell                       # the smallest NAND2
    adder: tuple = None              # (Cell, sum pin, whether inverted, carry pin, whether inverted)
    inverter: Cell = None            # the smallest
    buffer: Cell = None              # the smallest

    def logic(self):
        """The cells for logic that Yosys can choose: {(inputs, truth table): the smallest Cell}."""
        best = {}
        for c in self.cells.values():
            if c.usable and c.kind == "gate" and len(c.outputs) == 1 \
                    and 0 < len(c.inputs) <= _MOST_INPUTS:
                (_, f), = c.outputs.items()
                key = len(c.inputs), table(f, sorted(c.inputs))
                if key not in best or c.area < best[key].area:
                    best[key] = c
        return best

    def timed(self):
        """Whether the library has delays for paths.py."""
        return any(c.arcs for c in self.logic().values())

    def assumptions(self):
        """(slew in ns, load in pF) for the ends of paths, if the user does not say: four of the smallest inverters as
        the load, and what such an inverter makes of a change after some of them."""
        load, slew = 4 * self.inverter.loads.get(self.inverter.inputs[0], 0.001), 0.05
        arcs = [slope for tables in self.inverter.arcs.values() for _, _, slope in tables]
        for _ in range(8 * bool(arcs)):
            slew = max(slope.at(slew, load)[0] for slope in arcs)
        return slew, load

    def files(self):
        gates = []
        for (n, values), c in self.logic().items():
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
    lists: dict = field(default_factory=dict)        # name (values);
    span: tuple = (0, 0)             # of its text


def _skip(text, at):
    """The place after the group whose { is before `at`."""
    depth = 1
    for m in _BRACE.finditer(text, at):
        depth += 1 if m[0] == "{" else -1
        if not depth:
            return m.end()
    raise ValueError("it ends in the middle of a group")


def _read(text, group, at, wanted=_WANTED):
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
            if m[3] in wanted:
                names = [n.strip().strip('"') for n in m[4].split(",")]
                inner = _Group(m[3], names)
                group.groups.append(inner)
                start = at
                at = _read(text, inner, at, wanted)
                inner.span = start, at
            else:
                group.skipped.add(m[3])
                at = _skip(text, at)
        else:
            group.lists[m[3]] = m[4]


def _single(text):
    """(pin, whether inverted) of a function that is one pin, else None."""
    f, inverted = parse(text), False
    while f[0] == "not":
        f, inverted = f[1], not inverted
    return (f[1], inverted) if f[0] == "var" else None


def _numbers(text):
    return [float(n) for n in _NUMBER.findall(text)]


def _units(top):
    """What to multiply times and capacitances with, for ns and pF. Liberty's own defaults are these two."""
    time = re.fullmatch(r"\s*([\d.]+)\s*([munpf]?s)\s*", top.values.get("time_unit", "1ns"))
    load = re.fullmatch(r"\s*([\d.]+)\s*,\s*\"?\s*([np]?f+)\s*\"?\s*",
                        top.lists.get("capacitive_load_unit", "1,pf").lower())
    if not time or not load:
        return None
    return (float(time[1]) * {"s": 1e9, "ms": 1e6, "us": 1e3, "ns": 1, "ps": 1e-3, "fs": 1e-6}[time[2]],
            float(load[1]) * {"nf": 1e3, "pf": 1, "ff": 1e-3}.get(load[2], 1))


def _table(group, templates, units):
    """The Table in a group such as cell_rise, or None if it depends on something else."""
    template = templates.get(group.names[0]) if group.names else None
    values = _numbers(group.lists.get("values", ""))
    of, sizes = {}, []
    for n in ("1", "2", "3"):
        what = template.values.get(f"variable_{n}") if template else None
        if what is None:
            if f"index_{n}" in group.lists:
                return None
            continue
        points = _numbers(group.lists.get(f"index_{n}") or template.lists.get(f"index_{n}", ""))
        which = {"input_net_transition": 0, "input_transition_time": 0, "total_output_net_capacitance": 1}.get(what)
        if which is None or which in of or not points or any(a >= b for a, b in zip(points, points[1:])):
            return None
        of[which] = [p * units[which] for p in points]
        sizes.append(which)
    slews, loads = of.get(0, [0.0]), of.get(1, [0.0])
    if len(values) != len(slews) * len(loads):
        return None
    if sizes == [1, 0]:                          # the other way round
        values = [values[j * len(slews) + i] for i in range(len(slews)) for j in range(len(loads))]
    return Table(slews, loads, [v * units[0] for v in values])


def _arcs(cell, text, templates, units):
    """Fill the delays of a cell from its text."""
    group = _Group("cell", [cell.name])
    _read(text, group, 0, _TIMING)
    for pin in group.groups:
        for t in pin.groups if pin.kind == "pin" else ():
            if t.kind != "timing" or not t.values.get("timing_type", "combinational").startswith("combinational"):
                continue
            tables = {g.kind: _table(g, templates, units) for g in t.groups}
            for edge in ("rise", "fall"):
                delay, slope = tables.get(f"cell_{edge}"), tables.get(f"{edge}_transition")
                if not delay or not slope:
                    continue
                sources = _SENSE.get(t.values.get("timing_sense"), {}).get(edge, ("rise", "fall"))
                for source in t.values.get("related_pin", "").split():
                    for out in pin.names:
                        cell.arcs.setdefault((source, out, edge), []).extend((e, delay, slope) for e in sources)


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
                if _NUMBER.fullmatch(g.values.get("capacitance", "")):
                    cell.loads[name] = float(g.values["capacitance"])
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
    cells, names, texts = {}, [], {}             # texts: cell -> where its delays are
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
        units = _units(top)
        templates = {g.names[0]: g for g in top.groups if g.kind == "lu_table_template"}
        for group in top.groups:
            if group.kind == "cell" and re.fullmatch(r"[\d.eE+-]+", group.values.get("area", "")):
                cell = cells[group.names[0]] = _cell(group)
                if units:
                    cell.loads = {pin: load * units[1] for pin, load in cell.loads.items()}
                    texts[cell.name] = text, group.span, templates, units
                else:
                    cell.loads = {}
                    texts.pop(cell.name, None)

    def smallest(inputs, values):
        return min((c for c in cells.values() if c.usable and c.kind == "gate"
                    and len(c.inputs) == inputs and len(c.outputs) == 1
                    and table(*c.outputs.values(), c.inputs) == values),
                   key=lambda c: c.area, default=None)
    nand = smallest(2, 0b0111)
    inverter, buffer = smallest(1, 0b01), smallest(1, 0b10)
    lacking = [what for what, has in (
        ("inverter", inverter), ("buffer", buffer),     # ABC crashes without
        ("2-input NAND gate", nand),
        ("D flip-flop", any(c.usable and c.kind == "register" for c in cells.values()))) if not has]
    if lacking:
        raise ValueError(f"{' and '.join(names)} has no {' and no '.join(lacking)} that can be used. If "
                         "the cells are divided over several files, choose all of them.")
    library = Library(" + ".join(names), cells, nand, _adder(cells.values()), inverter, buffer)
    for c in [*library.logic().values(), *(library.adder or ())[:1]]:
        if c.name in texts and not c.arcs:
            text, (first, last), templates, units = texts[c.name]
            _arcs(c, text[first:last], templates, units)
    return library

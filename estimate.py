"""Counts what a module becomes as gates, and finds its longest chain of them.

    found = read(data, module, index, locate)     # data: the module in Yosys's JSON -> Estimate
    found = read(..., library, registers)         # the same for a netlist of library cells

The netlist has everything below the module in it: NAND, NOR and NOT gates and one-bit registers, or the
cells of a liberty.Library.

No Qt in here.
"""
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field

from netlist import declarations, places

_GATE = re.compile(r"\$_(NAND|NOR|NOT|AND|OR|XOR|XNOR|ANDNOT|ORNOT|MUX|NMUX|BUF|TBUF)_$")
_LATCH = re.compile(r"\$_(DLATCH|SR)\w*_$")
_REGISTER = re.compile(r"\$_\w*FF\w*_$")
_CLOCKS = {"C", "RD_CLK", "WR_CLK"}
_PINS = {"E": "enable", "R": "reset", "S": "set", "L": "load"}      # of a register or latch

# Areas in NAND2 gates, from the smallest cells of the open Nangate 45 nm library. Others are similar.
_SIZES = {"NOT": 0.67, "TBUF": 2.67}     # the other gates: 1
_FLOP, _LATCH_SIZE = 5.67, 3.33
_ASYNC = 1.0                     # more for an asynchronous reset or set
_SYNC = 1.33                     # an AND gate before the register
_ENABLE = 2.33                   # a mux before the register, unless its clock is gated


@dataclass
class End:
    """Where a chain of gates starts or ends."""
    name: str                        # from the module that was estimated: u_tx.sh[3]
    kind: str                        # register, port, ...
    module: object = None            # model.Module that has the signal, if known
    symbols: list = field(default_factory=list)      # the signal there
    box: str = None                  # path of an instance, if it is a pin of one
    where: tuple = None              # (file, line)


@dataclass
class Estimate:
    module: object
    registers: int = 0
    latches: int = 0
    memory: int = 0                  # bits in memories that are too large to count as registers
    gates: int = 0
    area: float = 0                  # in NAND2 gates, with registers, but not large memories
    gated_area: float = 0            # the same if clock gating replaces the enables of registers
    depth: int = 0                   # gates in the longest chain; None if they form a loop
    start: End = None
    end: End = None
    missing: list = field(default_factory=list)      # modules without source
    note: str = ""
    # Only with a library, for which `gates` are the cells between registers:
    library: object = None
    square: float = 0                # area of all cells, in the library's unit: µm²
    cells: list = field(default_factory=list)        # [(name, count, area of these)], largest first
    adders: int = 0                  # full adders among the gates
    replaced: int = 0                # cells that the library lacks, with an estimated area


def _number(value):
    return int(value, 2) if isinstance(value, str) else value


class _Reader:
    def __init__(self, data, module, index, locate, library, registers):
        self.data, self.module, self.index, self.locate = data, module, index, locate
        self.library = library
        self.names = self._names(data)
        # The registers before they became library cells, which have the same names as those.
        self.before = registers and registers["cells"]
        self.names_before = registers and self._names(registers)
        self.declared = declarations(data) | (declarations(registers) if registers else set())

    @staticmethod
    def _names(data):
        names = defaultdict(list)                # bit -> [(signal, "[index]")]
        for name, n in data["netnames"].items():
            if n.get("hide_name"):
                continue
            size, first = len(n["bits"]), n.get("offset", 0)
            for i, bit in enumerate(n["bits"]):
                at = first + (size - 1 - i if n.get("upto") else i)
                names[bit].append((name, f"[{at}]" if size > 1 or first else ""))
        return names

    def read(self):
        out = Estimate(self.module, library=self.library)
        counts = defaultdict(lambda: [0, 0.0])       # cell of the library -> number, area
        starts = {}                  # bit -> how to describe it: arguments of _end
        ends = []                    # (bit, arguments of _end)
        enables = 0
        driver, gates = {}, {}       # bit -> gate; gate -> (its input bits, its output bits)
        for name, port in self.data["ports"].items():
            for bit in port["bits"]:
                if port["direction"] != "output":
                    starts[bit] = ("port", name, bit)
                if port["direction"] != "input":
                    ends.append((bit, ("port", name, bit)))
        for name, cell in self.data["cells"].items():
            kind = cell["type"]
            if kind in ("$scopeinfo", "_ZERO", "_ONE"):      # the last two: constants from ABC
                continue
            known = self.library and self.library.cells.get(kind)
            directions = cell.get("port_directions", {})
            pins = [(pin, ("output" if pin in known.outputs else "input") if known
                     else directions.get(pin, "input"), bits)
                    for pin, bits in cell["connections"].items()]
            gate = _GATE.match(kind)
            before = out.area
            if known:
                counts[kind][0] += 1
                counts[kind][1] += known.area
                out.registers += known.kind == "register"
                out.latches += known.kind == "latch"
            if gate or known and known.kind == "gate":
                out.gates += 1
                if gate:
                    out.area += _SIZES.get(gate[1], 1)
                    self._replace(out, counts, kind, before)
                elif self.library.adder and self.library.adder[0] is known:
                    out.adders += 1
                gates[name] = ([b for _, d, bits in pins if d == "input" for b in bits],
                               [b for _, d, bits in pins if d != "input" for b in bits])
                driver.update(dict.fromkeys(gates[name][1], name))
                continue
            if known:
                pass
            elif _REGISTER.match(kind):
                out.registers += 1
                out.area += _FLOP + self._extras(cell)
                if self.library:
                    out.area += _ENABLE * ("E" in cell["connections"])
                else:
                    enables += "E" in cell["connections"]
            elif _LATCH.match(kind):
                out.latches += 1
                out.area += _LATCH_SIZE + self._extras(cell)
            elif kind == "$mem_v2":
                out.memory += _number(cell["parameters"]["SIZE"]) * \
                    _number(cell["parameters"]["WIDTH"])
            elif not kind.startswith("$") and kind not in out.missing:
                out.missing.append(kind)
            self._replace(out, counts, kind, before)
            for pin, direction, bits in pins:
                for bit in bits:
                    if direction != "input":
                        starts[bit] = ("cell", name, pin)
                    if direction != "output" and not self._is_clock(known, pin):
                        ends.append((bit, ("cell", name, pin)))
        out.gated_area = out.area
        out.area += enables * _ENABLE
        if self.library:
            out.cells = sorted(((name, n, area) for name, (n, area) in counts.items()),
                               key=lambda c: (-c[2], c[0]))
            out.square = sum(area for _, _, area in out.cells)
            out.area = out.gated_area = out.square / self.library.nand.area
        self._longest(out, starts, ends, driver, gates)
        return out

    def _replace(self, out, counts, kind, before):
        """Count a cell that the library lacks, by the area that was just added for it."""
        if self.library and out.area > before:
            out.replaced += 1
            counts[kind][0] += 1
            counts[kind][1] += (out.area - before) * self.library.nand.area

    @staticmethod
    def _is_clock(known, pin):
        return known.roles.get(pin) == "clock" if known else pin in _CLOCKS

    @staticmethod
    def _extras(cell):
        """The area for the resets and sets of a register or latch."""
        each = _SYNC if cell["type"].startswith("$_SDFF") else _ASYNC
        return each * sum(pin in cell["connections"] for pin in ("R", "S", "L"))

    def _longest(self, out, starts, ends, driver, gates):
        users, waiting = defaultdict(list), {}
        for g, (inputs, _) in gates.items():
            before = {driver[b] for b in inputs if b in driver}
            waiting[g] = len(before)
            for d in before:
                users[d].append(g)
        depth, slowest = {}, {}                  # gate -> gates up to it, its latest input bit
        ready = deque(g for g, n in waiting.items() if not n)
        while ready:
            g = ready.popleft()
            inputs = [b for b in gates[g][0] if isinstance(b, int)]
            slowest[g] = max(inputs, key=lambda b: depth.get(driver.get(b), 0), default=None)
            depth[g] = 1 + depth.get(driver.get(slowest[g]), 0)
            for u in users[g]:
                waiting[u] -= 1
                if not waiting[u]:
                    ready.append(u)
        if len(depth) < len(gates):
            out.depth = None
            return
        chains = [(depth[driver[b]], b, e) for b, e in ends if b in driver]
        if not chains:
            return
        out.depth, bit, end = max(chains, key=lambda c: c[0])
        out.end = self._end(*end)
        while bit in driver:
            bit = slowest[driver[bit]]
        if bit in starts:
            out.start = self._end(*starts[bit])

    # ---- describing the ends
    def _end(self, what, name, detail):
        if what == "port":
            index = next((i for n, i in self.names[detail] if n == name), "")
            return self._signal([(name, index)], "port")
        cell = self.data["cells"][name]
        kind, where = cell["type"], self._where(cell["attributes"].get("src", ""))
        known = self.library and self.library.cells.get(kind)
        if not kind.startswith("$") and not (known and known.kind in ("register", "latch")):
            path = f"{self.module.path}.{name}"
            return End(f"{name}.{detail}", f"pin of {kind}" + ", which has no source" * (not known),
                       self._owner(name)[0], box=path, where=where)
        if kind == "$mem_v2":
            return self._signal([(cell["parameters"]["MEMID"].lstrip("\\"), "")], "memory", where)
        latch = known.kind == "latch" if known else _LATCH.match(kind)
        word = "latch" if latch else "register"
        role = known.roles.get(detail) if known else _PINS.get(detail)
        if role:
            word = f"{role} of {word}"
        names = self.names
        if self.before and name in self.before:
            cell, names = self.before[name], self.names_before
            where = where or self._where(cell["attributes"].get("src", ""))
        outputs = known.outputs if known and names is self.names else ("Q",)
        held = [n for q in outputs for b in cell["connections"].get(q, ()) for n in names[b]]
        return self._signal(held, word, where)

    def _owner(self, name):
        """(module, name in it) of a signal that is given by its path from the estimated module."""
        steps = name.split(".")
        for n in range(len(steps) - 1, 0, -1):
            found = self.module.design.find(".".join([self.module.path, *steps[:n]]))
            if found is not None and not found.symbol.isInterface:
                return found, ".".join(steps[n:])
        return self.module, name

    def _signal(self, names, kind, where=None):
        """The End for a bit with some names: the one in the module whose code is at `where`."""
        best = None
        for name, index in names:
            module, inside = self._owner(name)
            here = False
            if where:
                file, first, last = self.module.design.extent(module.symbol.definition)
                here = file == where[0] and first <= where[1] <= last
            rank = (not here, name.count("."), len(name))
            if best is None or rank < best[0]:
                best = rank, name + index, module, inside
        if best is None:
            return End("a signal without a name", kind, where=where)
        _, shown, module, inside = best
        # One word of a memory, mem[3], is found as the whole memory.
        symbols = self.index.signals(module, inside) or \
            self.index.signals(module, re.sub(r"(\[[^\]]*\])+$", "", inside))
        if where is None and symbols:
            where = self.module.design.locate(symbols[0].location)
        return End(shown, kind, module, symbols, where=where)

    def _where(self, src):
        """The first of the places() that is in the design, or None."""
        return next(((self.locate(file), line) for file, line in places(src, self.declared)
                     if self.locate(file) in self.module.design.files), None)


def read(data, module, index, locate=lambda file: file, library=None, registers=None):
    """`index`: the design's SourceIndex. `locate(file)`: the real path of a file. `registers`: the
    netlist from before the registers became cells of the library."""
    return _Reader(data, module, index, locate, library, registers).read()

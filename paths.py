"""Finds the longest paths through the gates of an estimate, by their number or by their delay.

    paths = Paths(gates, starts, ends, loads, describe, signal)      # estimate.read() makes it: Estimate.paths
    paths.by_cells()                         # -> [Path], the most gates in a row first
    paths.by_delay(slew, load, buffer)       # -> [Path], the slowest first, with the tables of a liberty.Library

A path goes from a register or port to the next one, through gates only. There is one for each signal that paths end
at: the worst for any of its bits.

Delays are in ns and capacitances in pF. They are what the tables of the library say for each cell with the slew that
the cell before gives it, and the pins that it drives as its load. Wires have none. What starts a path has the assumed
`slew`, and the assumed `load` stands for each output port, memory and module without source. If a cell has no table,
the path through it is incomplete: its delay is only what is known of it, and it is ranked after the others.

The netlist has no buffers, so one small cell may drive hundreds of pins, which no chip has. With a `buffer`, a
liberty.Cell, a cell drives them through a tree of these with up to 8 loads each, where that is faster.

No Qt in here.
"""
import math
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field

MOST = 50                        # paths in a list
_DESCRIBED = 3000                # ends that are looked at for these
EDGES = ("rise", "fall")
BRANCHES = 8                     # loads of a buffer


@dataclass
class Gate:
    kind: str                    # name of the cell
    inputs: dict                 # pin -> bit; a constant is a string
    outputs: dict
    cell: object = None          # liberty.Cell


@dataclass
class Step:
    """A gate on a path."""
    gate: str
    kind: str
    pin: str                     # where the path enters
    out: str                     # and leaves
    signal: object = None        # estimate.End of what it drives, if that has a name
    fanout: int = 0              # pins that it drives
    # Only if ranked by delay:
    edge: str = ""               # of its output
    delay: float = None          # None: the library does not say
    total: float = 0             # up to its output
    slew: float = 0              # of its output
    load: float = 0
    buffers: int = 0             # that were assumed after it, one after the other; `delay` and `slew` include them
    outside: bool = False        # the tables end before this slew or load, and were continued in a straight line


@dataclass
class Path:
    start: object                # estimate.End, or None
    end: object
    steps: list = field(default_factory=list)
    delay: float = None          # None if ranked by cells
    missing: int = 0             # cells without a delay
    others: int = 0              # more bits of the same signal that were found

    @property
    def outside(self):
        return sum(s.outside for s in self.steps)


class Paths:
    def __init__(self, gates, starts, ends, loads, describe, signal):
        """`gates`: {name: Gate}. `starts`: {bit: arguments of describe}. `ends`: [(bit, arguments)]. `loads`: {bit:
        [capacitance, or None if unknown, of each pin and port that takes it]}. `describe(*arguments)` -> estimate.End,
        `signal(bit)` -> the same, or None."""
        self.gates, self.starts, self.ends, self.loads = gates, starts, ends, loads
        self._describe, self._signal = describe, signal
        self.driver = {b: (g, pin) for g, gate in gates.items() for pin, b in gate.outputs.items()}
        self._sort()

    def _sort(self):
        """Put the gates in an order in which each comes after those that drive it, and count the longest chains."""
        users, waiting = defaultdict(list), {}
        for g, gate in self.gates.items():
            before = {self.driver[b][0] for b in gate.inputs.values() if b in self.driver}
            waiting[g] = len(before)
            for d in before:
                users[d].append(g)
        self.order, self._depth, self._latest = [], {}, {}       # gate -> gates up to it, its latest input pin
        ready = deque(g for g, n in waiting.items() if not n)
        while ready:
            g = ready.popleft()
            pins = [(self.depth_of(b), p) for p, b in self.gates[g].inputs.items() if isinstance(b, int)]
            most, self._latest[g] = max(pins, key=lambda x: x[0], default=(0, None))
            self._depth[g] = 1 + most
            self.order.append(g)
            for u in users[g]:
                waiting[u] -= 1
                if not waiting[u]:
                    ready.append(u)
        # The others are in a loop, or after one. Nothing is said about paths to these.
        self.looped = len(self.gates) - len(self.order)

    def depth_of(self, bit):
        return self._depth.get(self.driver[bit][0], 0) if bit in self.driver else 0

    def _ends(self):
        """Those that gates drive, unless there is a loop before them."""
        return [(b, e) for b, e in self.ends if b in self.driver and self.driver[b][0] in self._depth]

    def _choose(self, found, make):
        """The Paths for [(rank, bit, end, detail)], highest first, with one for each signal."""
        chosen = {}
        for _, bit, end, detail in sorted(found, key=lambda f: f[0], reverse=True)[:_DESCRIBED]:
            shown = self._describe(*end)
            key = re.sub(r"(\[[^\]]*\])+$", "", shown.name), shown.kind
            if key in chosen:
                chosen[key].others += 1
            elif len(chosen) < MOST:
                chosen[key] = make(bit, shown, detail)
        return list(chosen.values())

    def _start(self, bit):
        return self._describe(*self.starts[bit]) if bit in self.starts else None

    # ---- by the number of gates
    def by_cells(self):
        def make(bit, end, _):
            steps = []
            while bit in self.driver:
                g, out = self.driver[bit]
                gate, pin = self.gates[g], self._latest[g]
                steps.append(Step(g, gate.kind, pin or "", out, self._signal(bit), len(self.loads[bit])))
                bit = gate.inputs.get(pin)
            return Path(self._start(bit), end, steps[::-1])
        return self._choose([(self.depth_of(b), b, e, None) for b, e in self._ends()], make)

    # ---- by delay
    def by_delay(self, slew, load, buffer=None):
        """The complete paths, and after them the incomplete ones."""
        times = self._times(slew, load, buffer)
        complete, incomplete = [], []
        for bit, end in self._ends():
            for found, which in ((complete, 0), (incomplete, 1)):
                at = [(times[bit, edge][which], edge) for edge in EDGES if times[bit, edge][which]]
                if at:
                    best, edge = max(at, key=lambda t: t[0][0])
                    found.append((best[0], bit, end, (edge, which)))

        def make(bit, end, detail):
            (edge, which), steps = detail, []
            total, _, missing = times[bit, edge][which][:3]
            while bit in self.driver:
                at, slope, _, before, delay, outside, buffers = times[bit, edge][which]
                g, out = self.driver[bit]
                pin, edge_in, which_in = before
                steps.append(Step(g, self.gates[g].kind, pin, out, self._signal(bit), len(self.loads[bit]), edge, delay,
                                  at, slope, self._load(bit, load), buffers, outside))
                bit, edge, which = self.gates[g].inputs[pin], edge_in, which_in
            return Path(self._start(bit), end, steps[::-1], total, missing)
        return self._choose(complete, make) + self._choose(incomplete, make)

    def _load(self, bit, assumed):
        return sum(assumed if c is None else c for c in self.loads[bit])

    @staticmethod
    def _tree(pins, charge, buffer):
        """(what the cell itself drives, [what a buffer of each level drives, from the cell on])."""
        own, levels = sum(buffer.loads.values()), []
        while pins > BRANCHES:
            count = math.ceil(pins / BRANCHES)
            levels.insert(0, charge / count)
            pins, charge = count, count * own
        return charge, levels

    @staticmethod
    def _through(at, delay, slope, charge, levels, edge, buffer):
        """(delay, slew, outside, buffers) of a cell that is entered with the slew `at`, and the buffers after it."""
        (d, far), (s, far_too) = delay.at(at, charge), slope.at(at, charge)
        far |= far_too
        for each in levels:
            _, delay, slope = buffer.arcs[(*buffer.inputs, *buffer.outputs, edge)][0]
            (more, a), (s, b) = delay.at(s, each), slope.at(s, each)
            d, far = d + more, far or a or b
        return d, s, far, len(levels)

    def _times(self, slew, load, buffer):
        """{(bit, edge): (the latest complete arrival, the latest incomplete one)}, each None or
        (delay, slew, cells without a delay, (input pin, its edge, which of the two there), delay here, outside,
        buffers)."""
        if buffer and not all((*buffer.inputs, *buffer.outputs, e) in buffer.arcs for e in EDGES):
            buffer = None
        start = ((0.0, slew, 0, None, None, False, 0), None)
        times = defaultdict(lambda: start)
        for g in self.order:
            gate = self.gates[g]
            for out, bit in gate.outputs.items():
                charge = self._load(bit, load)
                ways = [(charge, [])]
                if buffer and len(self.loads[bit]) > BRANCHES:
                    ways.append(self._tree(len(self.loads[bit]), charge, buffer))
                for edge in EDGES:
                    best = [None, None]
                    for pin, source in gate.inputs.items():
                        if not isinstance(source, int):
                            continue
                        arcs = gate.cell.arcs.get((pin, out, edge), ()) if gate.cell else ()
                        for edge_in, delay, slope in arcs or [(e, None, None) for e in EDGES]:
                            for which, at in enumerate(times[source, edge_in]):
                                if at is None:
                                    continue
                                if delay is None:
                                    new = (at[0], slew, at[2] + 1, (pin, edge_in, which), None, False, 0)
                                else:
                                    d, s, far, levels = min(self._through(at[1], delay, slope, *way, edge, buffer)
                                                            for way in ways)
                                    new = (at[0] + d, s, at[2], (pin, edge_in, which), d, far, levels)
                                kind = new[2] > 0
                                if best[kind] is None or new[0] > best[kind][0]:
                                    best[kind] = new
                    # Without an input that changes, such as a gate with only constants, nothing arrives.
                    times[bit, edge] = tuple(best)
        return times

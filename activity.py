"""Finds out how much the signals of a design change in a recording.

    activity = Activity(link, clocks)
    activity.stuck                       # list of Stuck: signals that never change, those to look at first
    activity.busy                        # list of Item, the one with the most toggles first
    activity.idle                        # list of Idle: registers clocked more often than they change
    activity.modules                     # list of Part, the instance with the most toggles first

A toggle is one bit that goes from 0 to 1 or back. X and Z are left out: from 0 over X to 1 is one toggle.
The signals of a wire that goes through ports count once, where it is driven.

What is found is about one recording. A signal that never changes in it may do so in another.

No Qt in here.
"""
from collections import deque
from dataclasses import dataclass, field
from functools import reduce
from itertools import repeat
from operator import ne, or_, xor

from pyslang import ast

from clocks import S, _bare, _count
from model import K, X, _flatten, _members
from tracing import _key, _overlap, _real, _select_name, _size
from waves import show

SLICE = 4096                 # values looked at together

SOURCE, CONSTANT, FOLLOWS, PARTLY = "source", "constant", "follows", "partly"
_ORDER = [SOURCE, PARTLY, FOLLOWS, CONSTANT]


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ one signal

class Count:
    """What one recorded signal did."""

    def __init__(self, wave, masks=()):
        self.wave, self.full = wave, (1 << wave.width) - 1
        self.masks = {self.full, *masks}
        self.toggles = 0                         # bits, all together
        self.changes = dict.fromkeys(self.masks, 0)          # mask -> how often one of its bits changed
        self.toggled = 0                         # the bits that did, as a mask
        self.first = 0                           # the first known value of each bit
        self.known = 0                           # the bits that ever were 0 or 1
        self.unknown = 0                         # and those that ever were X or Z
        self.lost = 0                            # those that were X or Z after they were 0 or 1
        self.last = b""                          # the value at the end

    def read(self, start, end, check=lambda: None):
        self.now = 0                             # the last known value of each bit
        for values in self.wave.between(start, end):
            check()
            if not values:
                continue
            self.last = values[-1:] if isinstance(values, bytes) else values[-1]
            if self.wave.width == 1:
                self._bit(values if isinstance(values, bytes) else b"".join(values))
            else:
                for i in range(0, len(values), SLICE):
                    self._vector(values[i:i + SLICE])
        return self

    def _bit(self, values):
        known = values.translate(None, b"xXzZ")
        self.unknown |= len(known) < len(values)
        # An X behind the first 0 or 1, not one before it.
        after = values if self.known else values.lstrip(b"xXzZ")
        self.lost |= bool(after) and len(known) < len(after)
        if not known:
            return
        if not self.known:
            self.known, self.first = 1, known[0] & 1
            self.now = self.first
        n = (known[0] & 1 != self.now) + sum(map(ne, known, memoryview(known)[1:]))
        self.now = known[-1] & 1
        if n:
            self.toggles += n
            self.toggled = 1
            self.changes[1] += n

    def _vector(self, values):
        if self.known == self.full:
            try:
                new = values if isinstance(values[0], int) else list(map(int, values, repeat(2)))
            except ValueError:                   # has an X or Z
                pass
            else:
                flips = list(map(xor, [self.now, *new], new))
                self.now = new[-1]
                self.toggled |= (any_ := reduce(or_, flips))
                if any_:
                    self.toggles += sum(map(int.bit_count, flips))
                    for m in self.masks:
                        self.changes[m] += sum(map(bool, flips)) if m == self.full else \
                            sum(1 for f in flips if f & m)
                return
        for v in values:
            ones, known = (v, self.full) if isinstance(v, int) else _parse(v, self.full)
            new = known & ~self.known
            self.first |= ones & new
            flips = (ones ^ self.now) & known & self.known
            self.now = self.now & ~known | ones
            self.known |= known
            self.unknown |= self.full & ~known
            self.lost |= self.known & ~known
            if flips:
                self.toggled |= flips
                self.toggles += flips.bit_count()
                for m in self.masks:
                    self.changes[m] += bool(flips & m)

    def edges(self, bit, falling=False):
        """How often one bit rose, or fell. It must be one of the masks."""
        n, first = self.changes[1 << bit], self.first >> bit & 1
        return (n + (first == falling)) // 2


_ONES = bytes.maketrans(b"xXzZ", b"0000")
_KNOWN = bytes.maketrans(b"01xXzZ", b"110000")


def _parse(value, full):
    """(the bits that are 1, the bits that are 0 or 1) of a value as in the file."""
    try:
        return int(value, 2) & full, full
    except ValueError:
        pass
    if not value:
        return 0, 0
    known = int(value.translate(_KNOWN), 2)
    if value[:1] not in b"xXzZ":                 # leading zeros are left out
        known |= full & ~((1 << len(value)) - 1)
    return int(value.translate(_ONES), 2) & known & full, known & full


# ------------------------------------------------------------------ what the GUI sees

@dataclass(eq=False)
class Item:
    """One signal of the design."""
    symbol: object
    path: str
    module: str              # path of the instance that declares it
    bits: int
    parts: list              # [(Count, position of its lowest bit)]: several for an array
    clock: bool = False      # whether it carries a clock
    copy: bool = False       # whether it only is a port's connection to parts of other signals
    cycles: int = 0          # of the clock it belongs to
    toggles: int = 0
    toggled: int = 0         # the bits that did, as a mask

    @property
    def rate(self):
        """Toggles per bit and clock cycle, or None without a clock."""
        return _rate([(self.toggles, self.bits * self.cycles)])

    @property
    def restless(self):
        """Whether it changes more than once in a clock cycle, on average."""
        return bool(self.cycles) and max(c.changes[c.full] for c, _ in self.parts) > self.cycles


@dataclass(eq=False)
class Stuck:
    """A signal, or some bits of one, that never go from 0 to 1 or back."""
    item: Item
    name: str                # its path, with the bits if it is not all of them
    kind: str                # SOURCE, FOLLOWS, CONSTANT or PARTLY
    value: str               # "always 0"
    why: str
    causes: list = field(default_factory=list)       # Items it follows from
    followers: int = 0       # signals that are stuck because of this one alone


@dataclass(eq=False)
class Idle:
    """A register that is clocked although its value stays the same."""
    item: Item
    name: str
    bits: int
    edges: int               # of its clock
    used: float              # the part of them that changed it
    saved: int               # edges that did nothing, times bits
    enabled: bool            # whether the code writes it under a condition only
    hit: object              # tracing.Hit


@dataclass(eq=False)
class Part:
    """An instance, without what is below it."""
    path: str
    module: str              # its name
    signals: int = 0
    toggles: int = 0
    stuck: int = 0           # signals that never change
    room: int = 0            # bits times clock cycles
    clocked: int = 0         # register bits times the edges of their clocks
    saved: int = 0           # the part of that in which the registers stayed the same

    @property
    def rate(self):
        return _rate([(self.toggles, self.room)])

    @property
    def used(self):
        """The part of the clock edges that changed a register, or None without registers."""
        return 1 - self.saved / self.clocked if self.clocked else None


# ------------------------------------------------------------------ the whole design

class Activity:
    def __init__(self, link, clocks, start=None, end=None, progress=lambda part: True):
        """`start`, `end`: the times to look at, all by default. `progress` is called with the part done,
        0 to 1; Cancelled is raised if it answers False."""
        self.link, self.clocks, self.design = link, clocks, link.design
        self.start = link.dump.start if start is None else start
        self.end = link.dump.end if end is None else end
        self.items = {}                          # key -> Item
        self.missing = 0                         # signals that were not recorded
        self.alias = {}                          # key of a port -> key of the signal connected to it
        self._counts = {}                        # id of a wave -> Count
        self._names = {}                         # path of an instance -> name of its module
        self._read = {k for k in clocks.readers} | {
            d.key for b in clocks.blocks for d in [*b.clock, *b.resets]} | clocks.outputs
        self._collect()
        registers = self._registers()
        self._scan(progress)
        self._totals()
        self._find_idle(registers)
        self._find_stuck()
        self._sum_up()

    # ---- which signals there are
    def _collect(self):
        waiting = deque(t.symbol for t in self.design.tops)
        self._testbenches = testbenches = {t.path for t in self.design.tops
                                           if t.has_submodules() and not list(t.symbol.body.portList)}
        while waiting:
            inst = waiting.popleft()
            path = inst.hierarchicalPath
            self._names[path] = inst.definition.name
            for s in _members(inst.body):
                if s.kind == K.Instance:
                    waiting.append(s)
                elif s.kind == K.InstanceArray:
                    waiting.extend(i for i in _flatten(s) if i.kind == K.Instance)
                elif s.kind in (K.Net, K.Variable) and path not in testbenches:
                    self._add(s, path)
        for key in list(self.items):
            if (other := self._connected(key)) is not None:
                self.alias[key] = other
            writes = [w for w in self.clocks.writes.get(key, ()) if w.block.kind != "simulation"]
            self.items[key].copy = bool(writes) and all(
                w.block.word == "port" and w.block.module.path not in testbenches
                and all(d.exact and d.plain for d in w.deps) for w in writes)

    def _add(self, symbol, module):
        key, bits = _key(symbol), _size(symbol.type)
        writes = self.clocks.writes
        if key in self.items or bits == float("inf") or key not in writes and key not in self._read \
                and key not in self.clocks.inputs and key not in self.clocks.boxes:
            return                               # such as the index of a loop
        signals = self.link.signals(symbol)
        if any(s.wave.real for s in signals):
            return
        if sum(s.wave.width for s in signals) != bits:       # none, or not all of it
            self.missing += 1
            return
        parts, at = [], bits
        for s in signals:                        # the leftmost element first
            at -= s.wave.width
            parts.append((self._counts.setdefault(id(s.wave), Count(s.wave)), at))
        path = symbol.hierarchicalPath
        clock = self.clocks.wires.get(path) in self.clocks.domains
        self.items[key] = Item(symbol, path, module, bits, parts, clock)

    def _connected(self, key):
        """The signal that a port hands on, whole and unchanged, or None."""
        writes = [w for w in self.clocks.writes.get(key, ()) if w.block.kind != "simulation"]
        if len(writes) != 1 or writes[0].block.word != "port" or len(writes[0].deps) != 1:
            return None
        w, d = writes[0], writes[0].deps[0]
        other = self.items.get(d.key)
        whole = 0, self.items[key].bits - 1
        if other is None or not d.exact or not d.plain or d.bits != whole or w.bits != whole \
                or other.bits != self.items[key].bits \
                or w.value is not None and _bare(w.value).kind not in (X.NamedValue, X.HierarchicalValue):
            return None
        return d.key

    def real(self, key):
        """The key of the signal that drives this one through ports."""
        seen = set()
        while key in self.alias and key not in seen:
            seen.add(key)
            key = self.alias[key]
        return key

    def _parts(self, item, bits):
        """[(Count, mask, how many bits)] for some bits of a signal."""
        for count, at in item.parts:
            if both := _overlap(bits, (at, at + count.wave.width - 1)):
                n = both[1] - both[0] + 1
                yield count, ((1 << n) - 1) << (both[0] - at), n

    def _registers(self):
        """[(Item, [bits], clock, _Block, _Write)], and the masks that these need."""
        found = {}
        for block, writes in self.clocks.blocks.items():
            clock = None
            if len(block.clock) == 1 and (item := self.items.get(block.clock[0].key)):
                d = block.clock[0]
                if d.bits[0] == d.bits[1]:
                    (count, mask, _), = self._parts(item, d.bits)
                    count.masks.add(mask)
                    clock = count, mask.bit_length() - 1
            for w in writes:
                item = self.items.get(w.key)
                if item is None or w.key in self.clocks.indexed \
                        and w.symbol.type.canonicalType.isUnpackedArray:
                    continue                     # not recorded, or a memory
                same = found.setdefault((w.key, clock, block.edge, block.domain), [item, clock, block, w, set()])
                if not any(d.control is False for d in same[3].deps):
                    same[3] = w                  # rather the code that stores something than the reset
                same[4].add((int(w.bits[0]), int(min(w.bits[1], item.bits - 1))))
        registers = []
        for item, clock, block, w, ranges in found.values():
            merged = []
            for lo, hi in sorted(ranges):
                if merged and lo <= merged[-1][1] + 1:
                    merged[-1][1] = max(hi, merged[-1][1])
                else:
                    merged.append([lo, hi])
            # One mask for each recorded part: whether any of the bits written together changed.
            masks = {}
            for r in merged:
                for count, mask, _ in self._parts(item, r):
                    masks[count] = masks.get(count, 0) | mask
            for count, mask in masks.items():
                count.masks.add(mask)
            registers.append((item, clock, block, w, merged, masks))
        for d in self.clocks.domains:            # for the number of cycles
            for item in self._carriers(d):
                item.parts[0][0].masks.add(1)
        return registers

    def _carriers(self, domain):
        """Items of one bit that carry a clock, the one it starts at first."""
        paths = [domain.name] + [p for p, d in self.clocks.wires.items() if d is domain and p != domain.name]
        by_path = self.__dict__.setdefault("_by_path", {i.path: i for i in self.items.values()})
        return [i for p in paths if (i := by_path.get(p)) and i.bits == 1]

    # ---- counting
    def _scan(self, progress):
        def check():
            if not progress(done / max(len(self._counts), 1)):
                raise Cancelled
        for done, count in enumerate(self._counts.values()):
            count.changes = dict.fromkeys(count.masks, 0)
            count.read(self.start, self.end, check)

    def _totals(self):
        self.cycles = {}                         # Domain -> how many cycles it had
        for d in self.clocks.domains:
            at = [i.parts[0][0].edges(0) for i in self._carriers(d)]
            # Others that carry it may be gated.
            self.cycles[d] = at[0] if at and self._carriers(d)[0].path == d.name else max(at, default=0)
        for item in self.items.values():
            item.toggles = sum(c.toggles for c, _ in item.parts)
            item.toggled = sum(c.toggled << at for c, at in item.parts)
            item.cycles = self._cycles(item)

    def _cycles(self, item):
        """Clock cycles of the clock of a register, or else of the code around the signal."""
        path = item.module
        own = self.clocks.registers.get(item.path)
        while not own and path:
            own = self.clocks.own.get(path) or self.clocks.modules.get(path)
            path = path.rpartition(".")[0]
        if not own and self.clocks.domains:
            own = {self.clocks.domains[0]: 1}
        # Of several clocks the one with the most registers, but not one that stands still.
        return self.cycles[max(own, key=lambda d: (self.cycles[d] > 0, own[d]))] if own else 0

    # ---- registers
    def _find_idle(self, registers):
        self._idle_in = {}
        self.idle, self.clocked = [], 0          # bits times clock edges of all registers
        for item, clock, block, w, ranges, masks in registers:
            falling = [False, True] if block.edge == "both" else [block.edge == "falling"]
            if clock:
                edges = sum(clock[0].edges(clock[1], f) for f in falling)
            else:
                edges = self.cycles.get(block.domain, 0) * len(falling)
            bits = _count(ranges)
            total = bits * edges
            if not total:
                continue
            useful = sum(min(c.changes[m], edges) * m.bit_count() for c, m in masks.items())
            self.clocked += total
            clocked, saved = self._idle_in.get(item.module, (0, 0))
            self._idle_in[item.module] = clocked + total, saved + total - useful
            if useful < total:
                name = item.path if bits == item.bits or len(ranges) > 1 else \
                    _select_name(item.symbol, tuple(ranges[0]))
                self.idle.append(Idle(item, name, bits, edges, useful / total, total - useful,
                                      not _always(block.body, w.key), self.clocks._hit(w)))
        self.idle.sort(key=lambda i: (-i.saved, i.name))

    # ---- signals that stay the same
    def _find_stuck(self):
        whole = {k: i for k, i in self.items.items() if not i.toggled and self.real(k) == k}
        found, self.stuck = {}, []
        for key, item in whole.items():
            kind, why, causes = self._why(key, item)
            found[key] = Stuck(item, item.path, kind, self._value(item), why, causes)
        self._roots(found)
        self.stuck = list(found.values())
        for key, item in self.items.items():
            if item.toggled and self.real(key) == key and not item.clock:
                still = ~item.toggled & ((1 << item.bits) - 1)
                if still:
                    ranges = _ranges(still)
                    name = _select_name(item.symbol, ranges[-1])
                    if len(ranges) > 1:
                        name += f" and {len(ranges) - 1} more"
                    n = still.bit_count()
                    self.stuck.append(Stuck(item, name, PARTLY, self._value(item, ranges),
                                            f"{n:,} of its {item.bits:,} bits never change."))
        self.stuck.sort(key=lambda s: (_ORDER.index(s.kind), -s.followers, s.name))

    def _roots(self, found):
        """Find the loops that nothing outside explains, and count what follows from one signal alone."""
        causes = {k: [c for c in {self.real(_key(c.symbol)) for c in s.causes} if c in found and c != k]
                  for k, s in found.items()}
        groups = _loops(causes)
        group_of = {k: g for g in groups for k in g}
        for g in groups:
            if all(group_of[c] is g for k in g for c in causes[k]) and len(g) > 1:
                registers = [k for k in g if found[k].item.path in self.clocks.registers] or g
                for k in registers:
                    s = found[k]
                    others = [found[x].item for x in registers if x != k]
                    s.kind, s.causes = SOURCE, []
                    s.why = "It waits for signals that wait for it" + (
                        ": " + _list(others, s.item) if others else "") + "."
        # The signals where it starts, as a bit mask for each group. Causes come first in `groups`.
        starts = [k for k, s in found.items() if s.kind in (SOURCE, CONSTANT)]
        bit, reach = {k: 1 << i for i, k in enumerate(starts)}, {}
        for g in groups:
            mask = 0
            for k in g:
                mask |= bit.get(k, 0)
                if k not in bit:
                    mask |= reduce(or_, (reach.get(c, 0) for c in causes[k]), 0)
            for k in g:
                reach[k] = mask
        for k, s in found.items():
            if s.kind == FOLLOWS and reach[k].bit_count() == 1:
                found[starts[reach[k].bit_length() - 1]].followers += 1

    def _value(self, item, ranges=None):
        ranges = ranges or [(0, item.bits - 1)]
        first = known = unknown = lost = 0
        for count, at in item.parts:
            first |= count.first << at
            known |= count.known << at
            unknown |= count.unknown << at
            lost |= count.lost << at
        mask = sum(((1 << (hi - lo + 1)) - 1) << lo for lo, hi in ranges)
        if not known & mask:
            z = all(c.last and not c.last.strip(b"zZ") for c, _ in item.parts) and len(ranges) == 1
            return "always Z" if z else "always X"
        if mask & ~known:
            return "some bits always X"
        if len(ranges) > 1:
            text = "0" if not first & mask else "1 in each" if first & mask == mask else "the same"
        else:
            lo, hi = ranges[0]
            text = show(format(first >> lo & ((1 << (hi - lo + 1)) - 1), f"0{hi - lo + 1}b"))
            text = text.lstrip("0") or "0"
            text += " (hex)" if len(text) > 1 or text > "9" else ""
        return f"{text}, at times X" if lost & mask else \
            f"X, then always {text}" if unknown & mask else f"always {text}"

    def _why(self, key, item):
        """(kind, text, [Item it follows from]) for a signal that never changes."""
        writes = [w for w in self.clocks.writes.get(key, ()) if w.block.kind != "simulation"]
        if key in self.clocks.inputs or not writes and key in self.clocks.writes or any(
                w.block.word == "port" and w.block.module.path in self._testbenches for w in writes):
            return SOURCE, "The testbench never changes it.", []
        if not writes:
            if key in self.clocks.boxes:
                return SOURCE, "It comes from an instance without source.", []
            return SOURCE, "Nothing drives it.", []
        clocked = any(w.block.kind == "clocked" for w in writes)
        moving, still = self._inputs(key, writes)
        for w in writes:                         # a register whose clock does not run
            for d in w.block.clock:
                clock = self.items.get(self.real(d.key))
                if clock is not None and not self._moves(clock, d.bits):
                    return FOLLOWS, f"Its clock {_list([clock], item)} never runs.", [clock]
        if not moving and not still and any(d.key == key for w in writes for d in w.deps):
            return SOURCE, "It is computed from its own old value only.", []
        if not moving and not still:
            return CONSTANT, "The code sets it to a constant.", []
        names = _list(still, item)
        if not moving:
            return FOLLOWS, f"All that it is computed from never changes either: {names}.", still
        held = self._held(key, writes)
        if held:
            return FOLLOWS, f"What decides whether it changes stays the same: {_list(held, item)}.", held
        why = "What it is computed from changes, but it does not."
        if clocked and (edges := item.cycles):
            why = f"It stays the same in all {edges:,} clock cycles, although what it is computed from changes."
        if still:
            why += f" These never change: {names}."
        return SOURCE, why, []

    def _held(self, key, writes):
        """[Item] of conditions that never change, if there is one for each write that is not constant."""
        found = {}
        for w in writes:
            if not any(not d.control and d.key != key for d in w.deps):
                continue                         # as in a reset
            still = {}
            for d in w.deps:
                item = self.items.get(self.real(d.key))
                if (d.control or d.gate) and d.key != key and item is not None and not self._moves(
                        item, d.bits if self.real(d.key) == d.key else (0, item.bits - 1)):
                    still[item] = True
            if not still:
                return []
            found |= still
        return list(found)

    def _moves(self, item, bits):
        lo, hi = int(bits[0]), int(min(bits[1], item.bits - 1))
        return bool(item.toggled >> lo & ((1 << (hi - lo + 1)) - 1))

    def _inputs(self, key, writes):
        """(whether something it is computed from changes, [Item] of what does not)."""
        moving, still, seen = False, {}, {key}
        waiting = [d for w in writes for d in w.deps]
        while waiting:
            d = waiting.pop()
            at = self.real(d.key)
            if at == key or (d.key, d.bits) in seen:
                continue
            seen.add((d.key, d.bits))
            item = self.items.get(at)
            if item is None:
                inner = [x for w in self.clocks._covering(d.key, d.bits) for x in w.deps]
                # A temporary variable, or a signal that was not recorded.
                if inner:
                    waiting += inner
                elif not self.clocks._covering(d.key, d.bits):
                    moving = True
            elif self._moves(item, d.bits if at == d.key else (0, item.bits - 1)):
                moving = True
            else:
                still[item] = True
        return moving, list(still)

    # ---- sums
    def _sum_up(self):
        self.busy, parts, self._below = [], {}, {}
        self.toggles = 0
        for key, item in self.items.items():
            if self.real(key) != key:
                continue
            part = parts.get(item.module)
            if part is None:
                part = parts[item.module] = Part(item.module, self._names[item.module])
            part.signals += 1
            part.stuck += not item.toggled
            if item.clock or item.copy:          # a clock is counted by its cycles and would hide the rest
                continue
            part.toggles += item.toggles
            part.room += item.bits * item.cycles
            if item.toggles:
                self.toggles += item.toggles
                self.busy.append(item)
        self.busy.sort(key=lambda i: (-i.toggles, i.path))
        for path, (clocked, saved) in self._idle_in.items():
            if path in parts:
                parts[path].clocked, parts[path].saved = clocked, saved
        self.modules = sorted(parts.values(), key=lambda p: (-p.toggles, p.path))
        for p in self.modules:                   # for the diagram
            path = p.path
            while path:
                toggles, room = self._below.get(path, (0, 0))
                self._below[path] = toggles + p.toggles, room + p.room
                path = path.rpartition(".")[0]
        self._parts_by_path = parts
        self._items_by_path = {i.path: k for k, i in self.items.items()}

    # ---- for the diagram: toggles per bit and clock cycle, or None if not known
    def of_module(self, path):
        """Of an instance and all below it."""
        return _rate([self._below[path]] if path in self._below else [])

    def of_code(self, path):
        """Of an instance without those below it."""
        part = self._parts_by_path.get(path)
        return part.rate if part else None

    def of_signals(self, paths):
        items = [self.items[self.real(self._items_by_path[p])] for p in paths if p in self._items_by_path]
        return _rate([(i.toggles, i.bits * i.cycles) for i in items if not i.clock])


def _rate(sums):
    """Of [(toggles, bits times clock cycles)]; 0 also without a clock, if nothing changes."""
    toggles, room = sum(t for t, _ in sums), sum(r for _, r in sums)
    return toggles / room if room else None if toggles or not sums else 0.0


def _ranges(mask):
    """[(lowest, highest)] of the ones in a number, the lowest first."""
    found, at = [], 0
    while mask:
        skip = (mask & -mask).bit_length() - 1
        mask >>= skip
        n = (~mask & (mask + 1)).bit_length() - 1
        found.append((at + skip, at + skip + n - 1))
        mask >>= n
        at += skip + n
    return found


def _list(items, beside):
    """The first few signals by name, those of the same instance without its path."""
    names = [i.path[len(i.module) + 1:] if i.module == beside.module else i.path for i in items[:3]]
    return ", ".join(names) + "…" * (len(items) > 3)


def _loops(before):
    """The groups of signals that depend on each other, from {signal: [those it depends on]}."""
    order, low, stack, on, groups = {}, {}, [], set(), []
    for start in before:
        if start in order:
            continue
        work = [(start, iter(before[start]))]
        order[start] = low[start] = len(order)
        stack.append(start)
        on.add(start)
        while work:
            k, rest = work[-1]
            for x in rest:
                if x not in order:
                    order[x] = low[x] = len(order)
                    stack.append(x)
                    on.add(x)
                    work.append((x, iter(before[x])))
                    break
                if x in on:
                    low[k] = min(low[k], order[x])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[k])
                if low[k] == order[k]:
                    at = stack.index(k)
                    groups.append(stack[at:])
                    on.difference_update(stack[at:])
                    del stack[at:]
    return groups


def _always(s, key):
    """Whether a statement writes a signal whatever its conditions are."""
    if s is None:
        return False
    k = s.kind
    if k == S.List:
        return any(_always(x, key) for x in s.list)
    if k == S.Block:
        return _always(s.body, key)
    if k == S.Conditional:
        return _always(s.ifTrue, key) and _always(s.ifFalse, key)
    if k == S.Case:
        return s.defaultCase is not None and _always(s.defaultCase, key) \
            and all(_always(i.stmt, key) for i in s.items)
    if k in (S.ForLoop, S.RepeatLoop, S.ForeachLoop, S.WhileLoop, S.DoWhileLoop):
        return _always(s.body, key)
    if k == S.Timed:
        return _always(s.stmt, key)
    if k == S.ExpressionStatement and s.expr.kind == X.Assignment:
        value = _bare(s.expr.right) if not s.expr.isCompound else None
        if not _names(s.expr.left, key):
            return False
        # q <= en ? d : q
        return not (value is not None and value.kind == X.ConditionalOp
                    and any(_names(_bare(o), key) and _bare(o).kind != X.BinaryOp
                            and _bare(o).kind in (X.NamedValue, X.HierarchicalValue)
                            for o in (value.left, value.right)))
    return k == S.ExpressionStatement            # a task: its code is not looked into


def _names(e, key):
    """Whether an expression mentions a signal."""
    found = []

    def visit(n):
        if isinstance(n, ast.Expression) and n.kind in (X.NamedValue, X.HierarchicalValue) \
                and _key(_real(n.symbol)) == key:
            found.append(n)
        return ast.VisitAction.Advance
    e.visit(visit)
    return bool(found)

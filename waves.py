"""Reads what a simulation recorded and finds the signals of the design in it.

VCD files are read here, FST files by fst.py.

    dump = load("sim.vcd")
    link = Link(dump, design)            # finds the design below the testbench
    link.signals(symbol)                 # list of Signal, for a slang symbol
    signal.text(time)                    # "3f", or "3e→3f" if it changes at that time

No Qt in here.
"""
import re
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import chain
from pathlib import Path

from model import K, _flatten, _is_interface, _members

HEX, UNSIGNED, SIGNED, BINARY = "hex", "unsigned", "signed", "binary"
CHUNK = 1 << 22
PIECE = 1 << 16              # values handed out together
MAX_ELEMENTS = 64            # of an unpacked array
MAX_NUMBERS = 5_000_000      # to keep of a signal that is drawn as a curve

_UNITS = [("s", 0), ("ms", -3), ("µs", -6), ("ns", -9), ("ps", -12), ("fs", -15)]
_RANGE = re.compile(r"\[(-?\d+)(?::(-?\d+))?\]$")


class Wave:
    """The values of one recorded signal. A value holds from its time to the next."""

    def __init__(self, width, real=False):
        self.width, self.real = width, real
        self.times, self.values = [], []         # values as in the file: b"0", b"x", b"101"

    def index(self, time):
        """Position of the value that holds at a time; -1 before the first."""
        return bisect_right(self.times, time) - 1

    # Positions need not be consecutive (see fst.py): use `next` and `prev`, not + 1 and - 1.
    def first(self):
        return 0 if self.times else None

    def next(self, i):
        """The position after one, or None. `i` can be -1."""
        return i + 1 if i + 1 < len(self.times) else None

    def prev(self, i):
        """The position before one, or -1."""
        return i - 1

    def time(self, i):
        return self.times[i]

    def raw(self, i):
        return self.values[i]

    def history(self):
        """All (times, values); of a large file this takes long."""
        return self.times, self.values

    def between(self, start, end):
        """The raw values from the one that holds at `start` to the last up to `end`, in pieces: lists,
        or bytes with one character for each value. A list can have numbers instead of texts."""
        first, last = max(self.index(start), 0), bisect_right(self.times, end)
        for i in range(first, last, PIECE):
            yield self.values[i:min(i + PIECE, last)]

    def bits(self, i):
        """Value i as a string of `width` characters 0, 1, x and z; of a real, its text."""
        text = self.raw(i).decode("ascii", "replace")
        if self.real:
            return text
        text = text.lower()
        lead = text[:1] if text[:1] in ("x", "z") else "0"
        return text.rjust(self.width, lead)[-self.width:]

    def near(self, time):
        """The time of the change closest to a time, or None."""
        i = self.index(time)
        around = [i] * (i >= 0) + [n for n in [self.next(i)] if n is not None]
        return min(map(self.time, around), key=lambda t: abs(t - time)) if around else None

    def is_unknown(self, i):
        return any(c in b"xXzZ" for c in self.raw(i))

    def unknown_near(self, time):
        """A time with an X or Z: the given one, else the last before it, else the next. Or None."""
        if self.real:
            return None
        bad, i = self.is_unknown, self.index(time)
        if i >= 0 and bad(i):
            return time
        found = next((j for j in range(i - 1, -1, -1) if bad(j)), None)
        if found is not None:                    # the last moment before it was known again
            return self.times[found + 1] - 1
        return next((self.times[j] for j in range(i + 1, len(self.times)) if bad(j)), None)

    def after(self, time):
        i = self.next(self.index(time))
        return None if i is None else self.time(i)

    def before(self, time):
        i = self.index_before(time)
        return self.time(i) if i >= 0 else None

    def index_before(self, time):
        """Position of the value that holds right before a time, or -1."""
        i = self.index(time)
        return self.prev(i) if i >= 0 and self.time(i) == time else i

    # ---- for drawing
    def stretches(self, start, end, per):
        """[(start, end, first position, last position or None)] of what to draw between two times.

        With a last position, the signal changes often there, and nothing more is known. `per`: how
        much time a pixel stands for."""
        i = max(self.index(start), 0)
        if self.times:
            yield max(start, self.times[0]), end, i, None

    def runs(self, first, last):
        """[(key, i, j)]: positions first to last are i to j in run(key), a list of values."""
        yield 0, first, last

    def run(self, key):
        return [self.bits(i) for i in range(len(self.times))]


def joined(waves):
    """One Wave from parts of a signal, the leftmost bits first."""
    if len(waves) == 1:
        return waves[0]
    whole = Wave(sum(w.width for w in waves))
    now = ["x" * w.width for w in waves]
    parts = [Wave(w.width) for w in waves]
    for part, w in zip(parts, waves):
        part.times, part.values = w.history()
    changes = sorted((t, part, i) for part, w in enumerate(parts) for i, t in enumerate(w.times))
    for t, part, i in changes:
        now[part] = parts[part].bits(i)
        value = "".join(now).encode()
        if whole.times and whole.times[-1] == t:
            whole.values[-1] = value
        else:
            whole.times.append(t)
            whole.values.append(value)
    return whole


@dataclass
class Scope:
    name: str
    parent: object = field(default=None, repr=False, compare=False)
    scopes: dict = field(default_factory=dict)   # name -> Scope
    vars: dict = field(default_factory=dict)     # name -> {(left, right) or None: Wave}

    @property
    def path(self):
        return f"{self.parent.path}.{self.name}" if self.parent and self.parent.name else self.name

    def walk(self):
        """This scope and all below it, the outer ones first."""
        queue = deque([self])
        while queue:
            s = queue.popleft()
            yield s
            queue.extend(s.scopes.values())

    def add(self, name, where, wave):
        """Enter a signal under the name a file gives it, with "[7:0]" in `where` or in the name."""
        name = name.lstrip("\\")
        if not where and (m := _RANGE.search(name)) and m[2]:           # data[7:0]
            name, where = name[:m.start()], m[0]
        m = _RANGE.fullmatch(where)
        bits = (int(m[1]), int(m[2] or m[1])) if m else None
        self.vars.setdefault(name, {})[bits] = wave

    def find(self, steps):
        s = self
        for name in steps:
            s = s.scopes.get(name) if s else None
        return s


@dataclass
class Dump:
    path: str
    root: Scope              # nameless; holds the outermost scopes
    scale: tuple             # (1, 10 or 100; power of ten) seconds per time step
    start: int = 0
    end: int = 0
    stamp: tuple = ()        # to see whether the file has changed
    problem: str = ""        # why values could not be read later on
    on_problem: object = None                    # called with that text, the first time

    def trouble(self, text):
        first, self.problem = not self.problem, self.problem or text
        if first and self.on_problem:
            self.on_problem(text)

    def time_text(self, time):
        """A time in the largest unit that leaves a whole part: "1.25 µs"."""
        seconds = Decimal(time) * self.scale[0] * Decimal(10) ** self.scale[1]
        for unit, power in _UNITS:
            value = seconds.scaleb(-power)
            if abs(value) >= 1 or unit == "fs":
                break
        if not value:
            return "0"
        text = f"{value:f}"
        return (text.rstrip("0").rstrip(".") if "." in text else text) + f" {unit}"


# ------------------------------------------------------------------ reading a file

def stamp(path):
    s = Path(path).stat()
    return s.st_mtime_ns, s.st_size


def load(path, progress=lambda part: True):
    """Read a VCD or FST file. ValueError says why it cannot be used.

    `progress` is called with the part read, 0 to 1; None is returned if it answers False."""
    import fst                                   # which needs the classes above
    path = str(path)
    try:
        mark = stamp(path)
        with open(path, "rb") as f:
            start = f.read(32)
            f.seek(0)
            if not fst.is_fst(start):            # simulators also write FST to a file named .vcd
                return _read(f, path, mark, progress)
        return fst.read(path, mark, progress)
    except OSError as e:
        raise ValueError(f"Cannot read {path}: {e.strerror}") from e


def _read(f, path, mark, progress):
    text = f.read(CHUNK)
    if not text.lstrip().startswith(b"$"):
        if Path(path).suffix.lower() in (".fsdb", ".wlf", ".vpd", ".shm", ".ghw"):
            raise ValueError(f"{Path(path).name} is not a VCD or FST file. Let the simulator "
                             "write one of these, or convert the file first.")
        raise ValueError(f"{Path(path).name} is not a VCD or FST file.")
    while (at := text.find(b"$enddefinitions")) < 0:
        more = f.read(CHUNK)
        if not more:
            raise ValueError(f"{Path(path).name} ends before its list of signals does. The "
                             "simulation may not have finished.")
        text += more
    root, scale, waves = _header(text[:at])
    if not waves:
        raise ValueError(f"{Path(path).name} has no signals.")
    dump = Dump(path, root, scale, stamp=mark)

    def tokens():
        rest, size = text[at + len(b"$enddefinitions"):], max(mark[1], 1)
        while True:
            if not progress(min(f.tell() / size, 1)):
                raise _Cancelled
            cut = rest.rfind(b"\n") + 1
            yield rest[:cut].split()
            more = f.read(CHUNK)
            if not more:                         # a last line without an end may be incomplete
                return
            rest = rest[cut:] + more
    try:
        _changes(chain.from_iterable(tokens()), waves, dump)
    except _Cancelled:
        return None
    except ValueError as e:
        raise ValueError(f"{Path(path).name} is damaged: {e}") from e
    return dump


class _Cancelled(Exception):
    pass


def _header(text):
    root = here = Scope("")
    scale, waves = (1, -9), {}
    words = iter(text.decode("utf-8", "replace").split())
    for word in words:
        if not word.startswith("$"):
            continue
        args = []
        for w in words:
            if w == "$end":
                break
            args.append(w)
        if word == "$timescale":
            m = re.fullmatch(r"(\d+)([munpf]?)s", "".join(args))
            if m:
                scale = int(m[1]), {"": 0, "m": -3, "u": -6, "n": -9, "p": -12, "f": -15}[m[2]]
        elif word == "$scope" and args:
            name = args[-1].lstrip("\\")
            here = here.scopes.setdefault(name, Scope(name, here))
        elif word == "$upscope":
            here = here.parent or here
        elif word == "$var" and len(args) >= 4 and args[1].isdigit():
            kind, width, code = args[0], int(args[1]), args[2].encode()
            wave = waves.setdefault(code, Wave(max(width, 1), kind in ("real", "realtime",
                                                                       "shortreal", "string")))
            here.add(args[3], "".join(args[4:]), wave)
    return root, scale, waves


def _changes(tokens, waves, dump):
    # The one loop that sees every change of the file: kept plain, because it takes the time.
    lists = {code: (w.times, w.values) for code, w in waves.items()}
    unknown = [], []                             # changes of what the header does not list
    now, first = 0, None
    for word in tokens:
        c = word[0]
        if c == 35:                              # #
            now = int(word[1:])
            if first is None:
                first = now
            continue
        if c in b"01xXzZ":
            value, code = word[:1], word[1:]
        elif c in b"bBrRsS":
            value, code = word[1:], next(tokens, b"")
        elif word == b"$comment":
            for word in tokens:
                if word == b"$end":
                    break
            continue
        else:                                    # $dumpvars, $end
            continue
        times, values = lists.get(code, unknown)
        if times and times[-1] >= now:
            values[-1] = value
        else:
            times.append(now)
            values.append(value)
    dump.start, dump.end = first or 0, now


# ------------------------------------------------------------------ values as text

def number(bits, signed=False):
    """The value of a bit string, or None if a bit is not known."""
    if not bits or bits.strip("01"):
        return None
    value = int(bits, 2)
    return value - (1 << len(bits)) if signed and bits[0] == "1" else value


def show(bits, radix=HEX):
    """A bit string as people read it. X and Z stand for digits that are partly unknown."""
    if len(bits) == 1 or radix == BINARY:
        return bits
    if radix in (UNSIGNED, SIGNED):
        value = number(bits, radix == SIGNED)
        if value is not None:
            return str(value)
        return bits[0] if len(set(bits)) == 1 else "X"
    bits = bits.rjust(-(-len(bits) // 4) * 4, bits[0] if bits[0] in "xz" else "0")
    digits = []
    for i in range(0, len(bits), 4):
        d = bits[i:i + 4]
        digits.append(f"{int(d, 2):x}" if not d.strip("01") else
                      d[0] if len(set(d)) == 1 else "X" if "x" in d else "Z")
    return "".join(digits)


@dataclass
class Signal:
    """A signal of the design with its recorded values."""
    path: str                # in the design
    wave: Wave
    signed: bool = False
    names: dict = field(default_factory=dict)    # of an enum: number -> name
    radix: str = ""          # "" is the natural one: an enum's names, else hex
    _numbers: dict = field(default_factory=dict, repr=False, compare=False)

    def value(self, i):
        if i < 0:
            return ""
        return self.shown(self.wave.bits(i))

    def shown(self, bits):
        """A value of this signal as text."""
        if self.wave.real:
            return bits
        if not self.radix and (name := self.names.get(number(bits))):
            return name
        return show(bits, self.radix or HEX)

    def text(self, time):
        """The value at a time, with the one before if it changes right then."""
        i = self.wave.index(time)
        if i >= 0 and self.wave.time(i) == time and (before := self.wave.prev(i)) >= 0:
            old, new = self.value(before), self.value(i)
            return f"{old}→{new}" if old != new else new
        return self.value(i)

    def numbers(self, first, last):
        """The values at positions first to last, for drawing a curve; None where not known."""
        signed = self.radix == SIGNED or (self.signed and self.radix != UNSIGNED)
        found = []
        for key, i, j in self.wave.runs(first, last):
            if (key, signed) not in self._numbers:
                if sum(map(len, self._numbers.values())) > MAX_NUMBERS:
                    self._numbers.clear()
                self._numbers[key, signed] = [
                    _float(b) if self.wave.real else number(b, signed) for b in self.wave.run(key)]
            found += self._numbers[key, signed][i:j + 1]
        return found

    def longest(self):
        """About how many characters a value takes."""
        if self.wave.real:
            return 8
        return max([len(n) for n in self.names.values()] or [-(-self.wave.width // 4)])


def _float(text):
    try:
        value = float(text)
    except ValueError:
        return None
    return value if abs(value) < float("inf") else None      # not for nan either


# ------------------------------------------------------------------ the design in the file

class Link:
    """Finds signals of the design in a Dump."""

    def __init__(self, dump, design, chosen=None):
        """`chosen`: {path of a top module: path of its scope in the file}, where not found right."""
        self.dump, self.design = dump, design
        self._known = {}
        self.scopes = {}                         # path of a top module -> Scope or None
        everything = {s.path: s for s in dump.root.walk() if s.name}
        for top in design.tops:
            self.scopes[top.path] = everything.get((chosen or {}).get(top.path)) \
                or self._guess(top, everything.values())

    def _guess(self, top, scopes):
        """The scope that holds most of a top module's names, and little else."""
        names = set()
        for s in top.symbol.body:
            if s.kind in (K.Net, K.Variable, K.Instance):
                names.add(s.name)
        best, best_score = None, (0.5,)          # at least half of the names must be there
        for depth, s in enumerate(scopes):       # the outer ones come first
            there = s.vars.keys() | s.scopes.keys()
            same = len(names & there)
            if same:
                score = same / len(names), same / len(names | there), -depth
                if score > best_score:
                    best, best_score = s, score
        return best

    def _place(self, path):
        """(Scope, name) for a path in the design, or None."""
        for top, scope in self.scopes.items():
            if scope is not None and path.startswith(top + "."):
                *steps, name = path[len(top) + 1:].split(".")
                scope = scope.find(steps)
                return (scope, name) if scope is not None else None
        return None

    def signals(self, symbol):
        """What was recorded of a symbol: one Signal, several for an array or an interface, or none."""
        path = symbol.hierarchicalPath
        key = path, symbol.location.offset
        if key not in self._known:
            if _is_interface(symbol):
                each = _flatten(symbol) if symbol.kind == K.InstanceArray else [symbol]
                found = [x for i in each for s in _members(i.body)
                         if s.kind in (K.Net, K.Variable) for x in self.signals(s)]
            elif symbol.kind in (K.Net, K.Variable):
                found = self._typed(path, symbol.type)
            else:
                found = []
            self._known[key] = found
        return self._known[key]

    def signal(self, symbol):
        """The Signal of a symbol that is a single value, or None."""
        found = self.signals(symbol) if symbol.kind in (K.Net, K.Variable) else []
        return found[0] if len(found) == 1 and found[0].path == symbol.hierarchicalPath else None

    def _typed(self, path, type_):
        type_ = type_.canonicalType
        if type_.isUnpackedArray and type_.hasFixedRange:
            r = type_.fixedRange
            step = 1 if r.right >= r.left else -1
            indexes = list(range(r.left, r.right + step, step))[:MAX_ELEMENTS]
            return [x for i in indexes for x in self._typed(f"{path}[{i}]", type_.arrayElementType)]
        if type_.isUnpackedStruct:
            return [x for f in _fields(type_) for x in self._typed(f"{path}.{f.name}", f.type)]
        wave = self._wave(path, type_)
        if wave is None:
            return []
        names = {}
        if type_.isEnum:
            for v in type_:
                bits = number(_bits(v.value, wave.width))
                if bits is not None:
                    names.setdefault(bits, v.name)
        return [Signal(path, wave, type_.isSigned, names)]

    def _wave(self, path, type_):
        place = self._place(path)
        if place is None:
            return None
        scope, name = place
        rising = type_.isIntegral and type_.hasFixedRange and \
            type_.fixedRange.left < type_.fixedRange.right
        parts = scope.vars.get(name)
        if parts is None:                        # one entry per bit: data[7], data[6], ...
            parts = {(int(m[1]),) * 2: next(iter(v.values())) for n, v in scope.vars.items()
                     if n.startswith(name + "[") and (m := _RANGE.fullmatch(n[len(name):]))}
        if len(parts) == 1:
            wave = next(iter(parts.values()))
            # A single bit of a vector is not the vector.
            whole = not type_.isIntegral or wave.width > 1 or type_.bitWidth == 1
            return wave if whole else None
        if parts:
            if None in parts:                    # given whole as well
                return parts[None]
            order = sorted(parts, key=lambda b: b[0], reverse=not rising)
            wave = joined([parts[b] for b in order])
            return wave if not type_.isIntegral or wave.width == type_.bitWidth else None
        if type_.isStruct and scope.scopes.get(name):        # one entry per field
            fields = [self._wave(f"{path}.{f.name}", f.type.canonicalType) for f in _fields(type_)]
            return joined(fields) if fields and None not in fields else None
        return None


def _fields(type_):
    return [f for f in type_ if f.kind == K.Field]


def _bits(value, width):
    """A slang constant as a bit string."""
    try:
        return format(int(value.value) & ((1 << width) - 1), f"0{width}b")
    except (TypeError, ValueError):              # has unknown bits
        return ""

"""Reads FST files, the compact recordings of Icarus Verilog, Verilator and GTKWave.

`read` is used by waves.load. It reads the list of signals only. Values are read from the file when
they are asked for, so a large file opens fast and takes little memory.

A file is a row of blocks: a type byte, the length, and the contents. Blocks with values cover one
stretch of time each. They hold a table of the times, the values of every signal at the start and
its changes, compressed on their own, and where to find them. A block can have millions of changes
of one signal, so they are not turned into lists if it can be helped: see _Sums. Where it cannot,
regular expressions and map() do the work, because a loop in Python would take several times as long.
"""
import gzip
import os
import re
import struct
import threading
import tempfile
import zlib
from array import array
from bisect import bisect_right
from collections import OrderedDict, namedtuple
from itertools import accumulate, compress
from pathlib import Path

from waves import PIECE, Dump, Scope, Wave

HEADER, VALUES, BLACKOUT, GEOMETRY, HIERARCHY, VALUES_ALIAS, HIERARCHY_LZ4, HIERARCHY_LZ4_TWICE, \
    VALUES_ALIAS2 = range(9)
WHOLE_FILE = 254                                 # everything, compressed once more
REAL_KINDS = {3: "real", 4: "real", 20: "realtime", 21: "string", 29: "shortreal"}
UNCHANGING = {0, 2, 4}                           # events and parameters
TEXT = 0xFFFFFFFF                                # the size of a string, which can vary

_NUMBERS = re.compile(rb"[\x80-\xff]*[\x00-\x7f]")           # 7 bits a byte, the lowest first
_PLAIN = bytes.maketrans(b"XZHhLlUuWw-?", b"xz1100xxxxxx")   # the nine values of VHDL
_ONE_BIT = [bytes([c]).translate(_PLAIN) for c in b"xzhuwl-?"]
_ONE_OR_ZERO = bytes(b"01"[bool(i & 2)] for i in range(256))   # of a change without X or Z
_ERRORS = (ValueError, IndexError, KeyError, OSError, EOFError, OverflowError, MemoryError,
           zlib.error, struct.error)
WIDE, NARROW = 300, 16                          # pixels; see LazyWave._busy
MAX_KEPT = 1 << 29                               # bytes of unpacked times and changes

_Block = namedtuple("_Block", "kind at end first last")      # at: of its contents, in the file


def is_fst(start):
    """Whether these are the first bytes of an FST file."""
    return start[:9] == b"\0" + struct.pack(">Q", 329) or \
        start[:1] == bytes([WHOLE_FILE]) and start[17:19] == b"\x1f\x8b"


def _number(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, at


def _signed(data, at):
    start = at
    value, at = _number(data, at)
    return value - (1 << 7 * (at - start)) if data[at - 1] & 64 else value, at


# ------------------------------------------------------------------ compression

def _copy(out, distance, size):
    """Repeat what was written `distance` bytes ago; it may run into what this writes."""
    start = len(out) - distance
    if start < 0 or distance < 1:
        raise ValueError("bad compressed data")
    if distance >= size:
        out += out[start:start + size]
    else:
        out += (out[start:] * (size // distance + 1))[:size]


def unpack_lz4(data, size):
    out, at, end = bytearray(), 0, len(data)
    while at < end:
        token = data[at]
        at += 1
        count = token >> 4
        if count == 15:
            while (more := data[at]) == 255:
                count += 255
                at += 1
            count += more
            at += 1
        if count:
            out += data[at:at + count]
            at += count
        if at >= end:                            # the last part has nothing to repeat
            break
        distance = data[at] | data[at + 1] << 8
        at += 2
        count = token & 15
        if count == 15:
            while (more := data[at]) == 255:
                count += 255
                at += 1
            count += more
            at += 1
        _copy(out, distance, count + 4)
    return _sized(out, size)


def unpack_fastlz(data, size):
    out, at, end = bytearray(), 1, len(data)
    second, code = data[0] >> 5, data[0] & 31    # there are two versions of the format
    if second > 1:
        raise ValueError("unknown compression")
    while True:
        if code < 32:
            out += data[at:at + code + 1]
            at += code + 1
        else:
            count, far = (code >> 5) + 2, (code & 31) << 8
            if count == 9:
                while True:
                    count += (more := data[at])
                    at += 1
                    if not second or more != 255:
                        break
            low = data[at]
            at += 1
            distance = far + low + 1
            if second and low == 255 and far == 31 << 8:
                distance = (data[at] << 8 | data[at + 1]) + 8192
                at += 2
            _copy(out, distance, count)
        if at >= end:
            return _sized(out, size)
        code = data[at]
        at += 1


def _sized(out, size):
    if len(out) != size:
        raise ValueError("bad compressed data")
    return bytes(out)


def _unzip(data, size):
    return _sized(zlib.decompress(data), size)


# ------------------------------------------------------------------ values

class _Table(dict):
    """What `make` gives for a key, remembered: most changes look like an earlier one."""

    def __init__(self, make):
        self.make = make

    def __missing__(self, key):
        value = self[key] = self.make(key)
        return value


def _bit_value(token):
    code = _number(token, 0)[0]
    return _ONE_BIT[code >> 1 & 7] if code & 1 else b"1" if code & 2 else b"0"


def _bit_step(token):
    code = _number(token, 0)[0]
    return code >> 4 if code & 1 else code >> 2


_BIT_VALUES, _BIT_STEPS = _Table(_bit_value), _Table(_bit_step)
_STEPS = _Table(lambda token: _number(token, 0)[0] >> 1)
_WHOLE = _Table(lambda token: _number(token, 0)[0])
_LAST = bytes(range(128))                        # the last byte of a number, and the others
_MORE = bytes(range(128, 256))
_EVEN, _ODD = bytes(range(0, 256, 2)), bytes(range(1, 256, 2))
_SHIFTED = [bytes((b & 127) >> s for b in range(256)) for s in range(3)]
CHUNK = 256


class _Sums:
    """Running sums of numbers that all have the same size in the file: at(i) is that of 0 to i.

    It keeps the bytes and the sum before every 256th number, and adds up the rest when asked."""

    def __init__(self, planes, shift):
        self.count = len(planes[0])
        self.planes = [(p.translate(_SHIFTED[shift if i == 0 else 0]), 1 << max(7 * i - shift, 0))
                       for i, p in enumerate(planes)]
        parts = [[sum(p[i:i + CHUNK]) * w for i in range(0, self.count, CHUNK)]
                 for p, w in self.planes]
        self.before = array("Q", accumulate(map(sum, zip(*parts)), initial=0))
        self.size = self.count * len(planes) + 8 * len(self.before)

    def at(self, i):
        chunk = i // CHUNK
        return self.before[chunk] + sum(sum(p[chunk * CHUNK:i + 1]) * w for p, w in self.planes)

    def find(self, value):
        """The last position with at most this sum, or -1."""
        chunk = min(bisect_right(self.before, value), len(self.before) - 1) - 1
        if chunk < 0:
            return -1
        i, total = chunk * CHUNK, self.before[chunk]
        for numbers in zip(*(p[i:i + CHUNK] for p, _ in self.planes)):
            total += sum(n * w for n, (_, w) in zip(numbers, self.planes))
            if total > value:
                break
            i += 1
        return i - 1

    def all(self):
        numbers = self.planes[0][0] if len(self.planes) == 1 else map(sum, zip(
            *(map(w.__mul__, p) for p, w in self.planes)))
        return accumulate(numbers)


class _List:
    """The same for sums that are given."""

    def __init__(self, sums):
        self.sums = array("Q", sums)
        self.count, self.size = len(self.sums), 8 * len(self.sums)

    def at(self, i):
        return self.sums[i]

    def find(self, value):
        return bisect_right(self.sums, value) - 1

    def all(self):
        return self.sums


def _planes(data, width, stride):
    """The first, second, ... bytes of the numbers at every `stride` bytes, or None if they do not
    all have `width` bytes."""
    if not data or len(data) % stride:
        return None
    planes = [data[i::stride] for i in range(width)]
    if planes[-1].translate(None, _LAST) or any(p.translate(None, _MORE) for p in planes[:-1]):
        return None
    return planes


def _times(data):
    """The running sums of the steps in time."""
    for width in (1, 2, 3):
        if planes := _planes(data, width, width):
            return _Sums(planes, 0)
    return _List(accumulate(map(_WHOLE.__getitem__, _NUMBERS.findall(data))))


class _Changes:
    """The changes of a signal in a block: `steps` says at which of the times, `raw` the value."""

    def __init__(self, data, kind):
        self.data, self.kind = data, kind
        self.offsets = self.values = None
        self.unknown = False                     # whether there may be an X or Z
        size = kind.size
        ways = [(w, body, odd) for w in (1, 2) for body, odd in (
            [(0, 0)] if size == 1 else [(kind.plain, 0), (kind.full, 1)])] if size != TEXT else []
        for width, body, odd in ways:            # all of the same form? Then nothing is to be done
            planes = _planes(data, width, width + body)
            if planes and not planes[0].translate(None, _ODD if odd else _EVEN):
                steps = _Sums(planes, 2 if size == 1 else 1)
                # Several changes at the same time: only the last counts.
                if b"\0" not in steps.planes[0][0][1:] or width > 1:
                    self.steps, self.stride = steps, width + body
                    self.unknown = bool(odd and size)
                    break
        else:
            self._list()
        self.count = self.steps.count
        self.size = self.steps.size + len(data) + 8 * len(self.offsets or ())

    def _list(self):
        data, size = self.data, self.kind.size
        if size == 1:
            tokens = _NUMBERS.findall(data)
            steps = list(map(_BIT_STEPS.__getitem__, tokens))
            values = b"".join(map(_BIT_VALUES.__getitem__, tokens))
            self.unknown = bool(values.strip(b"01"))
        elif size == TEXT:
            steps, values, at = [], [], 0
            while at < len(data):
                step, at = _number(data, at)
                length, at = _number(data, at)
                steps.append(step >> 1)
                values.append(data[at:at + length])
                at += length
        else:
            plain, full = self.kind.plain, self.kind.full
            heads = self.kind.split(data)
            sizes = [len(a) + plain if a else len(b) + full for a, b in heads]
            values = list(accumulate(sizes, initial=0))          # where each starts
            if values.pop() != len(data):
                raise ValueError("bad values")
            steps = [_STEPS[a or b] for a, b in heads]
            self.unknown = bool(size) and any(b for _, b in heads)
        if 0 in steps[1:]:
            last = [bool(s) for s in steps[1:]] + [True]
            steps = [s for s, use in zip(accumulate(steps), last) if use]
            values = type(values)(compress(values, last))
        else:
            steps = accumulate(steps)
        self.steps = _List(steps)
        if size in (1, TEXT):
            self.values = values
        else:
            self.offsets = array("Q", values)

    def raw(self, i):
        if self.kind.size == 1:
            if self.values is None:
                return b"1" if self.data[i * self.stride] & 2 else b"0"
            return self.values[i:i + 1]
        if self.values is not None:
            return self.values[i]
        at = self.offsets[i] if self.offsets is not None else i * self.stride
        full = self.data[at] & 1
        while self.data[at] > 127:
            at += 1
        return self.kind.text(self.data[at + 1:at + 1 + (self.kind.full if full else
                                                         self.kind.plain)], full)


    def raws(self, first, last):
        """The values at positions first to last - 1: a list, or bytes for those of one bit. The list has
        numbers if that is quicker, which means that they have no X or Z."""
        if self.kind.size == 1:
            if self.values is not None:
                return self.values[first:last]
            return self.data[first * self.stride:last * self.stride:self.stride].translate(_ONE_OR_ZERO)
        if self.offsets is None and self.values is None and self.kind.size and first < last and not self.data[0] & 1:
            data, stride, size = self.data, self.stride, self.kind.plain
            skip, spare, number = stride - size, -self.kind.size % 8, int.from_bytes
            return [number(data[i:i + size], "big") >> spare
                    for i in range(first * stride + skip, last * stride + skip, stride)]
        return list(map(self.raw, range(first, last)))


class _Kind:
    """How the values of signals of one size are written."""

    def __init__(self, size, order):
        self.size, self.order = size, order      # order: "<" or ">", of the bytes of a real
        # An even number: the value follows in bits. An odd one: as characters, or a real.
        self.plain, self.full = (1, 8) if size == 0 else (-(-size // 8), size)
        if size not in (1, TEXT):
            self.split = re.compile(
                rb"(?s)([%b]|[%b][\x80-\xff]*[\x00-\x7f]).{%d}|"
                rb"([%b]|[%b][\x80-\xff]*[\x00-\x7f]).{%d}" % (
                    _bytes(0, 128), _bytes(128, 256), self.plain, _bytes(1, 128),
                    _bytes(129, 256), self.full)).findall

    def text(self, data, full):
        if self.size == 0:
            data = data if full else format(data[0], "08b").encode()
            return b"%.16g" % struct.unpack(self.order + "d", data)
        if full:
            return data.translate(_PLAIN)
        return format(int.from_bytes(data, "big") >> -self.size % 8, "b").encode()


def _bytes(first, end):
    """Every second byte value, for use inside [ ] of a regular expression."""
    return b"".join(rb"\x%02x" % i for i in range(first, end, 2))


# ------------------------------------------------------------------ the file

class _File:
    def __init__(self, f, size, progress):
        self.f, self.size, self.written = f, size, os.fstat(f.fileno()).st_mtime_ns
        self.blocks, self.pauses, self.sizes = [], [], []
        self.header = self.names = None
        self.complete = True                     # False while a simulation still adds to it
        self._places, self._kinds, self._offsets = {}, {}, None
        self._kept, self._used = OrderedDict(), 0                # what was unpacked, oldest first
        self._lock = threading.RLock()           # programs that are connected read in another thread
        self._scan(progress)

    def part(self, at, size):
        with self._lock:
            self.f.seek(at)
            data = self.f.read(size)
        if len(data) != size:
            raise ValueError("it ends too early")
        return data

    def _scan(self, progress):
        at = 0
        while at + 9 <= self.size:
            kind, length = struct.unpack(">BQ", self.part(at, 9))
            end = at + 1 + length
            if length < 8 or end > self.size:    # still being written
                break
            inside = at + 9
            if kind == HEADER:
                self.header = self.part(inside, 321)
            elif kind in (VALUES, VALUES_ALIAS, VALUES_ALIAS2):
                first, last, _ = struct.unpack(">QQQ", self.part(inside, 24))
                self.blocks.append(_Block(kind, inside + 24, end, first, last))
            elif kind == GEOMETRY:
                size, count = struct.unpack(">QQ", self.part(inside, 16))
                data = self.part(inside + 16, end - inside - 16)
                data = data if len(data) == size else _unzip(data, size)
                self.sizes = [_number(t, 0)[0] for t in _NUMBERS.findall(data)]
                if len(self.sizes) != count:
                    raise ValueError("bad list of sizes")
            elif kind in (HIERARCHY, HIERARCHY_LZ4, HIERARCHY_LZ4_TWICE):
                self.names = self._names(kind, self.part(inside, end - inside))
            elif kind == BLACKOUT:
                self._read_pauses(self.part(inside, end - inside))
            at = end
            if not progress(min(at / self.size, 1)):
                raise InterruptedError

    @staticmethod
    def _names(kind, data):
        size, = struct.unpack(">Q", data[:8])
        data = data[8:]
        if kind == HIERARCHY:
            return _sized(gzip.decompress(data), size)
        if kind == HIERARCHY_LZ4_TWICE:
            inner, at = _number(data, 0)
            data = unpack_lz4(data[at:], inner)
        return unpack_lz4(data, size)

    def _read_pauses(self, data):
        """Where $dumpoff and $dumpon were called: [(whether recording goes on, time)]"""
        count, at = _number(data, 0)
        time = 0
        for _ in range(count):
            if at >= len(data):
                break
            on = data[at] != 0
            step, at = _number(data, at + 1)
            time += step
            self.pauses.append((on, time))

    def _keep(self, key, make):
        """make(), which gives (result, size in bytes), or its result if that is still there."""
        with self._lock:
            if key in self._kept:
                self._kept.move_to_end(key)
                return self._kept[key][0]
            found = self._kept[key] = make()
            self._used += found[1]
            while self._used > MAX_KEPT and len(self._kept) > 2:
                self._used -= self._kept.popitem(last=False)[1][1]
            return found[0]

    def _check(self):
        now = os.fstat(self.f.fileno())          # a file put in its place would not matter
        if now.st_size < self.size or self.complete and now.st_mtime_ns != self.written:
            raise ValueError("it has changed since it was opened. Read it again")

    def times(self, k):
        """The times in block k; the changes refer to them by position."""
        def make():
            self._check()
            end = self.blocks[k].end - 24
            size, packed, count = struct.unpack(">QQQ", self.part(end, 24))
            data = self.part(end - packed, packed)
            table = _times(data if size == packed else _unzip(data, size))
            if table.count != count:
                raise ValueError("bad list of times")
            return table, table.size
        return self._keep(("times", k), make)

    def places(self, block):
        """(packing, places, lengths): where the changes of each signal are. Length 0: none."""
        if block not in self._places:
            at = block.at
            head = self.part(at, min(30, block.end - at))
            _, i = _number(head, 0)
            packed, i = _number(head, i)
            _, i = _number(head, i)
            at += i + packed                     # behind the values at the start of the block
            head = self.part(at, min(11, block.end - at))
            count, i = _number(head, 0)
            packing, base = head[i:i + 1], at + i
            packed, = struct.unpack(">Q", self.part(block.end - 16, 8))
            end = block.end - 24 - packed - 8
            size, = struct.unpack(">Q", self.part(end, 8))
            data = self.part(end - size, size)
            found, lengths = _chain(data, block.kind, count, end - size - base)
            self._places[block] = packing, array("Q", (base + p for p in found)), \
                array("Q", lengths)
        return self._places[block]

    def _start_values(self, block):
        head = self.part(block.at, min(30, block.end - block.at))
        size, i = _number(head, 0)
        packed, i = _number(head, i)
        _, i = _number(head, i)
        data = self.part(block.at + i, packed)
        return data if size == packed else _unzip(data, size)

    def kind(self, index):
        size = self.sizes[index]
        if size not in self._kinds:
            order = "<" if struct.unpack("<d", self.header[16:24])[0] > 2.7 else ">"
            self._kinds[size] = _Kind(size, order)
        return self._kinds[size]

    def start(self, index, k):
        """The value of a signal before the first change in block k."""
        def make():
            self._check()
            data = self._start_values(self.blocks[k])
            return data, len(data)
        data = self._keep(("start", k), make)
        if self._offsets is None:
            self._offsets = array("Q", accumulate(
                (8 if s == 0 else 0 if s == TEXT else s for s in self.sizes), initial=0))
        raw = data[self._offsets[index]:self._offsets[index + 1]]
        if len(raw) != self._offsets[index + 1] - self._offsets[index]:
            raise ValueError("bad values")
        return self.kind(index).text(raw, True) if raw else b""

    def length(self, index, k):
        """How many bytes the changes of a signal in block k take, compressed; 0: none."""
        lengths = self.places(self.blocks[k])[2]
        return lengths[index] if index < len(lengths) else 0

    def full_length(self, index, k):
        """The same without compression."""
        _, places, lengths = self.places(self.blocks[k])
        full, _ = _number(self.part(places[index], min(10, lengths[index])), 0)
        return full or lengths[index]

    def changes(self, index, k):
        """The _Changes of a signal in block k, which has some."""
        packing, places, lengths = self.places(self.blocks[k])

        def make():
            self._check()
            data = self.part(places[index], lengths[index])
            full, at = _number(data, 0)
            data = data[at:]
            if full:
                data = (unpack_lz4 if packing == b"4" else unpack_fastlz if packing == b"F"
                        else _unzip)(data, full)
            found = _Changes(data, self.kind(index))
            last = found.count and found.steps.at(found.count - 1)
            if last >= self.times(k).count:
                raise ValueError("bad values")
            return found, found.size
        # Signals that change alike share their place in the file.
        return self._keep((places[index], self.sizes[index]), make)


def _chain(data, kind, count, end):
    """The table at the end of a block: the place and length of each signal's changes."""
    places, lengths = array("Q", bytes(8 * count)), array("Q", bytes(8 * count))
    i = at = place = last = same = 0
    before = None                                # the signal whose length is not known yet
    while at < len(data):
        step = other = 0
        if kind == VALUES_ALIAS2:
            if data[at] & 1:
                step, at = _signed(data, at)
                step >>= 1
                if step <= 0:
                    same = step or same
                    other, step = -same, 0
            else:
                skip, at = _number(data, at)
                i += skip >> 1
                continue
        else:
            step, at = _number(data, at)
            if step == 0:
                other, at = _number(data, at)
            elif step & 1:
                step >>= 1
            else:
                i += step >> 1
                continue
        if other:                                # changes just like an earlier signal
            if other > i:
                raise ValueError("bad table of places")
            lengths[i], places[i] = 0, other     # filled in below
        else:
            place += step
            if before is not None:
                lengths[before] = place - last
            places[i], before, last = place, i, place
        i += 1
    if i > count:
        raise ValueError("bad table of places")
    if before is not None:
        lengths[before] = end - last
    for i, n in enumerate(lengths):
        if not n and places[i]:
            lengths[i], places[i] = lengths[places[i] - 1], places[places[i] - 1]
    return places, lengths


def _paused(times, values, pauses, unknown):
    """X while nothing was recorded, as in a VCD file."""
    if not times:                                # it could not be read
        return times, values
    changes = [(t, 1, v) for t, v in zip(times, values)]
    for on, t in pauses:
        if not on:
            changes.append((t, 2, unknown))         # after the changes at that time
    changes.sort(key=lambda c: c[:2])
    last = {t: v for t, _, v in changes}
    return array("Q", last), list(last.values())


# ------------------------------------------------------------------ for waves.py

class LazyWave(Wave):
    """A Wave whose values are read when they are needed, block by block.

    A position is the number of the block + 1, times BLOCK, plus the number of the change in it.
    0 is the value at the very start. START added to a block's first position stands for the value
    at the start of that block, which can be had without unpacking its changes."""
    BLOCK, START = 1 << 40, 1 << 39

    def __init__(self, width, real, file, index, trouble):
        self.width, self.real = width, real
        self._file, self._index, self._trouble = file, index, trouble
        self._firsts = file.firsts
        self._failed, self._starts = False, None

    # ---- blocks
    def _try(self, what, *args):
        """what(*args), or None if the file cannot be read; the signal is empty from then on."""
        if not self._failed:
            try:
                return what(*args)
            except _ERRORS as e:
                self._failed = True
                self._trouble(str(e) or type(e).__name__)
        return None

    def _has(self, k):
        return not self._failed and self._try(self._file.length, self._index, k)

    def _changes(self, k):
        return self._try(self._file.changes, self._index, k)

    def _start(self):
        """0, or -1 if there is no value at the start, or one that is replaced right away."""
        if self._starts is None:
            starts = -1
            if self._firsts and self._file.sizes[self._index] != TEXT:
                there = self._has(0) and self._changes(0)
                starts = -1 if there and there.steps.at(0) == 0 else 0
            self._starts = starts
        return -1 if self._failed else self._starts

    def _last_in(self, k):
        """The last position in block k or before it."""
        for k in range(k, -1, -1):
            if self._has(k) and (found := self._changes(k)):
                count = found.count
                if k + 1 < len(self._firsts) and self._file.blocks[k].last == self._firsts[k + 1] \
                        and self._replaced(k, found):
                    count -= 1
                if count:
                    return (k + 1) * self.BLOCK + count - 1
        return self._start()

    def _replaced(self, k, found):
        """Whether the last change in block k is followed by one at the same time in the next."""
        return self._has(k + 1) and (after := self._changes(k + 1)) and \
            after.steps.at(0) == 0 and self._try(self._file.times, k).at(
                found.steps.at(found.count - 1)) == self._firsts[k + 1]

    def _first_in(self, k):
        """The first position in block k or after it, or None."""
        for k in range(k, len(self._firsts)):
            if self._has(k) and self._changes(k):
                return self._settled((k + 1) * self.BLOCK)
        return None

    def _settled(self, i):
        """The position, or the one that replaces it at the same time in the next block."""
        k, j = divmod(i, self.BLOCK)
        found = self._changes(k - 1)
        if found and j == found.count - 1 and k < len(self._firsts) and \
                self._file.blocks[k - 1].last == self._firsts[k] and self._replaced(k - 1, found):
            return (k + 1) * self.BLOCK
        return i

    # ---- as in Wave
    def index(self, time):
        k = bisect_right(self._firsts, time) - 1
        if k < 0:
            return -1
        if self._has(k):
            found, times = self._changes(k), self._try(self._file.times, k)
            if found and times:
                j = found.steps.find(times.find(time))
                if j >= 0:
                    return self._settled((k + 1) * self.BLOCK + j)
        return self._last_in(k - 1)

    def first(self):
        return 0 if self._start() == 0 else self._first_in(0)

    def next(self, i):
        if i < 0:
            return self.first()
        k, j = divmod(i, self.BLOCK)
        if k == 0 or j >= self.START:
            return self._first_in(max(k - 1, 0))
        found = self._changes(k - 1)
        if found and j + 1 < found.count:
            return self._settled(i + 1)
        return self._first_in(k)

    def prev(self, i):
        k, j = divmod(i, self.BLOCK)
        if i <= 0:
            return -1
        return i - 1 if 0 < j < self.START else self._last_in(k - 2)

    def time(self, i):
        k, j = divmod(i, self.BLOCK)
        if k == 0 or j >= self.START:
            return self._firsts[max(k - 1, 0)]
        found, times = self._changes(k - 1), self._try(self._file.times, k - 1)
        return times.at(found.steps.at(j)) if found and times else self._firsts[k - 1]

    def raw(self, i):
        k, j = divmod(i, self.BLOCK)
        if k == 0 or j >= self.START:
            return self._try(self._file.start, self._index, max(k - 1, 0)) or b"x"
        found = self._changes(k - 1)
        return found.raw(j) if found else b"x"

    def history(self):
        times, values = array("Q"), []
        if (i := self._start()) == 0:
            times.append(self.time(0))
            values.append(self.raw(0))
        for k in range(len(self._firsts)):
            if self._has(k) and (found := self._changes(k)):
                table = array("Q", self._file.times(k).all())
                new = array("Q", map(table.__getitem__, found.steps.all()))
                if times and times[-1] == new[0]:
                    times.pop()
                    values.pop()
                times.extend(new)
                values.extend(map(found.raw, range(found.count)))
        return ([], []) if self._failed else (times, values)

    def between(self, start, end):
        i = self.index(start)
        if i >= 0:
            yield [self.raw(i)]
        for k in range(max(bisect_right(self._firsts, start) - 1, 0), bisect_right(self._firsts, end)):
            found = self._has(k) and self._changes(k)
            times = found and self._try(self._file.times, k)
            if not times:
                continue
            first = found.steps.find(times.find(start)) + 1 if start >= self._firsts[k] else 0
            last = found.steps.find(times.find(end)) + 1
            if last == found.count and k + 1 < len(self._firsts) and self._firsts[k + 1] <= end and \
                    self._file.blocks[k].last == self._firsts[k + 1] and self._replaced(k, found):
                last -= 1                        # the next block has another value for this time
            for j in range(first, last, PIECE):
                yield found.raws(j, min(j + PIECE, last))

    def _has_unknown(self, k):
        return self._has(k) and (found := self._changes(k)) and found.unknown

    def unknown_near(self, time):
        # As in Wave, but past the blocks without an X.
        if self.real or (i := self.index(time)) < 0 and self.first() is None:
            return None
        if i >= 0 and self.is_unknown(i):
            return time
        at = i
        while at > 0:
            k, j = divmod(at, self.BLOCK)
            if not self._has_unknown(k - 1):
                at = self._last_in(k - 2)
            else:
                at = self.prev(at)
            if at >= 0 and self.is_unknown(at):
                return self.time(self.next(at)) - 1
        at = self.next(i)
        while at is not None and not self.is_unknown(at):
            k = at // self.BLOCK
            at = self.next(at) if not k or self._has_unknown(k - 1) else self._first_in(k)
        return None if at is None else self.time(at)

    # ---- for drawing
    def stretches(self, start, end, per):
        """See Wave. Blocks with many changes that would take long to unpack are not looked into:
        a stretch from the start of one to the start of the next."""
        firsts, count = self._firsts, len(self._firsts)
        if not count or self._failed:
            return
        k = max(bisect_right(firsts, start) - 1, 0)
        begin = max(start, firsts[0])
        open_ = None                             # (start, first position) of blocks to look into
        while k < count and firsts[k] <= end:
            until = firsts[k + 1] if k + 1 < count else max(end, self._file.blocks[k].last)
            mark = (k + 1) * self.BLOCK + self.START
            if self._busy(k, (until - firsts[k]) / per):
                if open_:
                    yield open_[0], begin, open_[1], None
                    open_ = None
                yield begin, until, mark, mark + self.BLOCK if k + 1 < count else mark + 1
            elif open_ is None:
                # The value at the start of a block does not need the changes before it.
                i = self.index(begin) if self._has(k) and begin > firsts[k] else mark
                if i == mark and k == 0:
                    i = self.next(-1)
                open_ = begin, i
            begin, k = until, k + 1
        if open_:
            yield open_[0], begin, open_[1], None

    def _busy(self, k, pixels):
        packed = self._has(k)
        if not packed or pixels >= WIDE:
            return False
        full = self._try(self._file.full_length, self._index, k) or 0
        return full > (1 << 20 if pixels >= NARROW else 4096)

    def runs(self, first, last):
        k1, k2 = first // self.BLOCK, last // self.BLOCK
        if k1 == 0 or first % self.BLOCK >= self.START:
            yield first, 0, 0
            if last != first:
                yield from self.runs(last if last % self.BLOCK >= self.START else
                                     self.next(first), last)
            return
        for k in range(k1, k2 + 1):
            if self._has(k - 1) and (found := self._changes(k - 1)):
                yield k * self.BLOCK, first - k * self.BLOCK if k == k1 else 0, \
                    last - k * self.BLOCK if k == k2 else found.count - 1

    def run(self, key):
        if key == 0 or key % self.BLOCK:
            return [self.bits(key)]
        return [self.bits(key + j) for j in range(self._changes(key // self.BLOCK - 1).count)]


class _PausedWave(Wave):
    """A signal of a recording with $dumpoff in it, which is read whole when it is needed."""

    def __init__(self, wave, pauses):
        self.width, self.real = wave.width, wave.real
        self._wave, self._pauses, self._all = wave, pauses, None

    def history(self):
        if self._all is None:
            self._all = _paused(*self._wave.history(), self._pauses,
                                b"nan" if self.real else b"x")
        return self._all

    times = property(lambda self: self.history()[0])
    values = property(lambda self: self.history()[1])


def read(path, mark, progress):
    """A Dump of an FST file, which stays open. None if `progress` answers False.

    `mark` is the waves.stamp of the file."""
    name = Path(path).name
    f, size = open(path, "rb"), mark[1]
    try:
        if f.read(1) == bytes([WHOLE_FILE]):
            f.seek(17)
            whole = tempfile.TemporaryFile()
            with f, gzip.GzipFile(fileobj=f) as inside:
                while data := inside.read(1 << 22):
                    whole.write(data)
                    if not progress(min(f.tell() / size, 1) * 0.9):
                        return None
            whole.flush()
            f, size = whole, whole.tell()
        file = _File(f, size, progress)
    except InterruptedError:
        f.close()
        return None
    except OSError as e:
        if e.errno is not None:
            raise
        raise ValueError(f"{name} is damaged: {e}") from e
    except _ERRORS as e:
        raise ValueError(f"{name} is damaged: {e}") from e
    if file.header is None:
        raise ValueError(f"{name} is damaged: it has no header")
    start, end = struct.unpack(">QQ", file.header[:16])
    if file.names is None or not file.sizes:
        # The list of signals is written last. Until then it is in a file of its own.
        try:
            file.names = Path(path + ".hier").read_bytes()
        except OSError:
            raise ValueError(f"{name} has no list of signals, which is written last. The "
                             "simulation may not have finished.") from None
        if not file.blocks:
            raise ValueError(f"{name} has no values yet. The simulation may not have finished.")
        file.complete = False
        start, end = file.blocks[0].first, file.blocks[-1].last
    power = struct.unpack("b", file.header[64:65])[0]
    scale = 10 ** (power % 3), power - power % 3
    dump = Dump(path, Scope(""), scale, start, end, mark)

    file.firsts = array("Q", (b.first for b in file.blocks))

    def wave(index, size, real, constant):
        found = LazyWave(64 if size == 0 else 1 if size == TEXT else size, real, file, index,
                         dump.trouble)
        return found if constant or size == TEXT or not file.pauses else \
            _PausedWave(found, file.pauses)
    try:
        _hierarchy(file.names, file.sizes, dump.root, wave)
    except _ERRORS as e:
        raise ValueError(f"{name} is damaged: {e}") from e
    return dump


def _hierarchy(data, sizes, root, wave):
    def text(at):
        end = data.index(b"\0", at)
        return data[at:end].decode("utf-8", "replace"), end + 1
    here, at, known = root, 0, []
    while at < len(data):
        kind = data[at]
        at += 1
        if kind == 254:                          # a scope: its kind, name and module
            name, at = text(at + 1)
            _, at = text(at)
            name = name.lstrip("\\")
            here = here.scopes.setdefault(name, Scope(name, here))
        elif kind == 255:
            here = here.parent or here
        elif kind == 252:                        # more about what follows
            _, at = text(at + 2)
            _, at = _number(data, at)
        elif kind < 30:
            name, at = text(at + 1)
            size, at = _number(data, at)
            other, at = _number(data, at)
            if not other:
                index = len(known)
                if index == len(sizes):          # only if the simulation has not finished
                    sizes.append(0 if kind in REAL_KINDS and kind != 21 else size or TEXT)
                size = sizes[index]
                real = kind in REAL_KINDS or size in (0, TEXT)
                known.append(wave(index, size, real, kind in UNCHANGING))
            name, *where = name.split() or [""]
            here.add(name, "".join(where), known[other - 1])
        elif kind != 253:
            raise ValueError("bad list of signals")

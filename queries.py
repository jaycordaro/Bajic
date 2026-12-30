"""What the commands of commands.py do: questions about a design and its recording. No Qt in here.

    context = Context(design, dump)
    commands.run(context, "trace.drivers", {"signal": "pipe.q"})

Questions change nothing. What changes the window or its session is done by the window itself. Files are named relative to `base`.
Times are exact: they are whole steps of the recording, or an error.
"""
import hashlib
import os
import re
from bisect import bisect_left
from fractions import Fraction

import active
import commands
import tracing
import waves
from commands import SCHEMA, CommandError
from flow import Flow
from model import K, _members
from search import SIGNAL, Entry, Finder

_POWERS = {"s": 0, "ms": -3, "us": -6, "µs": -6, "ns": -9, "ps": -12, "fs": -15}
_TIME = re.compile(r"(\d+(?:\.\d*)?|\.\d+)\s*(s|ms|us|µs|ns|ps|fs)", re.A)
_SELECT = re.compile(r"\[(-?\d+)(?::(-?\d+))?\]|\.(\w+)")
MAX_CANDIDATES = 20
MAX_NAMES = 5000             # offered to complete one


class Target:
    """A signal that was asked for, or some bits of it."""

    def __init__(self, symbol, rest, entry=None):
        self.symbol, self.rest = symbol, rest    # rest: "[3]", or "" for all of it
        self.entry = entry                       # search.Entry with the one place of the signal
        self.path = symbol.hierarchicalPath
        self.type, self.bits = _walk(symbol.type, rest) if rest else (symbol.type, None)

    @property
    def range(self):
        return self.rest or tracing.range_text(self.symbol) or None


def _walk(type_, rest):
    """(type, (lowest, highest) bit) of a part such as "[3][7:4]" or ".field". The bits are None in an
    unpacked struct, where they have no fixed place."""
    lo, hi, at = 0, tracing._size(type_) - 1, 0
    placed, last = True, type_

    def wrong(why):
        return CommandError("INVALID_ARGUMENT", f"“{rest}” is not a part of this signal: {why}.")
    while at < len(rest):
        m = _SELECT.match(rest, at)
        of = last.canonicalType if last is not None else None
        if not m or of is None:
            raise wrong(f"“{rest[at:]}” cannot be used here")
        at = m.end()
        if m[3]:
            f = next((f for f in of if f.kind == K.Field and f.name == m[3]), None) \
                if of.isStruct or of.isPackedUnion or of.isUnpackedUnion else None
            if f is None:
                raise wrong(f"there is no field “{m[3]}”")
            if of.isIntegral:
                lo += f.bitOffset
                hi = lo + tracing._size(f.type) - 1
            else:
                placed = False
            last = f.type
            continue
        if of.kind == K.ScalarType or not of.hasFixedRange or not (of.isArray or of.isIntegral):
            raise wrong("it has no range")
        left, right = of.fixedRange.left, of.fixedRange.right
        first, end = int(m[1]), int(m[2] or m[1])
        if not all(min(left, right) <= i <= max(left, right) for i in (first, end)):
            raise wrong(f"the range is [{left}:{right}]")
        if first != end and (first > end) != (left > right):
            raise wrong(f"the range counts from {left} to {right}")
        size = tracing._size(of.arrayElementType) if of.isArray else 1
        a, b = sorted(abs(i - right) for i in (first, end))
        if placed:
            lo, hi = lo + a * size, lo + (b + 1) * size - 1
        last = None if m[2] else of.arrayElementType if of.isArray else None
    return last, (lo, hi) if placed and hi != float("inf") else None


class Context:
    def __init__(self, design=None, dump=None, chosen=None, window=None, base=None, link=None, tracer=None,
                 finder=None, serial=0):
        """`chosen`: places of the top modules in the recording, as for waves.Link. `window`: what does the
        commands that change the view or the session, if there is one. `link`, `tracer`, `finder`: if they are there already. `serial`: another
        one gives another revision, though nothing else is different."""
        self.design, self.dump, self.window = design, dump, window
        self.base = os.path.realpath(base or os.getcwd())
        self.link = link or (waves.Link(dump, design, chosen) if design and dump else None)
        self.tracer = tracer or (tracing.Tracer(design) if design else None)
        self.serial = serial
        self.effects = {"none", "view", "edit"}  # of the commands that "help" lists
        self.active = active.Finder(self.tracer, self.link) if self.link else None
        self.finder = finder or (Finder(design) if design else None)
        self.errors = design.problems()[0] if design else 0
        self._names = self._paths = None
        self.revision = self._revision()

    def _revision(self):
        """A short name for exactly this source and this recording."""
        if self.design is None:
            return None
        found, sm = hashlib.sha256(), self.design._sm
        for b in sm.getAllBuffers():
            found.update(sm.getSourceText(b).encode("utf-8", "surrogateescape") + b"\0")
        found.update(repr(sorted(self.design.defines)).encode())
        if self.dump:
            found.update(repr((self.dump.stamp, [(t, s and s.path) for t, s in self.link.scopes.items()])).encode())
        if self.serial:
            found.update(str(self.serial).encode())
        return "g" + found.hexdigest()[:12]

    def run(self, command, params):
        try:
            result = getattr(self, "_" + command.name.replace(".", "_"))(**params)
        finally:                                 # what could not be read must not look like an answer
            if commands.RECORDING in command.needs and self.dump.problem:
                raise CommandError("READ_FAILED", f"{self._file(self.dump.path)}: {self.dump.problem}")
        if command.name == "command.list":
            return {"schema": SCHEMA, **result}
        if command.effect == "edit":             # there may be another design or recording now
            return {"schema": SCHEMA, "revision": self.window.context().revision, **result}
        extra = [f"The source has {self.errors} error{'s' * (self.errors != 1)}, so this can be incomplete."] \
            if self.errors and commands.WINDOW not in command.needs else []
        return {"schema": SCHEMA, "revision": self.revision, **result,
                "warnings": extra + result.get("warnings", [])}

    # ---- names, places and times
    def _file(self, path):
        try:
            return os.path.relpath(os.path.realpath(path), self.base).replace(os.sep, "/")
        except ValueError:                       # another drive
            return os.path.basename(path)

    def _location(self, where):
        return {"file": self._file(where[0]), "line": where[1]}

    def _signals(self):
        """{last part of the name: [(search.Place, name in that place)]}"""
        if self._names is None:
            self._names = {}
            for e in self.finder.entries():
                if e.kind == SIGNAL:
                    each = self._names.setdefault(e.name.rpartition(".")[2], [])
                    each += [(p, e.name) for p in e.places]
        return self._names

    def _target(self, text):
        """The Target for a full path, or for the end of one if that is unique."""
        text = text.strip()
        name, names = text, self._signals()
        while name:
            found = [(p, n) for p, n in names.get(name.rpartition(".")[2], ())
                     if f"{p.path}.{n}" == name or f"{p.path}.{n}".endswith("." + name)]
            exact = [(p, n) for p, n in found if f"{p.path}.{n}" == name]
            if len(exact or found) > 1:
                paths = sorted(f"{p.path}.{n}" for p, n in found)
                raise CommandError("AMBIGUOUS_SIGNAL", f"{len(paths)} signals are named “{name}”.",
                                   candidates=paths[:MAX_CANDIDATES], total=len(paths))
            if found:
                place, own = (exact or found)[0]
                path = f"{place.path}.{own}"
                symbol = next(s for s in _members(place.symbol.body)
                              if s.kind in (K.Net, K.Variable) and s.hierarchicalPath == path)
                return Target(symbol, text[len(name):],
                              Entry(SIGNAL, own, place.symbol.definition.name, [place]))
            # Perhaps the end is a part of a signal: bus[3] or bus.valid.
            name = name[:name.rfind("[")] if name.endswith("]") and "[" in name else name.rpartition(".")[0]
        kind = next((e.kind for e in self.finder.entries() if e.kind != SIGNAL and e.definition is None
                     for p in e.places if p.path == text), None)
        raise CommandError("UNKNOWN_SIGNAL", f"“{text}” is an {kind}, not a signal." if kind else
                           f"There is no signal “{text}”.")

    def names(self, start, instances=False):
        """Paths of signals, and of instances if wanted, that begin with some text, up to their next step.
        If there are none: whole paths in which the last step begins with it."""
        if self.finder is None:
            return []
        if self._paths is None:
            signals = [f"{p.path}.{n}" for each in self._signals().values() for p, n in each]
            places = [p.path for e in self.finder.entries() if e.kind != SIGNAL and e.definition is None
                      for p in e.places]
            self._paths = [sorted(set(signals)), sorted({*signals, *places})]
        paths = self._paths[instances]
        found, i = {}, bisect_left(paths, start)
        while i < len(paths) and paths[i].startswith(start) and len(found) < MAX_NAMES:
            dot = paths[i].find(".", len(start))
            step = paths[i] if dot < 0 else paths[i][:dot + 1]
            found[step] = True
            # On to what follows everything below this step.
            i = i + 1 if dot < 0 else bisect_left(paths, step[:-1] + "/", i)
        if found or not start:
            return list(found)
        return [p for p in paths if p.rpartition(".")[2].startswith(start)][:MAX_NAMES]

    def _time(self, text):
        """A time as whole steps of the recording."""
        m = _TIME.fullmatch(text.strip())
        if not m:
            raise CommandError("INVALID_TIME", f"“{text}” is not a time. Write it with its unit, such as 60ns.")
        count, power = self.dump.scale
        steps = Fraction(m[1]) * Fraction(10) ** _POWERS[m[2]] / (count * Fraction(10) ** power)
        if steps.denominator != 1:
            raise CommandError("INVALID_TIME", f"{text} is between two steps of the recording, which are "
                               f"{self._when(1)} long.")
        if not self.dump.start <= steps <= self.dump.end:
            raise CommandError("TIME_OUT_OF_RANGE", f"{text} is outside the recording, which goes from "
                               f"{self._when(self.dump.start)} to {self._when(self.dump.end)}.")
        return int(steps)

    def time_text(self, time):
        return self._when(time)

    def _when(self, time):
        """A time as text that _time reads back: "60ns"."""
        if time is None or time < 0:
            return None
        text = self.dump.time_text(time)
        return "0s" if text == "0" else text.replace(" ", "").replace("µ", "u")

    # ---- values
    def _signal(self, target):
        """(waves.Signal, bits of it or None for all) of a Target."""
        recorded = self.link.signals(target.symbol)
        full = target.path + target.rest
        signal = max((s for s in recorded if full == s.path or full.startswith((s.path + "[", s.path + "."))),
                     key=lambda s: len(s.path), default=None)
        if signal is None and recorded:
            inside = [s for s in recorded if s.path.startswith(full)]
            if inside:
                raise CommandError("UNSUPPORTED_VALUE", f"{full} has several values. Ask for one, such as "
                                   f"{inside[0].path}.")
        if signal is None:
            raise CommandError("NOT_RECORDED", f"{full} is not in the recording.")
        if signal.wave.real:
            raise CommandError("UNSUPPORTED_VALUE", f"{full} is a real number, which has no bits.")
        rest = full[len(signal.path):]
        if not rest:
            return signal, None
        type_ = Target(target.symbol, signal.path[len(target.path):]).type
        bits = _walk(type_, rest)[1]
        if bits is None or signal.wave.width != tracing._size(type_):
            raise CommandError("UNSUPPORTED_VALUE", f"{signal.path} is recorded with another width, so its "
                               "bits cannot be told apart.")
        return signal, bits

    @staticmethod
    def _cut(text, bits):
        return text if bits is None else text[len(text) - 1 - bits[1]:len(text) - bits[0]]

    def _sample(self, target, time):
        """(waves.Signal, its bits, position of the value at a time, the value as bits)"""
        signal, bits = self._signal(target)
        i = signal.wave.index(time)
        if i < 0:
            raise CommandError("NO_SAMPLE", f"{target.path}{target.rest} has no recorded value yet at "
                               f"{self._when(time) or 'that time'}.")
        return signal, bits, i, self._cut(signal.wave.bits(i), bits)

    def _wave_value(self, signal, at, before):
        target, time = self._target(signal), self._time(at)
        found, bits, i, value = self._sample(target, time - before)
        wave, notes, last = found.wave, [], None
        for _ in range(active.MAX_BACK):
            earlier = wave.prev(i)
            if earlier < 0:                      # it has had this value from the start
                break
            if self._cut(wave.bits(earlier), bits) != value:
                last = wave.time(i)
                break
            i = earlier
        else:
            notes.append("The last change is too far back to look for.")
        part = (target.path + target.rest)[len(found.path):]
        whole = Target(target.symbol, found.path[len(target.path):]).type
        width = tracing._size(whole)
        if wave.width != width:
            notes.append(f"It is recorded with {wave.width} bits, but declared with {width}, as if parameters "
                         "differ.")
        label = found.names.get(waves.number(value)) if bits is None else None
        return {"signal": found.path, "range": part or _declared(whole), "width": len(value), "bits": value,
                **({"label": label} if label else {}), "at": self._when(time),
                "sample": "before" if before else "at", "last_change": self._when(last), "warnings": notes}

    # ---- about the design
    def _command_list(self, topic):
        if topic is not None:
            found = commands.find(topic)
            if found is None:
                raise CommandError("UNKNOWN_COMMAND", f"There is no command “{topic}”. “help” lists them.")
            return {"commands": [found.as_dict()]}
        return {"commands": [c.as_dict() for c in commands.COMMANDS.values()
                             if c.effect in self.effects and (self.window or commands.WINDOW not in c.needs)]}

    def _design_info(self):
        d, dump = self.design, self.dump
        tops = [{"path": t.path, "module": t.module,
                 "recorded_as": (s.path if (s := self.link.scopes[t.path]) else None) if dump else None}
                for t in d.tops]
        notes = [f"{t['path']} was not found in the recording." for t in tops if dump and not t["recorded_as"]]
        return {"tops": tops, "files": len(d.files), "errors": self.errors,
                "missing_files": [self._file(f) for f in d.missing],
                "recording": self._recording(), "warnings": notes}

    def _recording(self):
        dump = self.dump
        return dump and {"file": self._file(dump.path), "step": self._when(1), "start": self._when(dump.start),
                         "end": self._when(dump.end)}

    def _design_find(self, pattern, limit, offset):
        entries = self.finder.find(pattern, limit=1 << 60)[0]
        found, total = [], 0
        for e in entries:
            whole = e.definition is not None     # a module, not an instance of it
            size = 1 if whole else len(e.places)
            for p in e.places[max(offset - total, 0):max(offset + limit - total, 0)] if not whole else \
                    [None] * (offset <= total < offset + limit):
                found.append({"path": e.name, "kind": e.kind, "instances": len(e.places)} if whole else
                             {"path": f"{p.path}.{e.name}" if e.kind == SIGNAL else p.path, "kind": e.kind,
                              "module": e.module})
            total += size
        end = offset + len(found)
        return {"pattern": pattern, "items": found, "total": total, "offset": offset,
                "next_offset": end if found and end < total else None}

    def _signal_info(self, signal):
        target = self._target(signal)
        s = target.symbol
        owner = tracing._owner(s)
        port = next((p for p in owner.body.portList if p.kind == K.Port and p.internalSymbol is not None
                     and tracing._key(p.internalSymbol) == tracing._key(s)), None) if owner is not None else None
        width = tracing._size(target.type) if target.type is not None else \
            target.bits[1] - target.bits[0] + 1
        there = self.link.signals(s) if self.link else []
        return {"signal": target.path, "range": target.range, "kind": "net" if s.kind == K.Net else "variable",
                "type": str(s.type), "width": width if width != float("inf") else None,
                "direction": {"In": "input", "Out": "output", "InOut": "inout", "Ref": "ref"}.get(
                    port.direction.name) if port else None,
                "location": self._location(self.design.locate(s.location)),
                "recorded": bool(there) if self.link else None}

    # ---- traces through the code
    def _hit(self, h):
        return {"instance": h.module.path, "signal": h.signal, "range": h.range or None, "kind": h.kind,
                "location": self._location(h.where)}

    def _static(self, signal, direction):
        target, notes = self._target(signal), []
        if target.rest and target.bits is None:
            notes.append(f"{target.rest} cannot be told apart here, so this is for all of {target.path}.")
        found = self.tracer.trace([target.symbol], direction, target.bits or tracing.WHOLE)
        return {"signal": target.path, "range": target.range, "hits": [self._hit(h) for h in found.hits],
                "truncated": found.truncated, "warnings": notes}

    def _trace_drivers(self, signal):
        return self._static(signal, tracing.DRIVERS)

    def _trace_loads(self, signal):
        return self._static(signal, tracing.LOADS)

    # ---- traces through time
    def _flow(self, target, time, unknown=False):
        """(Flow, the value) that starts at a Target."""
        _, bits, _, value = self._sample(target, time)
        if self.link.signal(target.symbol) is None:
            raise CommandError("UNSUPPORTED_VALUE", f"{target.path} is an array or a struct with several values, "
                               "which cannot be followed through time.")
        flow = Flow(self.active, target.symbol, time, unknown, bits)
        if flow.root is None:
            raise CommandError("UNSUPPORTED_VALUE", f"{target.path} is recorded with another width, so it "
                               "cannot be followed.")
        return flow, value

    def _bits(self, symbol, bits, time):
        """The recorded bits of a signal at a time, or None."""
        signal = self.link.signal(symbol)
        i = signal.wave.index(time) if signal and not signal.wave.real else -1
        return self._cut(signal.wave.bits(i), bits) if i >= 0 else None

    def _step(self, step, ids):
        def side(x):
            before = step.clocked and x.time == step.time - 1
            return {"signal": x.symbol.hierarchicalPath, "range": tracing.range_text(x.symbol, x.bits) or None,
                    "bits": self._bits(x.symbol, x.bits, x.time) if x.value else None,
                    "at": self._when(step.time if before else x.time), "sample": "before" if before else "at",
                    "role": _role(x), "step": ids.get(id(x.step))}
        new = self._bits(step.symbol, step.bits, step.since)
        signal = self.link.signal(step.symbol)
        label = signal.names.get(waves.number(new)) if new and step.bits is None else None
        stop = None
        if not any(x.step for x in step.inputs):
            stop = step.end or ("it has had this value since the start" if not step.old else
                                "not followed any further" if step.inputs else "nothing before it")
        lacking = list(dict.fromkeys([*step.lacking, *(x.symbol.hierarchicalPath for x in step.inputs
                                                       if not x.value)]))
        return {"id": ids[id(step)], "signal": step.symbol.hierarchicalPath,
                "range": tracing.range_text(step.symbol, step.bits) or None,
                "old": self._bits(step.symbol, step.bits, step.since - 1) if step.old else None, "new": new,
                **({"label": label} if label else {}),
                "changed_at": self._when(step.since) if step.old else None,
                "evaluated_at": self._when(step.time), "certainty": step.certainty,
                "hits": [self._hit(h) for h in step.hits], "inputs": [side(x) for x in step.inputs],
                "missing": [self.active.why_missing(p) for p in lacking], "stop": stop, "note": step.note or None}

    def _graph(self, flow):
        ids = {id(s): f"s{n}" for n, s in enumerate(flow.steps.values(), 1)}
        edges = [{"from": ids[id(x.step)], "to": ids[id(s)], "role": _role(x)}
                 for s in flow.steps.values() for x in s.inputs if x.step]
        return ids, {"root": ids[id(flow.root)], "steps": [self._step(s, ids) for s in flow.steps.values()],
                     "edges": edges}

    def _trace_active(self, signal, at):
        target, time = self._target(signal), self._time(at)
        flow, value = self._flow(target, time)
        step = self._step(flow.root, {id(flow.root): "s1"})
        return {"signal": target.path, "range": target.range, "requested_at": self._when(time), "bits": value,
                **{k: step[k] for k in ("changed_at", "evaluated_at", "certainty", "hits", "inputs", "missing",
                                        "note")}, "truncated": False}

    def _trace_temporal(self, signal, at, max_steps):
        target, time = self._target(signal), self._time(at)
        flow, value = self._flow(target, time)
        more = flow.grow(most=max_steps)
        root = flow.root
        return {"signal": target.path, "range": target.range, "requested_at": self._when(time), "bits": value,
                "evaluated_at": self._when(root.time), "certainty": root.certainty, **self._graph(flow)[1],
                "truncated": more}

    def _trace_x(self, signal, at, nearest, max_steps):
        target, time = self._target(signal), self._time(at)
        _, bits, _, value = self._sample(target, time)
        result = {"signal": target.path, "range": target.range, "requested_at": self._when(time)}
        when = time
        if not value.strip("01"):
            when = self._unknown_near(target, time) if nearest else None
            if when is None:
                return {**result, "sampled_at": self._when(time), "bits": value, "evaluated_at": None,
                        "certainty": None, "origins": [], "root": None, "steps": [], "edges": [],
                        "truncated": False, "warnings": [
                            "It is known all the time." if nearest else "It is known at this time."]}
        flow, value = self._flow(target, when, unknown=True)
        more = flow.grow(most=max_steps)
        ids, graph = self._graph(flow)
        origins = [{"step": ids[id(s)], "signal": s.symbol.hierarchicalPath,
                    "range": tracing.range_text(s.symbol, s.bits) or None, "reason": s.end}
                   for s in flow.origins()]
        notes = [f"It is known at {self._when(time)}; this is about {self._when(when)}."] if when != time else []
        return {**result, "sampled_at": self._when(when), "bits": value,
                "evaluated_at": self._when(flow.root.time), "certainty": flow.root.certainty,
                "origins": origins, **graph, "truncated": more, "warnings": notes}

    def _unknown_near(self, target, time):
        """The last time before one at which a bit is not known, else the next. Or None."""
        signal, bits = self._signal(target)
        wave = signal.wave
        if bits is None:
            return wave.unknown_near(time)

        def bad(i):
            return bool(self._cut(wave.bits(i), bits).strip("01"))
        i, after = wave.index(time), None
        while i >= 0:
            self.tracer.tick()
            if bad(i):
                return time if after is None else after - 1
            i, after = wave.prev(i), wave.time(i)
        i = wave.index(time)
        while (i := wave.next(i)) is not None:
            self.tracer.tick()
            if bad(i):
                return wave.time(i)
        return None

    # ---- what changes the view
    def _ui_reveal(self, path):
        path = path.strip()
        places = [(e, p) for e in self.finder.entries() if e.kind != SIGNAL and e.definition is None
                  for p in e.places]
        found = [x for x in places if x[1].path == path]
        if not found:
            try:
                target = self._target(path)
            except CommandError as e:
                found = [x for x in places if x[1].path.endswith("." + path)]
                if e.code != "UNKNOWN_SIGNAL" or not found:
                    raise
                if len(found) > 1:
                    paths = sorted(p.path for _, p in found)
                    raise CommandError("AMBIGUOUS_SIGNAL", f"{len(paths)} instances are named “{path}”.",
                                       candidates=paths[:MAX_CANDIDATES], total=len(paths)) from None
            else:
                self.window.reveal(target.entry)
                return {"path": target.path, "kind": SIGNAL,
                        "location": self._location(self.design.locate(target.symbol.location))}
        e, place = found[0]
        self.window.reveal(Entry(e.kind, e.name, e.module, [place]))
        module = place.module(self.design)
        where = module.source()[:2] if module else self.design.locate(place.symbol.location)
        return {"path": place.path, "kind": e.kind, "location": self._location(where)}

    def _ui_cursor(self, at):
        return {"at": self._when(self.window.move_cursor(self._time(at)))}

    def _ui_waves_list(self):
        paths, cursors, active = self.window.shown_waves()
        return {"signals": paths, "cursors": [self._when(t) for t in cursors], "active_cursor": active + 1,
                "at": self._when(cursors[active])}

    def _ui_waves_add(self, signal):
        target, wanted, notes = self._wanted(signal)
        added = self.window.add_waves(target.symbol, wanted)
        return {"signal": target.path, "added": added, "changed": bool(added), "warnings": notes}

    def _wanted(self, signal):
        """(Target, its waves.Signals, notes) to show or to remove."""
        target, notes = self._target(signal), []
        recorded, full = self.link.signals(target.symbol), target.path + target.rest
        wanted = [s for s in recorded if s.path == full or s.path.startswith((full + "[", full + "."))]
        if not wanted:                           # some bits of one
            wanted = [s for s in recorded if full.startswith((s.path + "[", s.path + "."))]
            if wanted:
                notes.append(f"The waves show all of {wanted[0].path}, not only some bits.")
        if not wanted:
            raise CommandError("NOT_RECORDED", f"{full} is not in the recording.")
        return target, wanted, notes

    # ---- what changes the session
    def _ui_waves_remove(self, signal):
        target, wanted, notes = self._wanted(signal)
        removed = self.window.remove_waves([s.path for s in wanted])
        return {"signal": target.path, "removed": removed, "changed": bool(removed), "warnings": notes}

    def _full(self, file):
        if "\0" in file:
            raise CommandError("INVALID_ARGUMENT", "This is not the name of a file.")
        return os.path.normpath(os.path.join(self.base, os.path.expanduser(file.strip())))

    def _recording_open(self, file):
        notes = self.window.open_recording(self._full(file))
        return {"recording": self.window.context()._recording(), "warnings": notes}

    def _session_reload(self):
        before = self.dump
        notes = self.window.read_again()
        now = self.window.context()
        if now.errors:
            notes.append(f"The source has {now.errors} error{'s' * (now.errors != 1)}.")
        return {"files": len(now.design.files), "errors": now.errors, "recording_changed": now.dump is not before,
                "recording": now._recording(), "warnings": notes}

    def _session_save(self, file):
        if file is not None:
            file = self._full(file)
            if not file.lower().endswith(".bajic"):
                raise CommandError("INVALID_ARGUMENT", "The name of a session must end in .bajic.")
        return {"file": self._file(self.window.save_session(file)), "warnings": []}


def _role(x):
    return "index" if x.control and x.index else "control" if x.control else "data"


def _declared(type_):
    of = type_.canonicalType if type_ is not None else None
    if of is not None and of.hasFixedRange and (of.isArray or of.isIntegral and tracing._size(of) > 1):
        return f"[{of.fixedRange.left}:{of.fixedRange.right}]"
    return None

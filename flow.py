"""Follows a value back through time: from a signal to the code that wrote it, to what that code read,
and so on, through registers and logic.

    flow = Flow(finder, symbol, time)            # finder: active.Finder
    flow.grow()                                  # as far as MAX_STEPS allows
    flow.root, flow.steps                        # Step, each with its inputs

With `unknown`, it follows only the X (or Z) bits, back to where they come from: flow.origins().

No Qt in here.
"""
from collections import deque
from dataclasses import dataclass, field

from pyslang import ast

from active import _NOT_RUN
from model import K, X
from tracing import _real, _select_name
from waves import show

MAX_STEPS = 30               # found at once
MAX_ORIGIN = 400             # when looking for the origin of an X
MAX_SELF = 3                 # steps in a row of a signal that depends on itself, such as a counter



@dataclass(eq=False)
class Input:
    """What the code of a Step read."""
    name: str
    symbol: object
    bits: tuple              # None for all of them
    time: int
    control: bool            # a condition or an index, not data
    value: str               # as text; "" if not recorded
    changed: int = -1        # when it got that value
    unknown: bool = False    # has an X or Z
    step: object = None      # Step, if followed
    index: bool = False      # an index, not a condition


@dataclass(eq=False)
class Step:
    """One value of a signal, and where it came from."""
    name: str
    symbol: object
    bits: tuple              # None for all of them
    time: int                # when the code ran: the clock edge, for a register
    since: int               # when the signal changed
    old: str                 # as text; "" if it has had the value since the start
    new: str
    clocked: bool
    hits: list               # tracing.Hit: the code
    inputs: list = field(default_factory=list)
    end: str = ""            # why there is nothing before it
    origin: bool = False     # an X comes from here
    note: str = ""           # what to be careful about
    followed: bool = False
    again: int = 0           # how many steps in a row before it were the same signal
    certainty: str = ""      # active.Answer.certainty
    lacking: list = field(default_factory=list)  # signals that were needed but not recorded


def _whole(symbol, bits):
    """None if the bits are all of the signal."""
    size = symbol.type.bitstreamWidth
    return None if not size or bits is None or (bits[0] <= 0 and bits[1] >= size - 1) else \
        (int(bits[0]), int(min(bits[1], size - 1)))


class Flow:
    def __init__(self, finder, symbol, time, unknown=False, bits=None):
        self.finder, self.unknown = finder, unknown
        self.steps = {}                          # (path, bits, since) -> Step, in the order found
        self._queue = deque()
        symbol = _real(symbol)
        if unknown:                              # if not X now: the nearest time when it is
            signal = finder.link.signal(symbol)
            time = signal.wave.unknown_near(time) if signal else None
        self.time = time
        self.root = self._step(symbol, bits, time) if time is not None else None

    # ---- building
    def _text(self, signal, i, bits):
        if i < 0:
            return ""
        if signal.wave.real or bits is None:
            return signal.value(i)
        text = signal.wave.bits(i)
        return show(text[len(text) - 1 - bits[1]:len(text) - bits[0]], signal.radix or "hex")

    def _step(self, symbol, bits, time):
        """The Step for the value of a signal at a time; None if there is none."""
        place = self.finder.since(symbol, time, bits, self.unknown)
        if place is None:
            return None
        signal, i = place
        key = symbol.hierarchicalPath, bits, signal.wave.time(i)
        if key in self.steps:
            return self.steps[key]
        answer = self.finder.find(symbol, time, bits, self.unknown, feeds=True)
        step = self.steps[key] = Step(
            _select_name(symbol, bits), symbol, bits, answer.time, answer.since,
            self._text(signal, signal.wave.prev(i), bits), self._text(signal, i, bits),
            answer.clocked, answer.hits, certainty=answer.certainty, lacking=answer.lacking)
        for f in answer.feeds:
            step.inputs.append(self._input(f))
        # The clock edge itself says nothing about the value.
        step.inputs.sort(key=lambda x: x.control)
        if not answer.sure and answer.hits and (answer.written or answer.missing):
            step.note = "not certain" + (
                f": {self.finder.why_missing(answer.missing[0])}" if answer.missing else "")
        elif answer.differs and not self.unknown:
            step.note = "the code gives another value"
        if self.unknown:
            self._cause(step, answer, i)
        else:
            self._stop(step, answer)
        self._queue.append(step)
        return step

    def _input(self, feed):
        bits = _whole(feed.symbol, feed.bits)
        found = Input(_select_name(feed.symbol, bits), feed.symbol, bits, feed.time, feed.control, "",
                      index=feed.index)
        place = self.finder.since(feed.symbol, feed.time, bits)
        if place and (place[0].wave.real or place[0].wave.width == feed.symbol.type.bitstreamWidth):
            signal, i = place
            found.value, found.changed = self._text(signal, i, bits), signal.wave.time(i)
            if not signal.wave.real:
                text = signal.wave.bits(i)
                if bits:
                    text = text[len(text) - 1 - bits[1]:len(text) - bits[0]]
                found.unknown = bool(text.strip("01"))
        return found

    @staticmethod
    def _outside(step, answer):
        """The reason, if the value comes from outside the code that was read."""
        kinds = {h.kind for h in answer.hits}
        if not kinds:
            return "nothing drives it"
        if "not connected" in kinds:
            return "the port is not connected"
        if any(k.startswith("top-level") for k in kinds):
            return "comes from outside the design"
        if any("no source" in k for k in kinds):
            return "from a module without source"
        if kinds <= _NOT_RUN | {"initial value"}:
            return "set by " + ("its initial value" if "initial value" in kinds else
                                f"{min(kinds)} code" if kinds == {"initial"} else f"a {min(kinds)}")
        return ""

    def _stop(self, step, answer):
        step.end = self._outside(step, answer)
        if step.end or step.inputs:
            return
        if answer.written:
            step.end = "a constant"
        elif not step.old:
            step.end = "not written since the start"
        else:
            step.end = "no telling which code wrote it"

    # ---- where an X comes from
    def _cause(self, step, answer, i):
        """Say why the value is unknown, if that does not come from an input of the code."""
        if self._next(step):
            return
        step.origin = True
        step.end = self._outside(step, answer)
        if step.end:
            return
        if "z" in step.new.lower() and not answer.written:
            step.end = "no driver is on, so it floats"
        elif answer.conflict:
            step.end = "drivers give different values"
        elif answer.written and answer.unknown:
            step.end = "the code itself gives X"
        elif not answer.written and not step.old:
            step.end = "not written since the start" + (
                "" if self._reset(answer) else ", and it has no reset")
        elif any(not x.value for x in step.inputs):
            missing = next(x.name for x in step.inputs if not x.value)
            step.end, step.origin = f"perhaps from {missing}, which is not recorded", False
        elif answer.differs:
            step.end = "the code gives a known value: forced, or other source"
        else:
            step.end = "no input of the code is unknown"

    @staticmethod
    def _reset(answer):
        """Whether some clocked code gives the signal a constant."""
        found = []
        for c in answer.code:
            def visit(n, c=c):
                if isinstance(n, ast.Expression) and n.kind == X.Assignment:
                    target = c.body._select(n.left)
                    if target and target[0].hierarchicalPath == c.key[0] \
                            and c.body._constant(n.right) is not None:
                        found.append(n)
                return ast.VisitAction.Advance
            if c.node.kind == K.ProceduralBlock:
                c.node.body.visit(visit)
        return bool(found)

    # ---- going on
    def _next(self, step):
        """The inputs worth following: data, or if there is none, the conditions that changed last."""
        inputs = [x for x in step.inputs if x.value]
        if self.unknown:
            inputs = [x for x in inputs if x.unknown]
        data = [x for x in inputs if not x.control]
        if data or not inputs:
            return data
        if self.unknown:
            return inputs
        last = max(x.changed for x in inputs)
        return [x for x in inputs if x.changed == last]

    def follow(self, step, everything=False, most=None):
        """Find the Steps of a step's inputs; `everything`: of its conditions too. `most`: steps in all.

        False if there was no room for some."""
        for x in [x for x in step.inputs if x.value] if everything else self._next(step):
            if x.step is None and most and len(self.steps) >= most:
                return False
            if x.step is None:
                x.step = self._step(x.symbol, x.bits, x.time)
                if x.step and x.step.name == step.name and x.step is not step:
                    x.step.again = step.again + 1
        step.followed = True
        return True

    def grow(self, more=None, most=None):
        """Follow the nearest open steps until there are `more` new ones. Whether any are left.

        `most`: never have more steps than that in all."""
        limit = most or len(self.steps) + (more or (MAX_ORIGIN if self.unknown else MAX_STEPS))
        later = []
        while self._queue and len(self.steps) < limit:
            step = self._queue.popleft()
            # A value since the start has no time at which something made it.
            if step.followed or step.end or not (step.old or self.unknown or step is self.root):
                continue
            if step.again >= MAX_SELF and not self.unknown and not more:
                later.append(step)
                continue
            if not self.follow(step, most=most):
                later.insert(0, step)
                break
        self._queue.extend(later)
        if self.unknown and not self._queue:
            self._loops()
        return any(not s.followed and not s.end and (s.old or self.unknown or s is self.root)
                   for s in self._queue)

    def _loops(self):
        """An X that only goes round in a circle was there from the start: a register without reset."""
        reached = set()
        queue = deque(s for s in self.steps.values() if s.origin or s.end)
        readers = {}
        for s in self.steps.values():
            for x in s.inputs:
                if x.step:
                    readers.setdefault(x.step, []).append(s)
        while queue:
            s = queue.popleft()
            if s not in reached:
                reached.add(s)
                queue.extend(readers.get(s, ()))
        for s in self.steps.values():
            if s not in reached and s.clocked and not s.old:
                s.origin, s.end = True, "never reset: it only depends on its own old value"

    def origins(self):
        return [s for s in self.steps.values() if s.origin]

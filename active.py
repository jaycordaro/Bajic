"""Finds the code that gave a signal its value, using what a simulation recorded.

    answer = Finder(tracer, link).find(symbol, time)
    answer.time, answer.hits                     # when the value came, and from where

The last change up to the time is looked up. Then every procedure and assign that can drive the changed
bits is run once, with the recorded values of the signals it reads: those just before the clock edge for
clocked code, those after the change for the rest. What it writes last is the active driver.

No Qt in here.
"""
from bisect import bisect_left
from dataclasses import dataclass, field

import pyslang
from pyslang import ast

from model import K, X
from tracing import DRIVERS, WHOLE, Hit, _Body, _key, _overlap, _real, _size

S = ast.StatementKind
B = ast.BinaryOperator
U = ast.UnaryOperator
T = ast.TimingControlKind
C = ast.CaseStatementCondition
E = ast.EdgeKind
MAX_STEPS = 20000            # statements run in one procedure
MAX_EDGES = 2000             # looked at for the last write of a value that never changed

_VALUES = (X.NamedValue, X.HierarchicalValue)
_SIGNALS = {K.Net, K.Variable, K.ModportPort}
_ONCE = {"initial value"}
_NOT_RUN = {"gate", "function or task", "initial", "final"}


@dataclass
class Answer:
    time: int = None         # when the signal got its value
    old: str = ""            # bits before; "" if it has had one value since the start
    new: str = ""
    hits: list = field(default_factory=list)
    sure: bool = False       # whether the hits are the drivers, and not just possible ones
    missing: list = field(default_factory=list)  # signals that were needed but not recorded
    differs: bool = False    # the source gives another value than was recorded


@dataclass
class _Write:
    symbol: object
    key: tuple
    bits: tuple
    exact: bool              # whether these bits are known to be the ones written
    value: str               # as bits; None if not known
    loc: object
    sure: bool
    won: set = field(default_factory=set)        # the bits for which no later write counts


class _CannotRun(Exception):
    """`missing`: path of the signal that would have been needed, if that is why."""

    def __init__(self, missing=""):
        self.missing = missing


class _Leave(Exception):
    """break, continue or return."""

    def __init__(self, kind):
        self.kind = kind


def _bits(value):
    """A slang ConstantValue as a string of 0, 1, x and z, or None."""
    v = value.value if value else None
    if not isinstance(v, pyslang.SVInt):
        return None
    if not v.hasUnknown:
        return format(int(v) & ((1 << v.bitWidth) - 1), f"0{v.bitWidth}b")
    return "".join(str(v[i]) for i in range(v.bitWidth - 1, -1, -1)).lower()


def _constant(bits, signed):
    v = pyslang.SVInt(f"{len(bits)}'b{bits}")
    v.setSigned(signed)
    return pyslang.ConstantValue(v)


def _truth(bits):
    """"1", "0" or "x"; None if not known."""
    if bits is None:
        return None
    return "1" if "1" in bits else "0" if not bits.strip("0") else "x"


def _int(bits, signed):
    value = int(bits, 2)
    return value - (1 << len(bits)) if signed and bits[0] == "1" else value


def _fits(value, item, how):
    """Whether a case item is the one for a value."""
    if value is None or item is None:
        return None
    wild = {C.WildcardJustZ: "z", C.WildcardXOrZ: "xz", C.Inside: "xz"}.get(how, "")
    return all(a == b or b in wild or (a in wild and how != C.Inside) for a, b in zip(value, item))


# ------------------------------------------------------------------ running one procedure

class _Run(_Body):
    """One pass through a procedure or an assign with given values. Collects what it writes."""

    def __init__(self, body, value_of):
        """`value_of(symbol)`: bits of a signal, or None if not recorded."""
        self.module = body.module
        self.context = ast.EvalContext(body.module.symbol, ast.EvalFlags.IsScript)
        self.context.pushEmptyFrame()
        self.value_of = value_of
        self.values = {}                         # key -> bits, of signals slang cannot be given
        self.unknown = set()                     # keys of signals without a known value
        self.missing = {}                        # path -> True, of the ones that mattered
        self.given = set()
        self.writes, self.sure, self.steps = [], True, 0

    def _prepare(self, node):
        """Give slang the values of all signals in a piece of code."""
        def visit(n):
            if isinstance(n, ast.Expression) and n.kind in _VALUES and n.symbol.kind in _SIGNALS:
                own, real = _key(n.symbol), _real(n.symbol)
                if own not in self.given and not self._local(real):
                    self.given.add(own)
                    bits = self.value_of(real)
                    self._set(real, bits)
                    if bits is not None and n.symbol is not real:
                        self.context.createLocal(n.symbol, _constant(bits, n.symbol.type.isSigned))
            return ast.VisitAction.Advance
        node.visit(visit)

    @staticmethod
    def _local(symbol):
        return symbol.parentScope.isProceduralContext

    # ---- values
    def _hard(self, e):
        """Whether slang cannot evaluate e by itself."""
        found = []

        def visit(n):
            if isinstance(n, ast.Expression) and (n.kind == X.HierarchicalValue or (
                    n.kind == X.NamedValue and _key(_real(n.symbol)) in self.unknown)):
                found.append(n)
                return ast.VisitAction.Interrupt
            return ast.VisitAction.Advance
        e.visit(visit)
        return bool(found)

    def _eval(self, e):
        """The bits of an expression, or None if they cannot be known."""
        if not self._hard(e):
            return _bits(e.eval(self.context))
        if e.kind in _VALUES:
            key = _key(_real(e.symbol))
            if key in self.unknown:
                self.missing[key[0]] = True
                return None
            if key in self.values:
                return self.values[key]
            return _bits(e.eval(self.context))   # a constant
        width = _size(e.type)
        if e.kind == X.Conversion:
            if not (e.type.isIntegral and e.operand.type.isIntegral):
                return None
            v = self._eval(e.operand)
            if v is None:
                return None
            lead = v[0] if e.operand.type.isSigned else "0"
            return v.rjust(width, lead)[-width:]
        if e.kind in (X.MemberAccess, X.ElementSelect, X.RangeSelect):
            if not e.value.type.isIntegral or (part := self._part(e)) is None:
                self._eval(e.value)              # notes what is missing
                return None
            v = self._eval(e.value)
            return v and v[len(v) - 1 - part[1]:len(v) - part[0]]
        if e.kind == X.Concatenation:
            parts = [self._eval(o) for o in e.operands]
            return None if None in parts else "".join(parts)
        if e.kind == X.ConditionalOp:
            truth = self._conditions(e.conditions)
            if truth is not None:
                return self._eval(e.left if truth else e.right)
            a, b = self._eval(e.left), self._eval(e.right)
            return a if a == b else None
        if e.kind == X.UnaryOp:
            return self._unary(e.op, self._eval(e.operand))
        if e.kind == X.BinaryOp:
            return self._binary(e, width)
        return None

    def _unary(self, op, v):
        if v is None:
            return None
        if op == U.LogicalNot:
            return {"1": "0", "0": "1", "x": "x"}[_truth(v)]
        if op == U.BitwiseNot:
            return "".join({"0": "1", "1": "0"}.get(b, "x") for b in v)
        if op == U.BitwiseOr:
            return _truth(v)
        if op == U.BitwiseNor:
            return self._unary(U.LogicalNot, v)
        if op in (U.BitwiseAnd, U.BitwiseNand):
            found = "0" if "0" in v else "x" if v.strip("1") else "1"
            return found if op == U.BitwiseAnd else self._unary(U.BitwiseNot, found)
        if op in (U.BitwiseXor, U.BitwiseXnor):
            return "x" if v.strip("01") else str((v.count("1") + (op == U.BitwiseXnor)) % 2)
        if op == U.Plus:
            return v
        if op == U.Minus and not v.strip("01"):
            return format(-int(v, 2) & ((1 << len(v)) - 1), f"0{len(v)}b")
        return None

    def _binary(self, e, width):
        op, a, b = e.op, self._eval(e.left), None
        if op in (B.LogicalAnd, B.LogicalOr):    # one side can be enough
            ends = "0" if op == B.LogicalAnd else "1"
            a = _truth(a)
            if a == ends:
                return ends
            b = _truth(self._eval(e.right))
            if b == ends:
                return ends
            return None if None in (a, b) else "x" if "x" in (a, b) else \
                "1" if op == B.LogicalAnd else "0"
        b = self._eval(e.right)
        if a is None or b is None:
            return None
        if op in (B.BinaryAnd, B.BinaryOr, B.BinaryXor, B.BinaryXnor):
            def one(p, q):
                if op == B.BinaryAnd:
                    return "0" if "0" in (p, q) else "1" if p == q == "1" else "x"
                if op == B.BinaryOr:
                    return "1" if "1" in (p, q) else "0" if p == q == "0" else "x"
                return "x" if p in "xz" or q in "xz" else \
                    str(int((p != q) == (op == B.BinaryXor)))
            return "".join(map(one, a, b))
        if op in (B.CaseEquality, B.CaseInequality):
            return str(int((a == b) == (op == B.CaseEquality)))
        if (a + b).strip("01"):
            if op in (B.Equality, B.Inequality):
                if any(p != q and p in "01" and q in "01" for p, q in zip(a, b)):
                    return str(int(op == B.Inequality))
                return "x"
            return None
        signed = e.left.type.isSigned and e.right.type.isSigned
        m, n = _int(a, signed), _int(b, signed)
        test = {B.Equality: m == n, B.Inequality: m != n, B.LessThan: m < n,
                B.LessThanEqual: m <= n, B.GreaterThan: m > n, B.GreaterThanEqual: m >= n}
        if op in test:
            return str(int(test[op]))
        number = {B.Add: lambda: m + n, B.Subtract: lambda: m - n, B.Multiply: lambda: m * n,
                  B.LogicalShiftLeft: lambda: m << min(int(b, 2), width),
                  B.LogicalShiftRight: lambda: int(a, 2) >> int(b, 2)}.get(op)
        return format(number() & ((1 << width) - 1), f"0{width}b") if number else None

    def _constant(self, e):                      # for _select: an index, with the values of now
        v = self._eval(e)
        return None if v is None or v.strip("01") else _int(v, e.type.isSigned)

    def _conditions(self, conditions):
        """True, False, or None if not known."""
        result = True
        for c in conditions:
            truth = _truth(self._eval(c.expr)) if c.pattern is None else None
            if truth is not None and truth != "1":
                return False
            if truth is None:
                result = None
        return result

    # ---- writes
    def assign(self, e):
        """Run an assignment."""
        value = None
        if e.kind == X.UnaryOp:                  # i++
            target, blocking = e.operand, True
            if not self._hard(e):
                e.eval(self.context)
                value = self._eval(target)
        else:
            target, blocking = e.left, not e.isNonBlocking
            if not e.isCompound:
                value = self._eval(e.right)
            elif not self._hard(e):
                value = _bits(e.eval(self.context))
        loc = None if e.kind == X.UnaryOp else self._chosen(e.right)
        found = []
        self._targets(target, value, loc, found)
        self.writes += found
        if not blocking:
            return
        for w in found:                          # what follows reads the new value
            size, now = _size(w.symbol.type), self.values.get(w.key)
            if not (self.sure and w.exact and w.value is not None):
                now = None
            elif len(w.value) == size:
                now = w.value
            elif now is not None and w.key not in self.unknown:
                now = now[:size - 1 - w.bits[1]] + w.value + now[size - w.bits[0]:]
            else:
                now = None
            self._set(w.symbol, now)

    def _targets(self, e, value, loc, found):
        """Split what is written over the signals on the left side."""
        if e.kind == X.Concatenation:
            at = 0
            for o in e.operands:
                size = _size(o.type)
                self._targets(o, value and value[at:at + size], loc, found)
                at += size
        elif e.kind == X.Conversion:
            self._targets(e.operand, None, loc, found)
        elif part := self._select(e):
            symbol, bits, exact = part
            if value is not None and len(value) != bits[1] - bits[0] + 1:
                value = None
            found.append(_Write(symbol, _key(symbol), bits, exact, value, loc or e.sourceRange.start,
                                self.sure))

    def _chosen(self, e):
        """Where the operand is that ?: picks, or None if there is no ?: or no saying."""
        loc = None
        while True:
            if e.kind == X.Conversion:
                e = e.operand
            elif e.kind == X.ConditionalOp and (t := self._conditions(e.conditions)) is not None:
                e = e.left if t else e.right
                loc = e.sourceRange.start
            else:
                return loc

    # ---- statements
    def _maybe(self, *statements):
        """Run statements of which it is not known whether they are."""
        sure, self.sure = self.sure, False
        for s in statements:
            if s is not None:
                try:
                    self.run(s)
                except _Leave:
                    pass
        self.sure = sure

    def run(self, s):
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise _CannotRun
        k = s.kind
        if k == S.List:
            for x in s.list:
                self.run(x)
        elif k == S.Block:
            if s.blockKind != ast.StatementBlockKind.Sequential:
                raise _CannotRun
            self.run(s.body)
        elif k == S.ExpressionStatement:
            e = s.expr
            if e.kind == X.Assignment or (e.kind == X.UnaryOp and e.op in (
                    U.Preincrement, U.Predecrement, U.Postincrement, U.Postdecrement)):
                self.assign(e)
            elif e.kind == X.Call and not e.isSystemCall:
                raise _CannotRun                 # a task can write anything
        elif k == S.Conditional:
            truth = self._conditions(s.conditions)
            if truth is None:
                self._maybe(s.ifTrue, s.ifFalse)
            elif truth:
                self.run(s.ifTrue)
            elif s.ifFalse is not None:
                self.run(s.ifFalse)
        elif k == S.Case:
            self._case(s)
        elif k == S.VariableDeclaration:
            v = s.symbol
            bits = "x" * _size(v.type) if v.type.isIntegral else None
            self._set(v, self._eval(v.initializer) if v.initializer is not None else bits)
        elif k in (S.ForLoop, S.WhileLoop, S.DoWhileLoop, S.RepeatLoop, S.ForeachLoop):
            self._loop(s)
        elif k in (S.Break, S.Continue, S.Return):
            if not self.sure:
                raise _CannotRun                 # what follows may or may not run
            raise _Leave(k)
        elif k == S.Timed:
            if s.timing.kind != T.Delay:
                raise _CannotRun
            self.run(s.stmt)
        elif k not in (S.Empty, S.ImmediateAssertion, S.ConcurrentAssertion, S.EventTrigger):
            raise _CannotRun

    def _set(self, symbol, bits):
        """Give a signal or variable a value, or None for an unknown one."""
        key = _key(symbol)
        if bits is None:
            self.unknown.add(key)
        else:
            self.unknown.discard(key)
            self.values[key] = bits
            # slang keeps its own copy, for the symbol that the code names.
            self.context.createLocal(symbol, _constant(bits, symbol.type.isSigned))

    def _case(self, s):
        value, sure = self._eval(s.expr), True
        for item in s.items:
            for e in item.expressions:
                if e.kind == X.ValueRange:
                    ends = self._constant(e.left), self._constant(e.right)
                    n = None if value is None or value.strip("01") else \
                        _int(value, s.expr.type.isSigned)
                    fits = None if n is None or None in ends else ends[0] <= n <= ends[1]
                else:
                    fits = _fits(value, self._eval(e), s.condition)
                if fits and sure:
                    self.run(item.stmt)
                    return
                if fits is None or fits:
                    sure = False
                    self._maybe(item.stmt)
                    break
        if s.defaultCase is not None:
            if sure:
                self.run(s.defaultCase)
            else:
                self._maybe(s.defaultCase)

    def _loop(self, s):
        k, rounds = s.kind, None
        if k == S.ForLoop:
            for v in s.loopVars:
                self._set(v, self._eval(v.initializer) if v.initializer else None)
            for e in s.initializers:
                self.assign(e)
        elif k == S.RepeatLoop:
            rounds = self._constant(s.count)
            if rounds is None:
                raise _CannotRun
        elif k == S.ForeachLoop:
            self._foreach(s, list(s.loopDims))
            return
        first = k == S.DoWhileLoop
        while rounds is None or rounds > 0:
            if rounds is not None:
                rounds -= 1
            elif not first:
                test = s.stopExpr if k == S.ForLoop else s.cond
                truth = _truth(self._eval(test)) if test is not None else "1"
                if truth is None:
                    raise _CannotRun
                if truth != "1":
                    break
            first = False
            if not self._round(s.body):
                break
            if k == S.ForLoop:
                for e in s.steps:
                    self.assign(e)
            elif k == S.DoWhileLoop:
                if (truth := _truth(self._eval(s.cond))) is None:
                    raise _CannotRun
                if truth != "1":
                    break

    def _round(self, body):
        """Run a loop's body once; whether the loop goes on."""
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise _CannotRun
        try:
            self.run(body)
        except _Leave as leave:
            if leave.kind == S.Return:
                raise
            return leave.kind == S.Continue
        return True

    def _foreach(self, s, dims):
        if not dims:
            return self._round(s.body)
        d = dims[0]
        if d.loopVar is None:
            return self._foreach(s, dims[1:])
        if d.range is None:
            raise _CannotRun
        step = 1 if d.range.right >= d.range.left else -1
        for i in range(d.range.left, d.range.right + step, step):
            self._set(d.loopVar, format(i & 0xffffffff, "032b"))
            if not self._foreach(s, dims[1:]):
                return False
        return True


# ------------------------------------------------------------------ the driver of a signal

class Finder:
    def __init__(self, tracer, link):
        self.tracer, self.link = tracer, link

    def find(self, symbol, time):
        """The Answer for a signal and a time, or None if it has no recorded value then."""
        signal = self.link.signal(_real(symbol))
        i = signal.wave.index(time) if signal else -1
        if i < 0:
            return None
        wave = signal.wave
        while i and wave.values[i] == wave.values[i - 1]:         # recorded again
            i -= 1
        new, old = wave.bits(i), wave.bits(i - 1) if i else ""
        answer = Answer(wave.times[i], old, new)
        when = wave.times[i] if i else time      # without a change: whatever keeps the value now
        runs = [WHOLE] if wave.real else _runs(old, new)
        done, edges, sure = {}, [], True
        all_bits = 0, wave.width - 1
        whole = {}                               # (signal, code) -> its bits that are this signal
        if i and not wave.real:
            for c in self.tracer.trace([symbol], DRIVERS, all_bits).code:
                whole[c.key, id(c.node)] = c.bits
        for run in runs:
            result = self.tracer.trace([symbol], DRIVERS, run)
            for h in result.hits:
                if not h.code:
                    self._add(answer, h)
            for c in result.code:
                if c.kind in _ONCE and i:
                    continue
                at, found, known = self._of_code(c, when, done, answer)
                sure = sure and known
                for w in found:
                    where = self.tracer.design.locate(w.loc)
                    self._add(answer, Hit(c.body.module, c.kind, c.signal, where,
                                          self.tracer._line(where)))
                    if at is not None:
                        edges.append(at)
                    if known and i and w.value and not wave.real:
                        # All it wrote, changed or not, if the signals correspond bit by bit.
                        for bits, asked in ((whole.get((c.key, id(c.node))), all_bits),
                                            (c.bits, run)):
                            if bits and bits[1] - bits[0] == asked[1] - asked[0]:
                                w.won &= set(range(bits[0], bits[1] + 1))
                                self._compare(answer, w, bits[0] - asked[0], new)
                                break
        answer.sure = bool(answer.hits) and (sure or len(answer.hits) == 1)
        if not answer.hits:
            answer.hits = self.tracer.trace([symbol], DRIVERS).hits
        if answer.sure:
            answer.missing.clear()
        if edges:
            answer.time = max(edges)
        return answer

    @staticmethod
    def _add(answer, hit):
        if not any((h.where, h.module.path) == (hit.where, hit.module.path) for h in answer.hits):
            answer.hits.append(hit)

    @staticmethod
    def _compare(answer, write, shift, new):
        """`shift`: how much higher the bits are in the written signal than in the asked one."""
        for b in write.won:
            got = write.value[len(write.value) - 1 - (b - write.bits[0])]
            if got in "01" and got != new[len(new) - 1 - (b - shift)]:
                answer.differs = True

    def _of_code(self, c, time, done, answer):
        """(time of the clock edge or None, the writes that count, whether that is certain)."""
        if c.kind in _NOT_RUN or c.kind in _ONCE:
            return None, self._all(c), c.kind == "gate" or c.kind in _ONCE
        key = c.body.module.path, c.node.location.offset, id(c.node)
        if key not in done:
            try:
                done[key] = self._run(c, time)
            except _CannotRun as why:
                done[key] = None
                if why.missing and why.missing not in answer.missing:
                    answer.missing.append(why.missing)
        if done[key] is None:
            return None, self._all(c), False
        at, run = done[key]
        if at is not None and not answer.old:    # clocked, but perhaps not written at that edge
            for _ in range(MAX_EDGES):
                if any(w.key == c.key and _overlap(w.bits, c.bits) for w in run.writes):
                    break
                try:
                    at, run = self._run(c, at - 1)
                except _CannotRun:               # no edge before
                    break
        later, found, known = set(), [], True
        for w in reversed(run.writes):           # the last write counts
            if w.key != c.key or (c.kind == "assign" and w.value and not w.value.strip("z")):
                continue                         # another signal, or not driving a bus
            w.won = set(range(w.bits[0], int(w.bits[1]) + 1)) - later
            asked = any(c.bits[0] <= b <= c.bits[1] for b in w.won)
            if asked:
                found.append(w)
            if w.sure and w.exact:
                later |= w.won
            elif asked:
                known = False
        if not known:
            answer.missing += [p for p in run.missing if p not in answer.missing]
        return at, found, known

    @staticmethod
    def _all(c):
        """Every write of the signal in code that cannot be run."""
        return [_Write(None, u.key, u.bits, False, None, u.loc, False) for u in c.body.uses[c.key]
                if u.write and u.node is c.node and _overlap(u.bits, c.bits)]

    # ---- one procedure
    def _run(self, c, time):
        """(time of the clock edge or None, the _Run) for code at a time."""
        node = c.node
        if node.kind != K.ProceduralBlock:
            run = _Run(c.body, lambda s: self._value(s, time))
            if node.kind == K.ContinuousAssign:
                run._prepare(node.assignment)
                run.assign(node.assignment)
            else:                                # wire x = a;
                run._prepare(node.initializer)
                run.writes.append(_Write(node, c.key, (0, _size(node.type) - 1), True,
                                         run._eval(node.initializer),
                                         run._chosen(node.initializer) or node.location, True))
            return None, run
        body, edge, fired = node.body, None, set()
        if body.kind == S.Timed:
            timing, body = body.timing, body.stmt
            if timing.kind == T.Delay:           # always #5 clk = ~clk
                edge = time
            elif timing.kind in (T.SignalEvent, T.EventList):
                events = timing.events if timing.kind == T.EventList else [timing]
                if any(e.kind != T.SignalEvent for e in events):
                    raise _CannotRun
                events = [e for e in events if e.edge != E.None_]
                if events:
                    edge, fired = self._edge(events, time)
            elif timing.kind != T.ImplicitEvent:
                raise _CannotRun

        def value(symbol):
            if edge is None or _key(symbol) in fired:
                return self._value(symbol, time if edge is None else edge)
            return self._value(symbol, edge, before=True)
        run = _Run(c.body, value)
        run._prepare(body)
        try:
            run.run(body)
        except _Leave:
            pass
        return edge, run

    def _edge(self, events, time):
        """(time of the last edge up to a time, keys of the signals in the event list)."""
        last, keys = None, set()
        for e in events:
            if e.expr.kind not in _VALUES or e.iffCondition is not None:
                raise _CannotRun
            symbol = _real(e.expr.symbol)
            keys.add(_key(symbol))
            signal = self.link.signal(symbol)
            if signal is None:
                raise _CannotRun(symbol.hierarchicalPath)
            i = signal.wave.index(time)
            while i > 0:
                a, b = signal.wave.bits(i - 1)[-1], signal.wave.bits(i)[-1]
                rises, falls = (a == "0" or b == "1"), (a == "1" or b == "0")
                if a != b and (rises and e.edge != E.NegEdge or falls and e.edge != E.PosEdge):
                    last = max(last or 0, signal.wave.times[i])
                    break
                i -= 1
        if last is None:
            raise _CannotRun
        return last, keys

    def _value(self, symbol, time, before=False):
        signal = self.link.signal(symbol) if symbol.kind in (K.Net, K.Variable) else None
        if signal is None or signal.wave.real or signal.wave.width != _size(symbol.type):
            return None
        wave = signal.wave
        i = bisect_left(wave.times, time) - 1 if before else wave.index(time)
        return wave.bits(i) if i >= 0 else None


def _runs(old, new):
    """(lowest, highest) of each group of neighbouring bits that changed."""
    if not old:
        return [(0, len(new) - 1)]
    runs = []
    for b, (x, y) in enumerate(zip(reversed(old), reversed(new))):
        if x != y:
            if runs and runs[-1][1] == b - 1:
                runs[-1] = runs[-1][0], b
            else:
                runs.append((b, b))
    return runs

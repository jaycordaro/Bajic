"""Finds the clock of every register, and the places where a signal goes from one clock to another.

    clocks = Clocks(design)
    clocks.domains                       # list of Domain, the one with the most registers first
    clocks.crossings                     # list of Crossing, the ones to look at first

The code of all instances is read into one graph: what each group of bits is computed from, through
assigns, procedures and ports. A clock is followed back to where it comes from, so that a clock that only
passes a gate stays the same clock. Then every register is followed back to the registers before it.

What is found is structure: whether the synchronizer is there, not whether the protocol around it is right.
Selects that are not constant count as the whole signal, so a crossing can be listed that never happens.

No Qt in here.
"""
import re
from collections import deque
from dataclasses import dataclass, field

from pyslang import ast

from model import _INCDEC, K, X, Module, _flatten, _members
from tracing import _IN, _OUT, _SELECTS, WHOLE, Hit, _Body, _key, _overlap, _real, _select_name, _size

S = ast.StatementKind
B = ast.BinaryOperator
U = ast.UnaryOperator
T = ast.TimingControlKind
E = ast.EdgeKind

BAD, CHECK, RELATED, OK = "bad", "check", "related", "ok"
_ORDER = [BAD, CHECK, RELATED, OK]
MAX_ROUNDS = 5000            # of all loops in one procedure; after that, indexes are not known
MAX_BITS = 256               # of one crossing that are looked at one by one
GUARD = 3                    # registers between a synchronizer and the enable it leads to
_CLOCK = re.compile(r"clk|clock|(^|_)ck(_|$)", re.I)
_SIGNALS = {K.Net, K.Variable, K.ModportPort, K.FormalArgument}


# ------------------------------------------------------------------ what the GUI sees

@dataclass(eq=False)
class Domain:
    """One clock, and the registers that run on it."""
    name: str                # path of the signal the clock starts at
    symbol: object
    how: str                 # "input", "register", "logic", "no source", "simulation" or "undriven"
    parents: list = field(default_factory=list)      # Domains it is made from
    bits: int = 0            # of registers
    memory: int = 0          # bits of memories
    edges: set = field(default_factory=set)          # "rising", "falling"
    gated: bool = False      # whether some registers get it through logic
    number: int = 0          # place in Clocks.domains

    def related(self, other):
        """Whether both come from the same clock."""
        return bool(self._sources() & other._sources())

    def _sources(self, seen=None):
        seen = seen if seen is not None else set()
        if self not in seen:
            seen.add(self)
            for p in self.parents:
                p._sources(seen)
        return seen


@dataclass(eq=False)
class Crossing:
    status: str              # BAD, CHECK, RELATED or OK
    what: str                # "2-stage synchronizer", "no synchronizer", ...
    source: str              # path of the register it comes from, with bits
    target: str              # path of the register that samples it, with bits
    start: Domain            # None for an input of the design
    end: Domain
    hit: Hit                 # the code that writes the target
    source_hit: Hit          # and the source
    why: str = ""            # what to look at
    count: int = 1           # registers, for a reset
    symbol: object = None    # the input, if it comes from one


# ------------------------------------------------------------------ the graph

@dataclass(slots=True)
class _Dep:
    """Bits of a signal that something is computed from."""
    key: tuple
    symbol: object
    bits: tuple
    to: tuple                # the bits computed from them
    exact: bool              # they correspond one to one
    plain: bool = True       # copied or inverted, not combined with anything
    control: bool = False    # decides whether or which, but is not the data
    gate: bool = False       # combined by AND with something that can hold it back

    def only(self, to):
        """The part for some of the computed bits, or None."""
        both = _overlap(self.to, to)
        if both is None or both == self.to:
            return both and self
        bits = self.bits
        if self.exact:
            low = bits[0] + both[0] - self.to[0]
            bits = low, low + both[1] - both[0]
        return _Dep(self.key, self.symbol, bits, both, self.exact, self.plain, self.control, self.gate)


@dataclass(eq=False)
class _Block:
    """Where writes come from."""
    kind: str                # "clocked", "logic" or "simulation"
    module: Module
    word: str                # "always_ff", "assign", ...
    clock: list = ()         # _Deps
    edge: str = ""
    resets: list = ()        # _Deps, of the asynchronous ones
    domain: Domain = None
    body: object = None      # the statement, if it is clocked


@dataclass(eq=False, slots=True)
class _Write:
    key: tuple
    symbol: object
    bits: tuple
    deps: list
    block: _Block
    loc: object
    value: object = None     # the expression
    blocking: bool = False


def _visit(node, found):
    """Call `found(e)` for the expressions in a piece of code; it returns whether to look inside."""
    def visit(n):
        if isinstance(n, ast.Expression) and not found(n):
            return ast.VisitAction.Skip
        return ast.VisitAction.Advance
    node.visit(visit)


class _Reader(_Body):
    """Reads one module body into the graph."""

    def __init__(self, module, graph):
        self.module, self.graph = module, graph
        self._fresh()
        self.children = []
        for s in _members(module.symbol.body):
            self._member(s)

    def _fresh(self):
        self.context = ast.EvalContext(self.module.symbol, ast.EvalFlags.IsScript)
        self.context.pushEmptyFrame()
        self.block, self.path, self.rounds = None, [], 0
        self.temporary = {}                      # key -> key of what was written before in this run
        self.calls = []                          # of tasks and functions, to notice recursion

    def _member(self, s):
        if s.kind == K.ContinuousAssign:
            self._start("logic", "assign")
            self._assign(s.assignment)
        elif s.kind == K.ProceduralBlock:
            self._procedure(s)
        elif s.kind == K.PrimitiveInstance:
            self._gate(s)
        elif s.kind == K.Net and s.initializer is not None:
            self._start("logic", "assign")
            to = 0, _size(s.type) - 1
            self._write(s, to, self._deps(s.initializer, to), s.location, s.initializer)
        elif s.kind == K.Instance:
            self._instance(s)
        elif s.kind == K.InstanceArray:
            for i in _flatten(s):
                if i.kind == K.Instance:
                    self._instance(i)
        elif s.kind == K.UninstantiatedDef and not s.isChecker:
            for c in s.portConnections:
                e = getattr(c, "expr", None)
                if e is not None:
                    self._unknown(e, s)

    def _start(self, kind, word, **more):
        self._fresh()
        self.block = _Block(kind, self.module, word, **more)

    # ---- expressions
    def _deps(self, e, to, exact=True):
        found = []
        self._collect(e, to, exact, True, False, False, found)
        return found

    def _collect(self, e, to, exact, plain, control, gate, found):
        """Add what bits `to` are computed from, if e is assigned to them."""
        k = e.kind
        if k in _SELECTS and (part := self._select(e)):
            symbol, bits, same = part
            if symbol.kind in _SIGNALS:
                same = exact and same and bits[1] - bits[0] == to[1] - to[0]
                key = _key(symbol)
                found.append(_Dep(self.temporary.get(key, key), symbol, bits, to, same,
                                  plain and same, control, gate))
            while e.kind not in (X.NamedValue, X.HierarchicalValue):
                for i in ([e.selector] if e.kind == X.ElementSelect else
                          [e.left, e.right] if e.kind == X.RangeSelect else []):
                    if self._constant(i) is None:        # not the index of a loop
                        self._collect(i, to, False, False, True, gate, found)
                e = e.value
        elif k == X.Concatenation and exact and e.type.isIntegral:
            at = to[0]
            for o in reversed(e.operands):
                size = _size(o.type)
                self._collect(o, (at, at + size - 1), True, plain, control, gate, found)
                at += size
        elif k == X.Conversion and exact and e.type.isIntegral and e.operand.type.isIntegral:
            size, width, inner = _size(e.operand.type), to[1] - to[0] + 1, []
            self._collect(e.operand, (to[0], to[0] + size - 1), True, plain, control, gate, inner)
            found += [d for d in (d.only(to) for d in inner) if d]
            if size < width and e.operand.type.isSigned:         # copies of the sign
                sign = to[0] + size - 1
                found += [_Dep(d.key, d.symbol, d.bits, (sign + 1, to[1]), False, False, d.control, d.gate)
                          for d in (d.only((sign, sign)) for d in inner) if d]
        elif k == X.Conversion:
            self._collect(e.operand, to, exact and _size(e.operand.type) == to[1] - to[0] + 1, plain,
                          control, gate, found)
        elif k == X.ConditionalOp:
            for c in e.conditions:
                self._collect(c.expr, to, False, False, True, gate, found)
            for o in (e.left, e.right):
                self._collect(o, to, exact, False, control, gate, found)
        elif k == X.UnaryOp and (e.op == U.BitwiseNot or e.op == U.LogicalNot
                                 and _size(e.operand.type) == 1):
            self._collect(e.operand, to, exact and to[1] == to[0] or exact and e.op == U.BitwiseNot,
                          plain, control, gate, found)
        elif k == X.BinaryOp and e.op in (B.BinaryAnd, B.BinaryOr, B.BinaryXor, B.BinaryXnor,
                                          B.LogicalAnd, B.LogicalOr):
            both = e.op in (B.BinaryAnd, B.LogicalAnd)
            bitwise = exact and e.op not in (B.LogicalAnd, B.LogicalOr)
            for o in (e.left, e.right):
                self._collect(o, to, bitwise, False, control, gate or both, found)
        elif k == X.Call and not e.isSystemCall:
            for a in e.arguments:
                self._collect(a, to, False, False, control, gate, found)
            self._function(e.subroutine, to, control, gate, found)
        else:
            top = [e]

            def inside(n):
                if top:
                    top.clear()
                    return True
                self._collect(n, to, False, False, control, gate, found)
                return False
            _visit(e, inside)

    def _function(self, f, to, control, gate, found):
        """Signals of the module that a function reads by itself."""
        if f in self.calls:
            return
        self.calls.append(f)

        def inside(n):
            if n.kind in (X.NamedValue, X.HierarchicalValue):
                symbol = _real(n.symbol)
                if symbol.kind in _SIGNALS and not symbol.parentScope.isProceduralContext:
                    key = _key(symbol)
                    found.append(_Dep(self.temporary.get(key, key), symbol, (0, _size(symbol.type) - 1),
                                      to, False, False, control, gate))
            elif n.kind == X.Call and not n.isSystemCall:
                self._function(n.subroutine, to, control, gate, found)
            return True
        _visit(f.body, inside)
        self.calls.pop()

    # ---- assignments
    def _write(self, symbol, bits, deps, loc, value=None, temporary=False):
        if symbol.kind not in _SIGNALS:
            return
        key, block = _key(symbol), self.block
        deps = deps + [_Dep(d.key, d.symbol, d.bits, bits, False, False, True, d.gate)
                       for level in self.path for d in level]
        local = symbol.parentScope.isProceduralContext
        if temporary and block.kind == "clocked":
            # Read later in this run, it is not a register but what is being computed.
            new = key[0], key[1], id(block)
            logic = _Block("logic", block.module, block.word)
            self.graph.keep.append(block)        # its id must stay taken
            self.graph.add(_Write(new, symbol, bits, deps, logic, loc, value))
            self.temporary[key] = new
        if not (local and block.kind == "clocked"):
            self.graph.add(_Write(key, symbol, bits, deps, block, loc, value, temporary))

    def _target(self, e, deps, to, value, temporary, loc):
        """Write bits `to` of a right side to e."""
        if e.kind == X.Concatenation:
            at = to[0]
            for o in reversed(e.operands):
                part = at, at + _size(o.type) - 1
                self._target(o, [d for d in (d.only(part) for d in deps) if d], part, value, temporary,
                             loc)
                at = part[1] + 1
        elif e.kind == X.Conversion:
            self._target(e.operand, deps, to, value, temporary, loc)
        elif e.kind in _SELECTS and (part := self._select(e)):
            symbol, bits, exact = part
            index, inner = [], e
            while inner.kind not in (X.NamedValue, X.HierarchicalValue):
                for i in ([inner.selector] if inner.kind == X.ElementSelect else
                          [inner.left, inner.right] if inner.kind == X.RangeSelect else []):
                    if self._constant(i) is None:
                        self._collect(i, bits, False, False, True, False, index)
                inner = inner.value
            exact = exact and bits[1] - bits[0] == to[1] - to[0]
            shift = bits[0] - to[0]
            moved = [_Dep(d.key, d.symbol, d.bits,
                          (d.to[0] + shift, d.to[1] + shift) if exact else bits,
                          exact and d.exact, exact and d.plain, d.control, d.gate) for d in deps]
            if not exact:
                self.graph.indexed.add(_key(symbol))
            self._write(symbol, bits, moved + index, loc, value, temporary)

    def _assign(self, e):
        if e.kind not in (X.Assignment, X.UnaryOp):          # the source has an error here
            return
        if e.kind == X.UnaryOp:                  # i++
            to = 0, _size(e.operand.type) - 1
            self._target(e.operand, self._deps(e.operand, to, False), to, e, True, e.sourceRange.start)
            return
        to = 0, _size(e.left.type) - 1
        deps = self._deps(e.right, to)
        if e.isCompound:
            deps += self._deps(e.left, to, False)
        self._target(e.left, deps, to, e.right, not e.isNonBlocking, e.sourceRange.start)

    # ---- procedures
    def _procedure(self, s):
        word = {ast.ProceduralBlockKind.AlwaysFF: "always_ff", ast.ProceduralBlockKind.AlwaysComb:
                "always_comb", ast.ProceduralBlockKind.AlwaysLatch: "always_latch"}.get(
                    s.procedureKind, "always")
        body, kind, events = s.body, "logic", []
        if s.procedureKind in (ast.ProceduralBlockKind.Initial, ast.ProceduralBlockKind.Final):
            kind, word = "simulation", "initial"
        elif body.kind == S.Timed:
            timing, body = body.timing, body.stmt
            if timing.kind in (T.SignalEvent, T.EventList):
                events = [e for e in (timing.events if timing.kind == T.EventList else [timing])
                          if e.kind == T.SignalEvent and e.edge != E.None_]
                if events:
                    kind = "clocked"
            elif timing.kind != T.ImplicitEvent:
                kind = "simulation"
        elif word == "always":                   # always begin … end, with waits inside
            kind = "simulation"
        self._start(kind, word)
        if events:
            self._events(events, body)
        self._run(body)

    def _events(self, events, body):
        """Tell the clock from the asynchronous resets: the code looks at those."""
        block, read = self.block, set()
        block.body = body

        def inside(n):
            if n.kind in (X.NamedValue, X.HierarchicalValue):
                read.add(_key(_real(n.symbol)))
            return True
        if len(events) > 1:
            _visit(body, inside)
        found = [(e, self._deps(e.expr, (0, 0))) for e in events]
        clock = next((f for f in found if f[1] and not any(d.key in read for d in f[1])), found[0])
        block.clock = clock[1]
        block.edge = {E.PosEdge: "rising", E.NegEdge: "falling"}.get(clock[0].edge, "both")
        block.resets = [d for f in found if f is not clock for d in f[1]]
        if clock[0].iffCondition is not None:
            self.path.append(self._reads(clock[0].iffCondition))

    def _reads(self, e):
        resets = {d.key for d in self.block.resets}
        return [d for d in self._deps(e, (0, 0), False) if d.key not in resets]

    def _under(self, reads, *statements):
        self.path.append(reads)
        for s in statements:
            if s is not None:
                self._run(s)
        self.path.pop()

    def _run(self, s):
        k = s.kind
        if k == S.List:
            for x in s.list:
                self._run(x)
        elif k == S.Block:
            self._run(s.body)
        elif k == S.ExpressionStatement:
            self._expression(s.expr)
        elif k == S.Conditional:
            self._under([r for c in s.conditions for r in self._reads(c.expr)], s.ifTrue, s.ifFalse)
        elif k == S.Case:
            reads = self._reads(s.expr)
            for item in s.items:
                for e in item.expressions:
                    reads += self._reads(e)
            self._under(reads, *(i.stmt for i in s.items), s.defaultCase)
        elif k == S.VariableDeclaration:
            v = s.symbol
            if v.initializer is not None:
                self._set(v, v.initializer)
                to = 0, _size(v.type) - 1
                self._write(v, to, self._deps(v.initializer, to), v.location, v.initializer, True)
        elif k in (S.ForLoop, S.WhileLoop, S.DoWhileLoop, S.RepeatLoop, S.ForeachLoop):
            self._loop(s)
        elif k in (S.Timed, S.Wait):
            self._run(s.stmt)
        elif k in (S.ProceduralAssign,):
            self._expression(s.assignment)

    def _expression(self, e):
        if e.kind == X.Assignment or e.kind == X.UnaryOp and e.op in _INCDEC:
            self._assign(e)
        elif e.kind == X.Conversion:             # void'(f(x))
            self._expression(e.operand)
        elif e.kind == X.Call and not e.isSystemCall and e.subroutine not in self.calls:
            outs = [a for a in e.arguments if a.kind == X.Assignment]
            reads = [d for a in e.arguments if a.kind != X.Assignment for d in self._reads(a)]
            for a in outs:
                to = 0, _size(a.left.type) - 1
                deps = [_Dep(d.key, d.symbol, d.bits, to, False, False) for d in reads]
                self._target(a.left, deps, to, None, False, a.left.sourceRange.start)
            self.calls.append(e.subroutine)
            self._under(reads, e.subroutine.body)
            self.calls.pop()

    # ---- loops: with constant bounds, each round is read by itself
    def _set(self, symbol, e):
        value = e.eval(self.context)
        self.context.deleteLocal(symbol)
        if value:
            self.context.createLocal(symbol, value)

    def _loop(self, s):
        if s.kind == S.ForeachLoop:
            self._foreach(s, list(s.loopDims))
            return
        if s.kind != S.ForLoop:
            test = getattr(s, "cond", None)
            self._under(self._reads(test) if test is not None else [], s.body)
            return
        changed = list(s.loopVars)
        for v in s.loopVars:
            if v.initializer is not None:
                self._set(v, v.initializer)
        for e in s.initializers:
            if e.kind == X.Assignment and e.left.kind == X.NamedValue:
                self._set(e.left.symbol, e.right)
                changed.append(e.left.symbol)
        for e in s.steps:
            _visit(e, lambda n: n.kind != X.NamedValue or changed.append(n.symbol) or True)
        known = s.stopExpr is not None
        while known:
            test = self._constant(s.stopExpr)
            if test == 0:
                return
            if test is None or self.rounds >= MAX_ROUNDS:
                break
            self.rounds += 1
            self._run(s.body)
            for e in s.steps:
                e.eval(self.context)
        for v in changed:                        # any index
            self.context.deleteLocal(v)
        self._run(s.body)

    def _foreach(self, s, dims):
        if not dims:
            self.rounds += 1
            self._run(s.body)
            return
        d = dims[0]
        if d.loopVar is None or d.range is None or self.rounds >= MAX_ROUNDS:
            if d.loopVar is not None:
                self.context.deleteLocal(d.loopVar)
            self._foreach(s, dims[1:])
            return
        low, high = sorted((d.range.left, d.range.right))
        for i in range(low, high + 1):
            self.context.createLocal(d.loopVar, _number(i))
            self._foreach(s, dims[1:])
            if self.rounds >= MAX_ROUNDS:
                self.context.deleteLocal(d.loopVar)
                self._foreach(s, dims[1:])
                return

    # ---- instances
    def _gate(self, s):
        self._start("logic", "gate")
        outs = [c for c in s.portConnections if c is not None and c.kind == X.Assignment]
        ins = [c for c in s.portConnections if c is not None and c.kind != X.Assignment]
        for o in outs:
            to = 0, _size(o.left.type) - 1
            deps = [d for i in ins for d in self._deps(i, to, len(ins) == 1)]
            if s.primitiveType.name in ("and", "nand"):
                for d in deps:
                    d.gate = True
            if len(ins) > 1:
                for d in deps:
                    d.plain = False
            self._target(o.left, deps, to, None, False, o.left.sourceRange.start)

    def _instance(self, s):
        self.children.append(s)
        for c in s.portConnections:
            port, e = c.port, c.expression if c.port.kind == K.Port else None
            if e is None or port.internalSymbol is None:
                continue
            inner = port.internalSymbol
            to = 0, _size(inner.type) - 1
            self._start("logic", "port")
            loc = e.sourceRange.start
            if port.direction == _IN:
                self._write(inner, to, self._deps(e, to), loc, e)
                continue
            if e.kind == X.Assignment:
                e = e.left                       # how slang represents an output connection
            self._target(e, [_Dep(_key(inner), inner, to, to, True)], to, None, False, loc)
            if port.direction != _OUT and self._select(e):       # inout: the other way too
                self._write(inner, to, self._deps(e, to), loc, e)

    def _unknown(self, e, s):
        """A connection to an instance without source: it may drive the signal."""
        for d in self._deps(e, (0, _size(e.type) - 1), False):
            if not d.control:
                self.graph.boxes.setdefault(d.key, []).append(s)


def _number(i):
    import pyslang
    return pyslang.ConstantValue(pyslang.SVInt(32, i & 0xffffffff, True))


# ------------------------------------------------------------------ the whole design

class Clocks:
    def __init__(self, design, progress=None):
        """`progress(done, of)` is called now and then."""
        self.design = design
        self.writes, self.indexed = {}, set()    # key -> [_Write]; keys with an index that varies
        self.boxes = {}                          # key -> [instance without source at the signal]
        self.keep = []
        self.inputs, self.outputs = set(), set()     # keys of the ports of the design
        self.modules, self.own = {}, {}          # path of an instance -> {Domain: register bits}, of all
        #                                          below it and of its own code
        self.skipped = 0                         # crossings to or from the code of a testbench
        self.wires = {}                          # path of a signal that carries a clock -> Domain
        self.registers = {}                      # path -> {Domain: bits}, for memories too
        self.domains, self.crossings = [], []
        self._roots, self._lines = {}, {}
        self._read(progress)
        self._find_domains()
        self._readers()
        self._find_crossings()

    def add(self, write):
        self.writes.setdefault(write.key, []).append(write)

    def _read(self, progress):
        waiting, done = deque(t.symbol for t in self.design.tops), 0
        for t in self.design.tops:
            for p in t.symbol.body.portList:
                if p.kind == K.Port and p.internalSymbol is not None:
                    (self.outputs if p.direction == _OUT else self.inputs).add(_key(p.internalSymbol))
        while waiting:
            body = _Reader(Module(self.design, waiting.popleft()), self)
            waiting.extend(body.children)
            done += 1
            if progress and done % 20 == 0:
                progress(done, done + len(waiting))

    # ---- clocks
    def _find_domains(self):
        self.blocks = {}                         # _Block -> its _Writes
        used = {d.key for writes in self.writes.values() for w in writes for d in w.deps}
        used |= self.boxes.keys() | self.outputs
        for key, writes in list(self.writes.items()):
            # Only written and read again in the same run of a procedure: not a register.
            if key not in used and all(w.blocking and w.block.kind == "clocked" for w in writes):
                del self.writes[key]
                continue
            for w in writes:
                if w.block.kind == "clocked":
                    self.blocks.setdefault(w.block, []).append(w)
        # First the clocks that come straight from somewhere: these decide which input of a
        # clock gate is the clock.
        self._sure = set()
        for block in self.blocks:
            end = self._straight(block.clock)
            if end:
                self._sure.add(end)
        self._making = {}                        # end of a clock -> Domain
        used = {}
        for block, writes in self.blocks.items():
            block.domain = d = self._clock(block.clock)
            if d is None:
                continue
            d.edges |= {"rising", "falling"} if block.edge == "both" else {block.edge}
            for w in writes:
                used.setdefault((w.key, d), []).append(w)
        for (key, d), writes in used.items():
            bits = _count([w.bits for w in writes])
            if key in self.indexed and writes[0].symbol.type.canonicalType.isUnpackedArray:
                d.memory += bits
            else:
                d.bits += bits
            path = key[0]
            own = self.registers.setdefault(path, {})
            own[d] = own.get(d, 0) + bits
            path = writes[0].block.module.path
            own = self.own.setdefault(path, {})
            own[d] = own.get(d, 0) + bits
            while path:                          # the module, and all that hold it
                own = self.modules.setdefault(path, {})
                own[d] = own.get(d, 0) + bits
                path = path.rpartition(".")[0]
        self.domains = sorted({d for own in self.registers.values() for d in own},
                              key=lambda d: (-d.bits - d.memory, d.name))
        for i, d in enumerate(self.domains):
            d.number = i

    def _covering(self, key, bits):
        """The writes that make some bits, without what only a simulation does."""
        return [w for w in self.writes.get(key, ()) if _overlap(w.bits, bits)
                and w.block.kind != "simulation"]

    def _before(self, writes, bits):
        found = {}
        for w in writes:
            for d in w.deps:
                if d := d.only(bits):
                    found.setdefault((d.key, d.bits), d)
        return list(found.values())

    def _straight(self, deps):
        """(key, bits) where a clock starts, if nothing is combined with it on the way."""
        seen = set()
        while len(deps) == 1 and (deps[0].key, deps[0].bits) not in seen:
            at = deps[0].key, deps[0].bits
            seen.add(at)
            writes = self._covering(*at)
            if not writes or any(w.block.kind == "clocked" for w in writes):
                return at
            deps = self._before(writes, at[1])
        return None

    def _clock(self, deps):
        """The Domain of a clock that is computed from these."""
        found = {self._root(d.key, d.symbol, d.bits) for d in deps} - {None}
        return found.pop() if len(found) == 1 else self._choose(deps, None)

    def _choose(self, deps, own):
        """The only clock among some signals, or `own()` if there is none or several."""
        found = {}
        for d in deps:
            root = self._root(d.key, d.symbol, d.bits)
            if root is not None and (root.place in self._sure or _CLOCK.search(
                    root.name.rpartition(".")[2])):
                found[root] = True
        if len(found) == 1:
            root = next(iter(found))
            root.gated = True
            return root
        if own is None:
            return next(iter(found), None)
        made = own("logic")
        made.parents = list(found)
        return made

    def _root(self, key, symbol, bits):
        at = key, bits
        if at in self._roots:
            return self._roots[at]
        self._roots[at] = None                   # for a loop

        def own(how):
            if at not in self._making:
                self._making[at] = Domain(_select_name(symbol, bits if bits[1] != float("inf") else None),
                                          symbol, how)
                self._making[at].place = at
            return self._making[at]

        writes = self._covering(key, bits)
        clocked = [w for w in writes if w.block.kind == "clocked"]
        if clocked:
            root = own("register")
            self._roots[at] = root
            root.parents = [p for p in {self._clock(w.block.clock) for w in clocked} if p and p is not root]
        elif writes:
            deps = self._before(writes, bits)
            if len(deps) == 1:
                root = self._root(deps[0].key, deps[0].symbol, deps[0].bits)
            else:
                root = self._choose(deps, own)
        elif key in self.inputs:
            root = own("input")
        elif key in self.boxes:
            root = own("no source")
            self._roots[at] = root
            root.parents = self._clocks_at(self.boxes[key], key)
        else:
            root = own("simulation" if key in self.writes else "undriven")
        self._roots[at] = root
        if root is not None:
            self.wires[key[0]] = root
        return root

    def _clocks_at(self, boxes, key):
        """Clocks connected to the same instances without source, such as the input of a PLL."""
        found = {}
        for other, there in self.boxes.items():
            if other != key and any(b is c for b in boxes for c in there):
                end = next((s for s in self._sure if s[0] == other), None)
                for w in self.writes.get(other, ()) if end is None else ():
                    end = self._straight([_Dep(other, w.symbol, w.bits, w.bits, True)]) \
                        if w.block.kind == "logic" else None
                if end in self._sure and end in self._making:
                    found[self._making[end]] = True
        return list(found)

    # ---- from register to register
    def _readers(self):
        self.readers = {}                        # key -> [(_Dep, _Write)]
        for writes in self.writes.values():
            for w in writes:
                if w.block.kind != "simulation":
                    for d in w.deps:
                        self.readers.setdefault(d.key, []).append((d, w))

    def _expand(self, node):
        """[(_Dep, (key, bits))] of the logic that makes some bits; [] for a register."""
        found = []
        for w in self._covering(*node):
            if w.block.kind == "logic":
                for d in w.deps:
                    if d := d.only(node[1]):
                        found.append((d, (d.key, d.bits)))
        return found

    def _origins(self, node):
        """Domains of the registers that are these bits, as a bit mask."""
        mask = 0
        for w in self._covering(*node):
            if w.block.kind == "clocked" and w.block.domain is not None:
                mask |= 1 << w.block.domain.number
        return mask

    def _find_crossings(self):
        # Which clocks reach each group of bits, through logic.
        inner, outer, masks, waiting = {}, {}, {}, []
        for block, writes in self.blocks.items():
            waiting += [(d.key, d.bits) for w in writes for d in w.deps]
            waiting += [(d.key, d.bits) for d in block.resets]
        while waiting:
            node = waiting.pop()
            if node in inner:
                continue
            inner[node] = self._expand(node)
            masks[node] = self._origins(node)
            for _, before in inner[node]:
                outer.setdefault(before, []).append(node)
                waiting.append(before)
        waiting = [n for n, m in masks.items() if m]
        while waiting:
            node = waiting.pop()
            for after in outer.get(node, ()):
                if masks[after] | masks[node] != masks[after]:
                    masks[after] |= masks[node]
                    waiting.append(after)
        self._inner, self._masks = inner, masks

        # A testbench looks at everything whenever it likes.
        benches = {t.path for t in self.design.tops if not list(t.symbol.body.portList)}
        found, resets, skipped = {}, {}, set()
        for block, writes in self.blocks.items():
            if block.domain is None:
                continue
            other = ~(1 << block.domain.number)
            for w in writes:
                for d in w.deps:
                    if masks[d.key, d.bits] & other:
                        self._sources(w, d, other, found)
            for d in block.resets:
                if masks[d.key, d.bits] & other:
                    for source, _ in self._leaves([(d, False)], other):
                        resets.setdefault((source.key, source.block.domain, block.domain), {})[block] = \
                            source
        for k, paths in list(found.items()):
            if any(p[0].block.module.path in benches or p[2].block.module.path in benches for p in paths):
                skipped.add(k)
                del found[k]
        for k, there in list(resets.items()):
            if any(b.module.path in benches or s.block.module.path in benches for b, s in there.items()):
                skipped.add(k)
                del resets[k]
        self.skipped = len(skipped)
        self._synchronized = {}                  # Domain -> {(key, bit): Domain it came from}
        crossings = [_Cross(self, *k, v) for k, v in found.items()]
        for c in crossings:
            c.synchronizer()
        copies = {}
        for c in crossings:
            if c.stages:
                for bit in c.pairs.values():
                    copies.setdefault((bit, c.end), set()).add(c.key)
        for c in crossings:
            again = [k for bit in c.pairs.values() for k in copies.get((bit, c.end), ()) if k != c.key]
            self.crossings.append(c.judge(sorted({k[0] for k in again})))
        for (key, start, end), blocks in resets.items():
            good = {b: s for b, s in blocks.items() if self._releases(b)}
            for part, safe in ((good, True), ({b: s for b, s in blocks.items() if b not in good}, False)):
                if part:
                    self.crossings.append(self._reset(start, end, part, safe))
        self._find_inputs()
        self.crossings.sort(key=lambda c: (_ORDER.index(c.status), c.start is None,
                                           c.start.number if c.start else 0, c.end.number, c.target))

    def _leaves(self, deps, other):
        """(_Write of a register with another clock, whether as a condition) that logic leads to."""
        waiting, seen, found = [((d.key, d.bits), d.control or c) for d, c in deps], set(), {}
        while waiting:
            node, control = waiting.pop()
            if (node, control) in seen or not self._masks.get(node, 0) & other:
                continue
            seen.add((node, control))
            for w in self._covering(*node):
                if w.block.kind == "clocked" and w.block.domain and 1 << w.block.domain.number & other:
                    found.setdefault((id(w), control), (w, control, _overlap(w.bits, node[1])))
            waiting += [(before, control or d.control) for d, before in self._inner[node]]
        for w, control, bits in found.values():
            yield _Source(w.key, w.symbol, w.block, bits, w), control

    def _sources(self, w, d, other, found):
        for source, control in self._leaves([(d, False)], other):
            k = w.key, w.block.domain, source.key, source.block.domain
            found.setdefault(k, []).append((w, d, source, control))

    # ---- single bits
    def _origin(self, key, bit):
        """The register or input bit that a bit is a plain copy of, through logic; else None."""
        seen = set()
        while (key, bit) not in seen:
            seen.add((key, bit))
            writes = self._covering(key, (bit, bit))
            if not writes or any(w.block.kind == "clocked" for w in writes):
                return key, bit
            step = self._copied(writes, bit)
            if step is None:
                return None
            key, bit = step
        return None

    @staticmethod
    def _copied(writes, bit, controls=False):
        """What the only data for a bit is, if that is a plain copy. `controls`: allow conditions."""
        found = set()
        for w in writes:
            for d in w.deps:
                if d := d.only((bit, bit)):
                    if d.control and controls:
                        continue
                    if not d.plain or d.control:
                        return None
                    found.add((d.key, d.bits[0]))
        return found.pop() if len(found) == 1 else None

    def _data(self, key, bit):
        """The register or input bit that a register bit takes unchanged, or None."""
        step = self._copied([w for w in self._covering(key, (bit, bit)) if w.block.kind == "clocked"],
                            bit, controls=True)
        return step and self._origin(*step)

    def _loads(self, key, bit):
        """[(_Write, bit or None)] of the registers that use a register bit."""
        waiting, seen, found = [(key, bit, True)], set(), {}
        while waiting:
            at = waiting.pop()
            if at in seen:
                continue
            seen.add(at)
            key, bit, plain = at
            for d, w in self.readers.get(key, ()):
                if not _overlap(d.bits, (bit, bit)):
                    continue
                same = plain and d.plain and not d.control
                if d.exact:
                    ends = [d.to[0] + bit - d.bits[0]]
                else:
                    ends = [w.bits[0]]           # where it goes from here does not matter
                for b in ends:
                    if w.block.kind == "clocked":
                        found[w.key, b if same else None] = w
                    else:
                        waiting.append((w.key, b, same))
                if not d.exact and w.block.kind == "logic":
                    for more in self._ranges(w.key, w.bits):
                        waiting.append((w.key, more, False))
        return [(w, b) for (_, b), w in found.items()]

    def _ranges(self, key, bits):
        """One bit of each part of a signal that is read separately."""
        return {max(d.bits[0], bits[0]) for d, _ in self.readers.get(key, ()) if _overlap(d.bits, bits)}

    def _chain(self, key, bit, domain):
        """Bits of the registers that follow each other, each used by the next alone."""
        chain = [(key, bit)]
        while len(chain) < 8:
            loads = self._loads(*chain[-1])
            ends = {(w.key, b) for w, b in loads}
            if len(ends) != 1 or loads[0][1] is None or loads[0][0].block.domain is not domain:
                break
            end = ends.pop()
            if end in chain or self._data(*end) != chain[-1]:
                break
            if self._conditions(*end) != self._conditions(*chain[0]):
                break                            # not a stage: it takes the value at certain times
            chain.append(end)
        return chain

    def _conditions(self, key, bit):
        return {(d.key, d.bits) for w in self._covering(key, (bit, bit)) if w.block.kind == "clocked"
                for d in w.deps if d.control and _overlap(d.to, (bit, bit))}

    def _gray(self, key, depth=4):
        """Whether a signal is x ^ (x >> 1), so that only one bit changes when x counts."""
        for w in self.writes.get(key, ()):
            if not any(not d.control for d in w.deps):
                continue                         # a reset value
            if w.value is not None and _is_gray(w.value, w.block.module):
                return True
            data = {d.key for d in w.deps if not d.control}
            if depth and len(data) == 1 and all(d.plain for d in w.deps if not d.control) \
                    and self._gray(data.pop(), depth - 1):
                return True
        return False

    # ---- resets and inputs
    def _releases(self, block):
        """Whether a constant is shifted through the registers of a block, as in a reset synchronizer."""
        own = {w.key for w in self.blocks[block]}
        deps = [d for w in self.blocks[block] for d in w.deps]
        return bool(deps) and all(d.plain and not d.control and d.key in own for d in deps)

    def _reset(self, start, end, blocks, safe):
        block, source = next(iter(blocks.items()))
        write = self.blocks[block][0]
        count = sum(_count([w.bits for w in self.blocks[b]]) for b in blocks)
        related = start.related(end)
        return Crossing(
            OK if safe else RELATED if related else CHECK,
            "reset synchronizer" if safe else "asynchronous reset",
            _select_name(source.symbol, source.bits), _select_name(write.symbol, write.bits), start, end,
            self._hit(write), self._hit(source.write),
            "" if safe else "The reset can end close to an edge of the other clock. Release it through "
                            "two registers on that clock.", count)

    def _find_inputs(self):
        """Inputs of the design that go through a synchronizer; their clock is not known."""
        for key in self.inputs:
            found = {}                           # key of the first register -> [(bit, its bit, stages, _Write)]
            for bit in sorted(self._ranges(key, WHOLE))[:MAX_BITS]:
                for w, b in self._loads(key, bit):
                    if b is None or w.block.domain is None or self._data(w.key, b) != (key, bit):
                        continue
                    stages = len(self._chain(w.key, b, w.block.domain))
                    if stages > 1:
                        found.setdefault(w.key, []).append((bit, b, stages, w))
            for steps in found.values():
                bits, ends, stages, writes = zip(*steps)
                symbol, w = next(d.symbol for d, _ in self.readers[key]), writes[0]
                self.crossings.append(Crossing(
                    OK, f"{min(stages)}-stage synchronizer", _select_name(symbol, (min(bits), max(bits))),
                    _select_name(w.symbol, (min(ends), max(ends))), None, w.block.domain, self._hit(w), None,
                    symbol=symbol))

    def _hit(self, write):
        where = self.design.locate(write.loc)
        file = where[0]
        if file not in self._lines:
            try:
                with open(file, encoding="utf-8", errors="replace") as f:
                    self._lines[file] = f.read().splitlines()
            except OSError:
                self._lines[file] = []
        lines = self._lines[file]
        text = lines[where[1] - 1].strip() if 0 < where[1] <= len(lines) else ""
        return Hit(write.block.module, write.block.word, write.symbol.hierarchicalPath, where, text,
                   code=True)

    # ---- for the diagram
    def of_module(self, path):
        """{Domain: register bits} of an instance and all below it."""
        return self.modules.get(path, {})

    def of_signals(self, paths):
        """{Domain: bits} of the registers among some signals."""
        found = {}
        for p in paths:
            for d, n in self.registers.get(p, {}).items():
                found[d] = found.get(d, 0) + n
        return found


@dataclass
class _Source:
    key: tuple
    symbol: object
    block: _Block
    bits: tuple
    write: _Write


class _Cross:
    """One register that samples another with a different clock."""

    def __init__(self, clocks, key, end, source_key, start, paths):
        self.clocks, self.key, self.end, self.source_key, self.start = clocks, key, end, source_key, start
        self.paths = paths                       # [(_Write, _Dep, _Source, whether as a condition)]
        self.write = next((p[0] for p in paths if not p[3]), paths[0][0])
        self.source = paths[0][2]
        self.pairs = {}                          # bit -> (key, bit) of the source
        self.stages = 0
        self.shared = self.logic = False         # why it is not a good synchronizer

    @staticmethod
    def _range(all_bits):
        return min(b[0] for b in all_bits), max(b[1] for b in all_bits)

    def synchronizer(self):
        c = self.clocks
        if any(p[3] for p in self.paths) or self.key in c.indexed:
            return
        bits = {b for w, d, *_ in self.paths for b in
                range(int(d.to[0]), int(min(d.to[1], d.to[0] + MAX_BITS)) + 1)}
        pairs, stages, chains = {}, [], []
        for bit in sorted(bits)[:MAX_BITS]:
            origin = c._data(self.key, bit)
            chain = c._chain(self.key, bit, self.end)
            if origin is None or origin[0] != self.source_key:
                if len(bits) > 1 or len(chain) < 2:
                    return
                self.logic = True
            else:
                pairs[bit] = origin
            if len(chain) < 2:
                self.shared = self.shared or any(
                    b is not None and w.block.domain is self.end and c._data(w.key, b) == (self.key, bit)
                    for w, b in c._loads(self.key, bit))
            stages.append(len(chain))
            chains.append(chain)
        self.pairs = pairs
        if min(stages) > 1:
            self.stages = min(stages)
            known = c._synchronized.setdefault(self.end, {})
            for chain in chains:
                for step in chain[1:]:
                    known[step] = self.start

    def judge(self, again):
        """The Crossing. `again`: other registers that synchronize the same bits for this clock."""
        c = self.clocks
        target = _select_name(self.write.symbol, self._range([d.to for _, d, *_ in self.paths]))
        source = _select_name(self.source.symbol, self._range([p[2].bits for p in self.paths]))
        status, why = OK, ""
        if self.stages:
            what = f"{self.stages}-stage synchronizer"
            if self.logic:
                status, what = CHECK, "logic before a " + what
                why = "The logic can glitch, and the first register can catch that. Put a register before it."
            elif len(set(self.pairs.values())) > 1:
                if c._gray(self.source_key):
                    what += ", Gray code"
                else:
                    status, why = CHECK, (f"{len(self.pairs)} bits are synchronized one by one and can arrive "
                                          "in different cycles. Fine if only one changes at a time, or if "
                                          "they are independent.")
            if again:
                status = CHECK
                why = " ".join(filter(None, [why, f"Also synchronized by {', '.join(again)}; the copies can "
                                             "differ for a cycle."]))
        elif self._held():
            memory = self.source_key in c.indexed
            what = "memory, read with synchronized pointers" if memory else \
                "held data, taken with a synchronized signal"
        else:
            status, what, why = BAD, *self._missing()
        if status in (BAD, CHECK) and self.start.related(self.end):
            status = RELATED
            why = ("Both clocks come from the same one, so the timing tools can check this path if they "
                   "know both. ") + why
        return Crossing(status, what, source, target, self.start, self.end, c._hit(self.write),
                        c._hit(self.source.write), why)

    def _missing(self):
        if any(p[3] for p in self.paths):
            return "no synchronizer", "It is used in a condition or as an index on the other clock."
        if len(self.pairs) == 1:
            if self.shared:
                return "first stage used early", ("The first register of a synchronizer can be undecided for a "
                                                  "while, so only the second one should use it.")
            return "one register only", "A second register on this clock should follow before it is used."
        if self.source_key in self.clocks.indexed:
            return "no synchronizer", ("The memory is read while the other clock can write it, and nothing "
                                       "synchronized decides when.")
        if self.pairs:
            return "no synchronizer", (f"{len(self.pairs)} bits are taken together, and nothing synchronized "
                                       "decides when.")
        return "no synchronizer", ("It goes through logic into the register, and nothing synchronized decides "
                                   "when it is taken.")

    def _held(self):
        """Whether something synchronized from the other clock decides when the data is taken."""
        c = self.clocks
        if any(p[3] for p in self.paths):
            return False
        known = c._synchronized.get(self.end, {})
        good = {at for at, start in known.items() if start is self.start}
        if not good:
            return False
        good_keys = {}
        for key, bit in good:
            good_keys.setdefault(key, set()).add(bit)
        # Conditions of the register, and of the logic in front of it.
        waiting, seen = [], set()
        for w, d, *_ in self.paths:
            for x in w.deps:
                if (x.control or x.gate) and _overlap(x.to, d.to):
                    waiting.append(((x.key, x.bits), 0))
            path = [(d.key, d.bits)]
            passed = set()
            while path:
                node = path.pop()
                if node in passed:
                    continue
                passed.add(node)
                for x, before in c._inner.get(node, ()):
                    if x.control or x.gate:
                        waiting.append((before, 0))
                    path.append(before)
        waiting = deque(waiting)
        while waiting:
            (key, bits), depth = waiting.popleft()
            if (key, bits) in seen:
                continue
            seen.add((key, bits))
            if any(bits[0] <= b <= bits[1] for b in good_keys.get(key, ())):
                return True
            for w in c._covering(key, bits):
                deeper = depth + (w.block.kind == "clocked")
                if deeper > GUARD or w.block.kind == "clocked" and w.block.domain is not self.end:
                    continue
                for d in w.deps:
                    if d := d.only(bits):
                        waiting.append(((d.key, d.bits), deeper))
        return False


def _count(ranges):
    """How many bits some ranges cover together."""
    total, at = 0, -1
    for lo, hi in sorted(ranges):
        if hi > at and hi != float("inf"):
            total += int(hi - max(lo, at + 1) + 1)
            at = hi
    return total


def _is_gray(e, module):
    """Whether x ^ (x >> 1) is in an expression, or b[N:1] ^ b[N-1:0]."""
    found, context = [], ast.EvalContext(module.symbol)

    def number(e):
        value = e.eval(context)
        try:
            return int(value.value) if value else None
        except (TypeError, ValueError):
            return None

    def next_to(a, b):
        ends = [number(x) for x in (a.left, a.right, b.left, b.right)]
        return None not in ends and ends[0] - ends[2] == ends[1] - ends[3] and abs(ends[0] - ends[2]) == 1

    def inside(n):
        if n.kind == X.Call and not n.isSystemCall:
            _visit(n.subroutine.body, inside)
        if n.kind == X.BinaryOp and n.op == B.BinaryXor:
            sides = [_bare(n.left), _bare(n.right)]
            for a, b in (sides, sides[::-1]):
                if b.kind == X.BinaryOp and b.op in (B.LogicalShiftRight, B.ArithmeticShiftRight) \
                        and number(b.right) == 1 and str(_bare(b.left).syntax).strip(" ()") == str(a.syntax).strip(" ()"):
                    found.append(n)
                if a.kind == b.kind == X.RangeSelect and str(a.value.syntax).strip() == \
                        str(b.value.syntax).strip() and next_to(a, b):
                    found.append(n)
        return not found
    _visit(e, inside)
    return bool(found)


def _bare(e):
    while e.kind == X.Conversion:
        e = e.operand
    return e

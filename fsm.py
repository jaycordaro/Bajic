"""Finds state machines in a module, and explains what they did in a recording.

    for m in Machines(tracer, module).found:     # Machine, or Problem for one that could not be read
        m.states, m.transitions
        m.watch(link).at(time)                   # Seen: the state, and the transition that led to it

A state machine is a machine which has a limited number of states and is in exactly one state at a time.
A state machine rquires memory; its state is contained in a register whose next value depends on its own value. 
For each state, the clocked code is followed with the register at that value, and the code of the next-state signal
if there is one. What is not decided by the state becomes a condition. 
Later assignments replace earlier ones, as they do in the code.

No Qt in here.
"""
import re
from dataclasses import dataclass, field

from pyslang import ast

from active import _VALUES, B, E, S, T, Finder, _CannotRun, _fits, _int, _Leave, _Run
from model import K, X, _members
from tracing import Code, _key, _real, _size

MAX_STATES = 100
MAX_WAYS = 2000              # through the code, for one state
_LOOPS = (S.ForLoop, S.WhileLoop, S.DoWhileLoop, S.RepeatLoop, S.ForeachLoop, S.ForeverLoop)
MAX_OTHER = 8                # codes without a state that are tried
_NAME = re.compile(r"state|fsm|^(c|p|n|cur|curr|nxt|next|present)_?(s|st)(_?(r|q|reg|ff))?$|^st$", re.I)
_RESET = re.compile(r"rst|reset|(^|_)por(_|$)", re.I)
_ONCE = {"initial value", "initial", "final"}
OTHER = "other"              # source of a transition: any code that is not a state


class _No(Exception):
    """Why a machine cannot be read, and where."""

    def __init__(self, why, loc):
        self.why, self.loc = why, loc


@dataclass(eq=False)
class Guard:
    """A condition that has to go one way."""
    place: tuple             # of the condition in the source
    want: object             # True or False; for a case a set with the numbers of the items, or "default"; for
    #                          `ways` what identifies them
    text: str
    where: tuple             # (file, line)
    exprs: list = field(repr=False, default_factory=list)
    quiet: bool = False      # only says that there is no reset
    ways: tuple = ()         # lists of Guards: one of them has to hold

    def truth(self, decided):
        """Whether it holds, by {place: how the condition went}; None if not known."""
        if self.ways:
            each = [_all([g.truth(decided) for g in way]) for way in self.ways]
            return True if True in each else None if None in each else False
        got = decided.get(self.place)
        return None if got is None else got <= self.want if isinstance(got, set) else got == self.want

    @property
    def full(self):
        """The text with everything that it stands for."""
        return " or ".join(f"({_joined(way)})" for way in self.ways) if self.ways else self.text


@dataclass(eq=False)
class Transition:
    source: str              # bits of the state; "" for all states, OTHER for codes without a state
    to: str                  # bits; "" if not known
    guards: list
    where: tuple             # (file, line) of the assignment, or None if nothing is assigned
    text: str = ""           # what is assigned, if `to` is not known
    reset: bool = False
    spot: tuple = None       # exact place of the assignment: a line can have several

    @property
    def condition(self):
        guards = [g for g in self.guards if not g.quiet]
        return "otherwise" if self.where is None and len(guards) == 1 and guards[0].ways else _joined(guards)


@dataclass(eq=False)
class Problem:
    """A register that looks like a state machine, but could not be read as one."""
    name: str
    module: object
    why: str
    where: tuple


@dataclass
class _Way:
    """One way through the code, up to some point."""
    guards: tuple = ()
    now: str = None          # what the followed signal reads as, after a blocking assignment
    to: object = None        # what was assigned last: bits, a symbol, or "" for something else
    loc: object = None
    text: str = ""
    left: bool = False       # after a return


def _all(truths):
    return False if False in truths else None if None in truths else True


def _joined(guards):
    texts = [g.text for g in guards]
    return texts[0] if len(texts) == 1 else " and ".join(
        f"({t})" if re.search(r" (\|\|?|&&?|\?) | or ", t) and not _enclosed(t.lstrip("!~")) else t for t in texts)


def _spot(loc):
    return loc and (loc.buffer, loc.offset)


def _place(e):
    r = e.sourceRange
    return r.start.buffer, r.start.offset, r.end.offset


def _text(e):
    """An expression as in the source, on one line and without comments."""
    while e.syntax is None and e.kind == X.Conversion:
        e = e.operand
    if e.syntax is None:
        return str(e.constant) if e.constant else "?"
    return " ".join(re.sub(r"//[^\n]*|/\*.*?\*/", " ", str(e.syntax), flags=re.S).split())


def _enclosed(text):
    """Whether one pair of brackets holds all of a text."""
    depth = [0]
    for c in text:
        depth.append(depth[-1] + (c == "(") - (c == ")"))
    return text.startswith("(") and 0 not in depth[1:-1]


def _not(text):
    if m := re.fullmatch(r"[!~]\s*([\w.$]+(?:\[\w+\])*|\(.*\))", text):
        if m[1][0] != "(":
            return m[1]
        if _enclosed(m[1]):
            return m[1][1:-1].strip()
    return f"!{text}" if re.fullmatch(r"[\w.$]+(\[\w+\])*", text) or _enclosed(text) else f"!({text})"


def _bare(e):
    while e.kind == X.Conversion:
        e = e.operand
    return e


def _names(e):
    """The symbols that an expression reads."""
    found = []

    def visit(n):
        if isinstance(n, ast.Expression) and n.kind in _VALUES:
            found.append(_real(n.symbol))
        return ast.VisitAction.Advance
    e.visit(visit)
    return found


def _procedure(node):
    """(statement, whether it is clocked) of a procedure, or None if it is neither clocked nor combinational."""
    body = node.body
    if body.kind != S.Timed:
        return (body, False) if node.procedureKind == ast.ProceduralBlockKind.AlwaysComb else None
    timing = body.timing
    if timing.kind == T.ImplicitEvent:
        return body.stmt, False
    if timing.kind not in (T.SignalEvent, T.EventList):
        return None
    events = timing.events if timing.kind == T.EventList else [timing]
    if any(e.kind != T.SignalEvent for e in events):
        return None
    edges = [e for e in events if e.edge != E.None_]
    return (body.stmt, bool(edges)) if len(edges) in (0, len(events)) else None



def _item_fits(run, s, value, e):
    """Whether an item of a case is the one for a value; None if not known."""
    if e.kind != X.ValueRange:
        return _fits(value, run._eval(e), s.condition)
    ends = run._constant(e.left), run._constant(e.right)
    if value is None or value.strip("01") or None in ends:
        return None
    return ends[0] <= _int(value, s.expr.type.isSigned) <= ends[1]


class _Unsettled(_Run):
    """Knows nothing of the variables in the code."""

    def _prepare(self, node):
        super()._prepare(node)

        def visit(n):
            if isinstance(n, ast.Expression) and n.kind in _VALUES and n.symbol.kind == K.Variable \
                    and self._local(_real(n.symbol)):
                self.unknown.add(_key(_real(n.symbol)))
            return ast.VisitAction.Advance
        node.visit(visit)


def _choices(run, s):
    """[(number of the item or "default", its statement)] that a case can choose with what is known."""
    value, found = run._eval(s.expr), []
    for n, item in enumerate(s.items):
        fits = [_item_fits(run, s, value, e) for e in item.expressions]
        if any(fits):
            return [*found, (n, item.stmt)]
        if None in fits:
            found.append((n, item.stmt))
    return [*found, ("default", s.defaultCase)]


# ------------------------------------------------------------------ reading the code

class _Reader:
    """Follows the code of one register."""

    def __init__(self, machines, symbol, node):
        self.machines, self.body, self.design = machines, machines.body, machines.tracer.design
        self.symbol, self.key, self.node = symbol, _key(symbol), node
        self.width = _size(symbol.type)
        self.names, self.next = {}, {}           # bits -> name; key -> node, of the next-state signals
        self._values = {}
        self.computed = False                    # whether something else than a constant is assigned

    def locate(self, loc):
        return self.design.locate(loc)

    # ---- what the state alone decides
    def _run(self, state, node, busy=(), type_=_Run):
        """A _Run that knows the state, and the signals that follow from it."""
        def value(symbol):
            key = _key(symbol)
            if key == self.key:
                return state
            driver = self.machines.logic(key)
            if driver is None or driver is node or key in busy or len(busy) > 8 \
                    or self.key not in self.machines.cone(key):
                return None
            place = state, key
            if place not in self._values:
                self._values[place] = self._result(state, driver, key, (*busy, key))
            return self._values[place]
        return type_(self.body, value)

    def _result(self, state, node, key, busy):
        run = self._run(state, node, busy)
        try:
            if node.kind == K.ContinuousAssign:
                run._prepare(node.assignment)
                run.assign(node.assignment)
            elif node.kind == K.ProceduralBlock:
                stmt, _ = _procedure(node)
                run._prepare(stmt)
                run.run(stmt)
            else:
                run._prepare(node.initializer)
                return self._plain(run._eval(node.initializer))
        except (_CannotRun, _Leave):
            return None
        return None if key in run.unknown else self._plain(run.values.get(key))

    @staticmethod
    def _plain(bits):
        return None if bits is None or bits.strip("01") else bits

    # ---- the ways through a procedure
    def ways(self, state, symbol, node):
        """[_Way] through the code that gives a signal its value."""
        self._target, self._over = _key(symbol), {}
        run = self._run(state, node, type_=_Unsettled)
        if node.kind == K.ContinuousAssign:
            run._prepare(node.assignment)
            return self._assign(run, node.assignment, _Way(), state)
        if node.kind != K.ProceduralBlock:
            run._prepare(node.initializer)
            return self._right(run, node.initializer, _Way(loc=node.location), _size(symbol.type))
        stmt, clocked = _procedure(node)
        run._prepare(stmt)
        return self._step(run, stmt, _Way(), state if clocked else None)

    def _matters(self, s):
        """Whether a statement assigns the signal, or can end the procedure."""
        place = s.sourceRange.start.offset, s.sourceRange.end.offset, s.kind
        if place not in self._over:
            found = []

            def visit(n):
                if isinstance(n, ast.Expression) and n.kind == X.Assignment:
                    if any(_key(x) == self._target for x in self._written(n.left)):
                        found.append(n)
                elif isinstance(n, ast.Expression) and n.kind == X.UnaryOp and "crement" in n.op.name:
                    if any(_key(x) == self._target for x in self._written(n.operand)):
                        found.append(n)
                elif isinstance(n, ast.Statement) and n.kind == S.Return:
                    found.append(n)
                return ast.VisitAction.Interrupt if found else ast.VisitAction.Advance
            s.visit(visit)
            self._over[place] = bool(found)
        return self._over[place]

    def _written(self, e):
        if e.kind == X.Concatenation:
            return [x for o in e.operands for x in self._written(o)]
        e = _bare(e)
        while e.kind in (X.ElementSelect, X.RangeSelect, X.MemberAccess):
            e = e.value
        return [_real(e.symbol)] if e.kind in _VALUES else []

    def _step(self, run, s, way, state):
        """The ways on from one, after a statement. `state`: for clocked code, what the register holds."""
        if s is None or way.left or not self._matters(s):
            return [way]
        k = s.kind
        if k == S.List:
            ways = [way]
            for x in s.list:
                ways = [after for w in ways for after in self._step(run, x, w, state)]
                if len(ways) > MAX_WAYS:
                    raise _No("There are too many ways through its code", s.sourceRange.start)
            return ways
        if k == S.Block and s.blockKind == ast.StatementBlockKind.Sequential:
            return self._step(run, s.body, way, state)
        if k == S.Timed and s.timing.kind == T.Delay:
            return self._step(run, s.stmt, way, state)
        if k == S.Return:
            return [self._with(way, left=True)]
        if way.now is not None:                  # what is read from here on
            run._set(self._symbol_of(), way.now or None)
        if k == S.ExpressionStatement and s.expr.kind == X.Assignment:
            return self._assign(run, s.expr, way, state)
        if k == S.Conditional:
            truth = run._conditions(s.conditions)
            if truth is not None:
                return self._step(run, s.ifTrue if truth else s.ifFalse, way, state)
            return self._split(way, [(want, self._step(run, part, way, state))
                                     for want, part in ((True, s.ifTrue), (False, s.ifFalse))],
                               lambda wants: self._if(s.conditions, wants[0]), s)
        if k == S.Case:
            choices = _choices(run, s)
            if len(choices) == 1:
                return self._step(run, choices[0][1], way, state)
            return self._split(way, [(n, self._step(run, part, way, state)) for n, part in choices],
                               lambda wants: self._when(s, wants), s)
        if k in _LOOPS:
            return self._loop(run, s, way, state)
        raise _No("It is assigned in a statement that cannot be followed", s.sourceRange.start)

    def _split(self, way, parts, guard, s=None):
        """The ways of all parts of an if or a case, each with its condition in between.

        Parts that do the same share a condition; there is none if all of them do. `guard`: makes it.
        `s`: the statement, if ways through it that assign nothing are to become one."""
        same = {}
        for want, ways in parts:
            sign = tuple((tuple((g.place, g.want) for g in w.guards), w.now, w.left,
                          w.to if isinstance(w.to, str) or w.to is None else _key(w.to),
                          _spot(w.loc)) for w in ways)
            same.setdefault(sign, ([], ways))[0].append(want)
        if len(same) == 1:
            return parts[0][1]
        n, found = len(way.guards), []
        for wants, ways in same.values():
            g = guard(wants)
            found += [self._with(w, guards=(*w.guards[:n], g, *w.guards[n:])) for w in ways]
        idle = [w for w in found if s is not None and w.loc is way.loc and not w.left]
        if len(idle) < 2:
            return found
        first, last = self.locate(s.sourceRange.start), self.locate(s.sourceRange.end)
        lines = f"line {first[1]}" if first[1] == last[1] else f"lines {first[1]} to {last[1]}"
        text = f"no change in {lines}"
        rest = tuple(w.guards[n:] for w in idle)
        both = Guard(_place(s), frozenset(tuple((g.place, g.want) for g in r) for r in rest), text, first,
                     list({id(e): e for r in rest for g in r for e in g.exprs}.values()), ways=rest)
        return [w for w in found if all(w is not i for i in idle)] + [self._with(way, guards=(*way.guards, both))]

    def _loop(self, run, s, way, state):
        """One turn stands for all: the last one that assigns something counts."""
        n, line = len(way.guards), self.locate(s.sourceRange.start)[1]

        def guard(want, text):
            return Guard(_place(s), want, text, self.locate(s.sourceRange.start))
        found = [self._with(way, guards=(*way.guards, guard("none", f"nothing in the loop at line {line}")))]
        for w in self._step(run, s.body, way, state):
            if w.loc is not way.loc or w.left:
                found.append(self._with(w, guards=(*w.guards[:n], guard("some", f"in the loop at line {line}"), *(
                    Guard((*g.place, "loop"), g.want, g.text, g.where, g.exprs) for g in w.guards[n:]))))
        return found

    def _symbol_of(self):
        return self.machines.symbols[self._target]

    @staticmethod
    def _with(way, **new):
        return _Way(**{**way.__dict__, **new})

    def _if(self, conditions, want):
        exprs = [c.expr for c in conditions]
        text = " && ".join(_text(e) for e in exprs)
        return Guard(_place(exprs[0]), want, text if want else _not(text), self.locate(exprs[0].sourceRange.start), exprs)

    def _when(self, s, wants):
        default = "default" in wants
        subject = _text(s.expr)
        items = [i for n, i in enumerate(s.items) if (n in wants) != default] or list(s.items)
        exprs = [e for i in items for e in i.expressions]
        texts = [_text(e) for e in exprs]
        if _bare(s.expr).kind in (X.IntegerLiteral, X.UnbasedUnsizedIntegerLiteral):       # case (1'b1)
            text = f"none of {', '.join(texts)}" if default else " or ".join(texts)
        else:
            word = "in" if any(e.kind == X.ValueRange for e in exprs) else "=="
            text = f"{subject} is not {' or '.join(texts)}" if default else f"{subject} {word} {' or '.join(texts)}"
        at = (s.expr if default else exprs[0]).sourceRange.start
        return Guard(_place(s.expr), frozenset(wants), text, self.locate(at), [s.expr, *exprs])

    def _assign(self, run, e, way, state):
        loc = e.sourceRange.start
        if e.isCompound:
            raise _No("It is changed with an operator like +=", loc)
        if e.left.kind == X.Concatenation:
            value, at, found = run._eval(e.right), 0, None
            for o in e.left.operands:
                size = _size(o.type)
                if any(_key(x) == self._target for x in self._written(o)):
                    found = o, value and value[at:at + size]
                at += size
            if found is None:
                return [way]
            if found[1] is None:
                raise _No("It is assigned together with other signals", loc)
            target, ways = found[0], [self._with(way, to=found[1], loc=loc, text="")]
        else:
            if all(_key(x) != self._target for x in self._written(e.left)):
                return [way]
            target, ways = e.left, self._right(run, e.right, self._with(way, loc=loc), _size(e.left.type))
        part = run._select(target)
        if part is None or not part[2]:
            raise _No("Bits of it are chosen by a value that is not constant", loc)
        lo, hi = part[1]
        width = _size(part[0].type)
        if (lo, hi) != (0, width - 1):           # some of its bits, as in one-hot code
            old = way.to if isinstance(way.to, str) else state
            if old is None:
                raise _No("Only some of its bits are assigned", loc)
            for w in ways:
                w.to = old and w.to and isinstance(w.to, str) and \
                    old[:width - 1 - hi] + w.to + old[width - lo:] or ""
        if not e.isNonBlocking:
            for w in ways:
                w.now = w.to if isinstance(w.to, str) else ""
        return ways

    def _right(self, run, e, way, width):
        """The ways to choose a value with ?:, which is common for the next state."""
        inner = _bare(e)
        if inner.kind == X.ConditionalOp:
            truth = run._conditions(inner.conditions)
            if truth is not None:
                return self._right(run, inner.left if truth else inner.right, self._at(way, inner, truth), width)
            return self._split(way, [(want, self._right(run, part, self._at(way, inner, want), width))
                                     for want, part in ((True, inner.left), (False, inner.right))],
                               lambda wants: self._if(inner.conditions, wants[0]))
        value = run._eval(e)
        if any(x.kind in (K.Net, K.Variable) and _key(x) not in (self.key, *self.next) for x in _names(inner)) \
                or inner.kind not in _VALUES and _names(inner) and value is not None and self.key in map(_key, _names(inner)):
            self.computed = True
        if value is not None:
            value = value.rjust(width, "0")[-width:]
            if width == self.width:
                self._name(inner, value)
            return [self._with(way, to=value, text=_text(inner))]
        return [self._with(way, to=_real(inner.symbol) if inner.kind in _VALUES else "", text=_text(inner))]

    def _at(self, way, e, truth):
        return self._with(way, loc=(e.left if truth else e.right).sourceRange.start)

    def _name(self, e, bits):
        e = _bare(e)
        if e.kind in _VALUES and e.symbol.kind in (K.Parameter, K.EnumValue):
            self.names.setdefault(bits, e.symbol.name)

    # ---- the machine
    def read(self):
        enum = self.symbol.type.canonicalType.isEnum
        if enum:
            for v in self.symbol.type.canonicalType:
                bits = format(int(v.value.value) & ((1 << self.width) - 1), f"0{self.width}b") \
                    if not str(v.value).strip().lower().count("x") else None
                if bits:
                    self.names.setdefault(bits, v.name)
        todo = list(self.names) if enum else self._constants()
        states, by_state = [], {}
        while todo:
            state = todo.pop(0)
            if state in by_state:
                continue
            if len(states) >= MAX_STATES:
                raise _No(f"It has more than {MAX_STATES} values", self.symbol.location)
            states.append(state)
            by_state[state] = self._from(state)
            todo += [t.to for t in by_state[state] if t.to and t.to not in by_state]
        found = self._common(states, by_state)
        shared = {_same(t) for t in found if not t.source}
        found += [t for t in self._others(states) if _same(t) not in shared]
        self._mark_reset(found)
        return states, found

    def _constants(self):
        """What the code assigns to the register or compares it with."""
        found = {}

        def constant(e):
            value = self.body._constant(e)
            if value is not None and 0 <= value < 1 << self.width:
                bits = format(value, f"0{self.width}b")
                found.setdefault(bits)
                self._name(e, bits)

        def mine(e):
            e = _bare(e)
            return e.kind in _VALUES and _key(_real(e.symbol)) in keys

        def leaves(e):
            e = _bare(e)
            if e.kind == X.ConditionalOp:
                leaves(e.left)
                leaves(e.right)
            else:
                constant(e)

        def visit(n):
            if isinstance(n, ast.Statement) and n.kind == S.Case and mine(n.expr):
                for i in n.items:
                    for e in i.expressions:
                        if e.kind != X.ValueRange:
                            constant(e)
            elif isinstance(n, ast.Expression) and n.kind == X.Assignment and mine(n.left):
                leaves(n.right)
            elif isinstance(n, ast.Expression) and n.kind == X.BinaryOp and n.op in (B.Equality, B.CaseEquality):
                for a, b in ((n.left, n.right), (n.right, n.left)):
                    if mine(a):
                        constant(b)
            return ast.VisitAction.Advance
        nodes = [self.node, *self._followed()]
        keys = {self.key, *self.next}
        for node in nodes:
            (node.body if node.kind == K.ProceduralBlock else
             node.assignment if node.kind == K.ContinuousAssign else node.initializer).visit(visit)
        return list(found)

    def _followed(self):
        """The code of the signals that the register takes its next value from."""
        todo, nodes = [(self.key, self.node)], []
        while todo:
            key, node = todo.pop()
            self._target, self._over = key, {}
            found = []

            def leaves(e, found=found):
                e = _bare(e)
                if e.kind == X.ConditionalOp:
                    leaves(e.left)
                    leaves(e.right)
                elif e.kind in _VALUES:
                    found.append(_real(e.symbol))

            def visit(n):
                if isinstance(n, ast.Expression) and n.kind == X.Assignment \
                        and any(_key(x) == self._target for x in self._written(n.left)):
                    leaves(n.right)
                return ast.VisitAction.Advance
            if node.kind in (K.ProceduralBlock, K.ContinuousAssign):
                (node.body if node.kind == K.ProceduralBlock else node.assignment).visit(visit)
            else:
                leaves(node.initializer)
            for s in found:
                driver = self.machines.logic(_key(s))
                if driver is not None and _key(s) not in self.next and _key(s) != self.key:
                    self.next[_key(s)] = driver
                    nodes.append(driver)
                    todo.append((_key(s), driver))
        return nodes

    def _from(self, state):
        """The transitions out of one state."""
        found = []

        def add(way, guards, depth):
            to = way.to
            if to is None:
                if depth:
                    raise _No("Its next state is not assigned on every way through the code",
                              way.loc or self.node.location)
                found.append(Transition(state, state, guards, None))
                return
            where = self.locate(way.loc)
            if isinstance(to, str):
                known = to if to and not to.strip("01") else ""
                found.append(Transition(state, known, guards, where, "" if known else way.text, spot=_spot(way.loc)))
                return
            driver = self.machines.logic(_key(to))
            if driver is None or depth > 3:
                found.append(Transition(state, "", guards, where, way.text, spot=_spot(way.loc)))
                return
            for inner in self.ways(state, to, driver):
                if inner.loc is None:
                    inner.loc = driver.location
                add(inner, [*guards, *inner.guards], depth + 1)
        for way in self.ways(state, self.symbol, self.node):
            add(way, list(way.guards), 0)
        return _merged(found)

    def _others(self, states):
        """What happens from codes that are not a state, if the same is found for some of them."""
        free, n = [], 0
        while len(free) < MAX_OTHER and n < 1 << self.width and n <= len(states) + MAX_OTHER:
            bits = format(n, f"0{self.width}b")
            if bits not in states:
                free.append(bits)
            n += 1
        kept = None
        for bits in free:
            found = [t for t in self._from(bits) if t.to != bits]
            if kept is not None and [_same(t) for t in found] != [_same(t) for t in kept]:
                return []
            kept = found
        for t in kept or []:
            t.source = OTHER
        return kept or []

    @staticmethod
    def _common(states, by_state):
        """All transitions, with those that are the same in every state only once."""
        def sign(t):
            return _same(t) if t.where else ("stay", *_same(t)[1:])
        shared = set.intersection(*({sign(t) for t in by_state[s]} for s in states)) if len(states) > 1 else set()
        found = []
        for t in by_state[states[0]] if states else []:
            if sign(t) in shared:
                found.append(t)
        for s in states:
            found += [t for t in by_state[s] if sign(t) not in shared]
        for t in found:
            if sign(t) in shared:
                t.source = ""
                t.to = t.to if t.where else ""
        return found

    def _mark_reset(self, found):
        timing = self.node.body.timing
        events = [e for e in (timing.events if timing.kind == T.EventList else [timing])]
        keys = {_key(x) for e in events for x in _names(e.expr)} if len(events) > 1 else set()
        for t in found:
            if t.source == "" and t.to and len(t.guards) == 1 and any(
                    _key(x) in keys or _RESET.search(x.name) for e in t.guards[0].exprs for x in _names(e)):
                t.reset = True
                for other in found:
                    for g in other.guards:
                        g.quiet = g.quiet or g.place == t.guards[0].place and g.want != t.guards[0].want


def _same(t):
    return t.to, t.spot, t.text, tuple((g.place, g.want) for g in t.guards)


def _merged(found):
    """Without conditions that make no difference: the same happens if they go the other way."""
    again = True
    while again:
        again, index = False, {}
        for t in found:
            index.setdefault((t.to, t.spot, t.text, len(t.guards)), []).append(t)
        for group in index.values():
            seen = {}
            for t in group:
                signs = [(g.place, g.want) for g in t.guards]
                for i, (place, want) in enumerate(signs):
                    if not isinstance(want, bool):
                        continue
                    rest = tuple(signs[:i]), place, tuple(signs[i + 1:])
                    other = seen.get((rest, not want))
                    if other is not None:
                        found.remove(t)
                        other.guards = other.guards[:i] + other.guards[i + 1:]
                        again = True
                        break
                    seen[rest, want] = t
                if again:
                    break
            if again:
                break
    return found


# ------------------------------------------------------------------ the machines of a module

class Machine:
    def __init__(self, reader, module, states, transitions):
        self.symbol, self.node, self.body, self.module = reader.symbol, reader.node, reader.body, module
        self.reader = reader
        self.name, self.path = reader.symbol.name, reader.symbol.hierarchicalPath
        self.width, self.names = reader.width, reader.names
        self.states, self.transitions = states, transitions
        self.where = reader.locate(reader.symbol.location)
        self.followed = [(reader.machines.symbols[k], n) for k, n in reader.next.items()]
        self.reset = next((t.to for t in transitions if t.reset), "") or self._initial()
        if self.reset in states:                 # the drawing starts there
            states.remove(self.reset)
            states.insert(0, self.reset)

    def _initial(self):
        e = self.symbol.initializer
        value = self.body._constant(e) if e is not None else None
        return "" if value is None else format(value & ((1 << self.width) - 1), f"0{self.width}b")

    def state(self, bits):
        """The name of a state, or its number."""
        if bits.strip("01"):
            return "X" if "x" in bits else "Z"
        return self.names.get(bits) or str(int(bits, 2))

    def watch(self, link):
        return Watch(self, link)


class Machines:
    """The state machines of one module."""

    def __init__(self, tracer, module):
        self.tracer, self.module = tracer, module
        self.body = tracer._body(module)
        self.symbols = {_key(s): s for s in _members(module.symbol.body) if s.kind in (K.Net, K.Variable)}
        self._writers, self._reads, self._nodes, self._cones = {}, {}, {}, {}
        for key, uses in self.body.uses.items():
            for u in uses:
                if u.write and u.kind not in _ONCE:
                    self._writers.setdefault(key, {})[id(u.node)] = u
                elif not u.write and u.node is not None:
                    self._reads.setdefault(id(u.node), set()).add(key)
        self.found = []
        for key, symbol in self.symbols.items():
            m = self._read(key, symbol)
            if m is not None:
                self.found.append(m)

    def logic(self, key):
        """The one piece of combinational code that gives a signal its value, or None."""
        if key not in self._nodes:
            writers, node = list(self._writers.get(key, {}).values()), None
            if len(writers) == 1 and key in self.symbols:
                n = writers[0].node
                if n.kind == K.ContinuousAssign or n.kind == K.ProceduralBlock and \
                        (_procedure(n) or (None, True))[1] is False or \
                        n.kind == K.Net and n.initializer is not None and _key(n) == key:
                    node = n
            self._nodes[key] = node
        return self._nodes[key]

    def cone(self, key):
        """Keys of all signals that the logic of a signal reads, directly or not."""
        if key not in self._cones:
            seen, todo = set(), [key]
            while todo:
                node = self.logic(todo.pop())
                if node is not None:
                    new = self._reads.get(id(node), set()) - seen
                    seen |= new
                    todo += new
            self._cones[key] = seen
        return self._cones[key]

    def _read(self, key, symbol):
        """A Machine or a Problem, or None if this is no state machine."""
        type_, writers = symbol.type.canonicalType, list(self._writers.get(key, {}).values())
        if not type_.isIntegral or type_.isStruct or type_.isPackedUnion or not writers:
            return None
        clocked = [u for u in writers if u.node.kind == K.ProceduralBlock and (_procedure(u.node) or (0, 0))[1]]
        if not clocked or _size(type_) > 64:
            return None
        node = clocked[0].node
        reader = _Reader(self, symbol, node)
        nodes = [node, *reader._followed()]
        used, chosen = self._own(nodes, {key, *reader.next} if reader.next else {key}, key)
        named = type_.isEnum or bool(_NAME.search(symbol.name))
        if not used or not (named or chosen):
            return None
        try:
            if len(writers) > 1:
                raise _No("It is assigned in more than one place", writers[1].loc)
            states, transitions = reader.read()
        except _No as no:
            return Problem(symbol.name, self.module, no.why, self.tracer.design.locate(no.loc)) \
                if type_.isEnum or named and chosen else None
        moves = {(t.source, t.to) for t in transitions if t.source not in ("", OTHER) and t.to != t.source}
        if len(states) < 2 or not any(to for _, to in moves) or reader.computed and not named:
            if type_.isEnum and any(t.text for t in transitions):
                t = next(t for t in transitions if t.text)
                return Problem(symbol.name, self.module, f"Its next state “{t.text}” cannot be followed", t.where)
            return None
        return Machine(reader, self.module, states, transitions)

    def _own(self, nodes, keys, own):
        """(whether the code that sets a register reads it, whether a case is about it)."""
        used = any(own in self._reads.get(id(n), ()) for n in nodes)
        chosen = []

        def visit(n):
            if isinstance(n, ast.Statement) and n.kind == S.Case and any(
                    _key(x) in keys for e in [n.expr, *(e for i in n.items for e in i.expressions)] for x in _names(e)):
                chosen.append(n)
            return ast.VisitAction.Advance
        for n in nodes:
            if n.kind == K.ProceduralBlock:
                n.body.visit(visit)
        return used, bool(chosen)


# ------------------------------------------------------------------ what a recording shows

class _Replay(_Run):
    """Notes which way each condition went."""

    def __init__(self, *args):
        super().__init__(*args)
        self.decided = {}

    def _conditions(self, conditions):
        truth = super()._conditions(conditions)
        self.decided[_place(conditions[0].expr)] = truth
        return truth

    def _case(self, s):
        choices = _choices(self, s)
        self.decided[_place(s.expr)] = {choices[0][0]} if len(choices) == 1 else None
        super()._case(s)


class _Finder(Finder):
    run_type = _Replay


@dataclass
class Reason:
    """Which transition was taken at a clock edge, as far as the recording tells."""
    time: int                                    # of the edge; None if not known
    old: str
    new: str
    taken: list = field(default_factory=list)    # Transitions; one if `sure`
    sure: bool = False
    why: str = ""                                # why it is not sure
    truth: dict = field(default_factory=dict)    # Guard -> True, False or None


@dataclass
class Seen:
    """A machine at one time."""
    bits: str = ""           # "" if not known
    why: str = ""            # then: why not
    legal: bool = True       # whether it is one of the states
    since: int = 0
    change: Reason = None    # the last one; None if the state has not changed yet
    stay: Reason = None      # the last clock edge, if the state did not change there


class Watch:
    def __init__(self, machine, link):
        self.machine, self.link = machine, link
        self.finder = _Finder(None, link)
        self.signal = link.signal(machine.symbol)
        self._code = self._as_code(machine.symbol, machine.node)
        self._known = {}

    def _as_code(self, symbol, node):
        return Code(self.machine.body, node, "always", _key(symbol), symbol.hierarchicalPath,
                    (0, _size(symbol.type) - 1), symbol)

    def at(self, time):
        m, signal = self.machine, self.signal
        if signal is None:
            return Seen(why=f"{m.name} is not recorded")
        if signal.wave.width != m.width:
            return Seen(why=f"{m.name} is recorded with another width, as if parameters differ")
        place = self.finder.since(m.symbol, time)
        if place is None:
            return Seen(why=f"{m.name} has no value yet")
        wave, i = signal.wave, place[1]
        seen = Seen(wave.bits(i), since=wave.time(i))
        seen.legal = seen.bits in m.states
        if (before := wave.prev(i)) >= 0:
            seen.change = self._reason(wave.bits(before), seen.bits, seen.since)
        edge = self._edge(time)
        if edge is not None and edge > seen.since:
            seen.stay = self._reason(seen.bits, seen.bits, edge)
        return seen

    def _edge(self, time):
        try:
            return self.finder._edge([e for e in self._events()], time)[0]
        except _CannotRun:
            return None

    def _events(self):
        timing = self.machine.node.body.timing
        return timing.events if timing.kind == T.EventList else [timing]

    def _reason(self, old, new, time):
        if (old, new, time) not in self._known:
            self._known[old, new, time] = self._find(old, new, time)
        return self._known[old, new, time]

    def _find(self, old, new, time):
        m, r = self.machine, Reason(None, old, new)
        source = old if old in m.states else OTHER
        there = [t for t in m.transitions if t.source in ("", source) and
                 (t.to == new or not t.to and (t.where or old == new))]
        try:
            r.time, run = self.finder._run(self._code, time)
        except _CannotRun as why:
            r.taken = there
            r.why = self._lacks(why.missing) if why.missing else "its code cannot be run with the recorded values"
            return r
        decided, last = dict(run.decided), self._last(run, m.symbol)
        places = {last and _spot(last.loc)}      # where the value can come from
        for symbol, node in m.followed:
            try:
                inner = self.finder._run(self._as_code(symbol, node), r.time - 1)[1]
            except _CannotRun:
                continue
            decided.update(inner.decided)
            if w := self._last(inner, symbol):
                places.add(_spot(w.loc))
        for t in m.transitions:
            for g in t.guards:
                r.truth[g] = g.truth(decided)
        ways = {t: _all([r.truth[g] for g in t.guards]) for t in there}
        if not any(ways.values()) and last is not False and (last.value == new if last else old == new):
            for t in there:                      # it is known what was assigned, if not why
                if t.spot not in places:
                    ways[t] = False
            if len(left := [t for t in there if ways[t] is None]) == 1:
                ways[left[0]] = True
        sure = [t for t in there if ways[t]]
        r.taken = sure or [t for t in there if ways[t] is None]
        r.sure = len(sure) == 1 and bool(sure[0].to or old == new or last and last.value == new)
        if r.sure:
            return r
        if old.strip("01"):
            r.why = "the state before was not known"
        elif not there:
            r.why = "the code has no such transition"
        elif not r.taken:
            r.why = "the recorded values do not lead to it"
        else:
            lacking = list(dict.fromkeys(x for t in r.taken for g in t.guards if r.truth[g] is None
                                         for x in self._lacking(g, r.time)))
            r.why = "; ".join(lacking[:3]) or "the code leaves more than one way"
        return r

    def _last(self, run, symbol):
        """The last assignment to a signal in a run, or None; False if that is not certain."""
        w = next((w for w in reversed(run.writes) if w.key == _key(symbol)), None)
        return w if w is None or w.sure and w.exact else False

    def _lacks(self, path):
        return self.finder.why_missing(path)

    def _lacking(self, guard, time):
        """What is not known about the signals of a condition."""
        found = []
        for e in guard.exprs:
            for s in _names(e):
                if s.kind in (K.Net, K.Variable) and not s.parentScope.isProceduralContext \
                        and self.finder._value(s, time, before=True) is None:
                    found.append(self._lacks(s.hierarchicalPath))
        return found

"""Makes an ASM chart of a state machine: what each state does, and the decisions on the way to the next one.

    chart = Chart(machine)
    chart.starts                                 # bits of a state, or OTHER -> its first Block
    chart.always                                 # Ops that are the same in every state

For each state, the code of the machine and all other code that depends on the state is followed with the
state known. What it assigns goes into the state's box, or into a box of its own below the decision that it
depends on. The code runs at the same time, so the order of independent decisions has no meaning.

No Qt in here.
"""
import math
from dataclasses import dataclass, field

from pyslang import ast

from active import _CannotRun
from fsm import (_LOOPS, _VALUES, K, OTHER, S, T, X, _bare, _choices, _key, _names, _No, _place, _procedure, _real, _size,
                 _spot, _text, _Unsettled, _Way)

STATE, TEST, OUTPUT, EXIT = "state", "test", "output", "exit"
MAX_BLOCKS = 150             # for one state


@dataclass(eq=False)
class Op:
    """Something that is assigned."""
    text: str
    where: tuple
    spot: tuple = None
    key: object = None       # what is written: (key of the signal, text of the target)

    def sign(self):
        return self.spot, self.text

    def written(self):
        return {self.key[0]} if self.key else set()


@dataclass(eq=False)
class _Next:
    """Assigns the state register, or a signal that it takes its next value from."""
    key: tuple
    e: object                # the assignment, or None for wire x = a;
    value: object            # the expression that is assigned
    run: object
    clocked: bool
    loc: object

    def sign(self):
        return _Next, _spot(self.loc)

    def written(self):
        return {self.key}


class _Stop:
    """return"""

    def sign(self):
        return _Stop

    def written(self):
        return set()


@dataclass(eq=False)
class _Test:
    place: tuple
    text: str                # what is in the diamond
    where: tuple
    ways: list               # [(want, label, items)]
    known: object = None     # the same for conditions that must go the same way
    turned: bool = False     # whether it is the opposite of what `known` says
    late: object = None      # () -> want or None; for conditions about the next state
    needs: tuple = ()        # keys of next-state signals that it reads
    run: object = None

    def sign(self):
        return self.place, tuple((w, tuple(i.sign() for i in items)) for w, _, items in self.ways)

    def written(self):
        return set().union(*(i.written() for _, _, items in self.ways for i in items))


@dataclass(eq=False)
class Block:
    kind: str
    text: str = ""
    where: tuple = None
    ops: list = field(default_factory=list)
    outs: list = field(default_factory=list)     # [(wants, label, Block)]; wants is a tuple
    place: tuple = None      # of the condition, as in fsm.Guard
    to: str = ""             # EXIT: bits of the next state; "" if not known
    stays: bool = False      # EXIT: nothing is assigned
    x = y = 0.0              # the middle of the top, see arrange()
    w = h = 0.0

    def all(self):
        """This block and those after it, each once, a block before those it leads to."""
        seen, order = set(), []

        def visit(b):
            if id(b) not in seen:
                seen.add(id(b))
                for _, _, n in reversed(b.outs):
                    visit(n)
                order.append(b)
        visit(self)
        return order[::-1]


class _TooMany(Exception):
    pass


def _source(s):
    syntax = getattr(s, "syntax", None)
    return " ".join(str(syntax).split()) if syntax is not None else ""


class Chart:
    def __init__(self, machine):
        self.machine, self.reader = machine, machine.reader
        self.machines = self.reader.machines
        self.nexts = {machine.reader.key, *machine.reader.next}
        self.always, self.starts, self.nodes, self.cut = [], {}, [], set()
        self._idle = self._no_reset()
        codes = {s: s for s in machine.states}
        if any(t.source == OTHER for t in machine.transitions):
            codes[OTHER] = next(b for b in (format(n, f"0{machine.width}b") for n in range(1 << machine.width))
                                if b not in machine.states)
        self._read(codes)

    # ---- which code
    def _no_reset(self):
        """{key: value} of a reset signal that is not active, and the place of its condition."""
        for t in self.machine.transitions:
            if t.reset:
                g = t.guards[0]
                self._reset_place = g.place, g.want
                names = {_key(x): x for e in g.exprs for x in _names(e)}
                if len(names) == 1 and len(g.exprs) == 1 and _size(next(iter(names.values())).type) == 1:
                    key = next(iter(names))
                    for bits in "01":
                        run = _Unsettled(self.machine.body, lambda s, b=bits: b)
                        run._prepare(g.exprs[0])
                        v = run._eval(g.exprs[0])
                        if v is not None and ("1" in v) != g.want:
                            return {key: bits}
                return {}
        self._reset_place = None, None
        return {}

    def _depends(self, node):
        reads = self.machines._reads.get(id(node), set())
        return bool(reads & self.nexts) or any(self.reader.key in self.machines.cone(k) for k in reads)

    def _others(self):
        """The procedures that are not part of the machine, but depend on its state."""
        own = {id(self.machine.node), *(id(n) for _, n in self.machine.followed)}
        found, about_next = {}, {}
        for key in self.machines.symbols:
            for u in self.machines._writers.get(key, {}).values():
                n = u.node
                if n.kind == K.ProceduralBlock and id(n) not in own and _procedure(n) and self._depends(n):
                    late = self.machines._reads.get(id(n), set()) & (self.nexts - {self.reader.key})
                    (about_next if late else found)[id(n)] = n
        return list(found.values()), list(about_next.values())

    def _run(self, state, node):
        run = self.reader._run(state, node, type_=_Unsettled)
        inner = run.value_of
        run.value_of = lambda s: self._idle.get(_key(s)) or inner(s)
        return run

    def _read(self, codes):
        before, after = self._others()
        followed = list({id(n): (s, n) for s, n in reversed(self.machine.followed)}.values())
        order = [(None, n) for n in before] + followed + [(self.machine.symbol, self.machine.node)] + \
            [(None, n) for n in after]
        self.nodes = [n for _, n in order]
        own = {id(n) for s, n in order if s is not None}
        table = {c: [] for c in codes}           # state -> its items, for each procedure
        for symbol, node in order:
            each = {c: self._items(bits, symbol, node) for c, bits in codes.items()}
            shared = self._shared(each)
            rest = {c: [i for i in items if i.sign() not in shared] for c, items in each.items()}
            if id(node) in own or any(rest.values()):
                first = next(iter(each.values()))
                self.always += [self._line(i) for i in first if i.sign() in shared]
                self._prune(list(rest.values()))
                for c in codes:
                    table[c].append(rest[c])
        moore = self._moore(codes)
        for c, bits in codes.items():
            self.starts[c] = self._state(c, bits, moore[c], table[c])

    @staticmethod
    def _shared(each):
        """The signs of what is done in every state, and does not replace something that differs."""
        shared = set.intersection(*({i.sign() for i in items} for items in each.values()))
        for items in each.values():
            special = set()
            for i in items:
                if i.sign() not in shared:
                    special |= i.written()
                elif isinstance(i, (_Next, _Stop)) or i.written() & special or \
                        isinstance(i, _Test) and i.needs:
                    shared.discard(i.sign())
        return shared

    def _prune(self, lists):
        """Empty the decisions, or parts of them, that are the same in every state."""
        tests = [{i.place: i for i in items if isinstance(i, _Test)} for items in lists]
        for place, test in tests[0].items():
            same = [t.get(place) for t in tests]
            if None in same or len({tuple(w for w, _, _ in t.ways) for t in same}) > 1:
                continue
            pruned = False
            for n in range(len(test.ways)):
                parts = [t.ways[n][2] for t in same]
                if parts[0] and not any(_stops(t) for t in same) and not any(_nexts(i) for p in parts for i in p) and \
                        len({tuple(i.sign() for i in p) for p in parts}) == 1:
                    for p in parts:
                        p.clear()
                    pruned = True
                else:
                    self._prune(parts)
            if pruned:
                self.always.append(self._line(test))

    @staticmethod
    def _line(item):
        return item if isinstance(item, Op) else Op(f"depending on {item.text}: see the code", item.where, item.place)

    # ---- the code of one state, as Ops, _Nexts and _Tests
    def _items(self, state, symbol, node):
        run = self._run(state, node)
        if node.kind == K.ContinuousAssign:
            run._prepare(node.assignment)
            return self._assigned(run, node.assignment, False)
        if node.kind != K.ProceduralBlock:
            run._prepare(node.initializer)
            return self._value(run, _key(symbol), None, node.initializer, False, node.location)
        stmt, clocked = _procedure(node)
        run._prepare(stmt)
        return self._flow(run, stmt, clocked)

    def _flow(self, run, s, clocked):
        if s is None:
            return []
        k, where = s.kind, self.reader.locate(s.sourceRange.start)
        if k == S.List:
            return [i for x in s.list for i in self._flow(run, x, clocked)]
        if k == S.Block and s.blockKind == ast.StatementBlockKind.Sequential:
            return self._flow(run, s.body, clocked)
        if k == S.Timed and s.timing.kind == T.Delay:
            return self._flow(run, s.stmt, clocked)
        if k == S.Return:
            return [_Stop()]
        if k == S.ExpressionStatement:
            e = s.expr
            if e.kind == X.Assignment:
                return self._assigned(run, e, clocked)
            if e.kind == X.Call and e.isSystemCall:
                return []
            keys = [_key(x) for x in self.reader._written(e.operand)] if e.kind == X.UnaryOp else []
            return [Op(_text(e), where, _spot(s.sourceRange.start), keys and (keys[0], _text(e.operand)) or None)]
        if k == S.Conditional:
            place = _place(s.conditions[0].expr)
            truth = run._conditions(s.conditions)
            if truth is None and place == self._reset_place[0]:
                truth = not self._reset_place[1]
            if truth is not None:
                return self._flow(run, s.ifTrue if truth else s.ifFalse, clocked)
            return [self._if(run, s.conditions, self._flow(run, s.ifTrue, clocked), self._flow(run, s.ifFalse, clocked))]
        if k == S.Case:
            choices = _choices(run, s)
            if len(choices) == 1:
                return self._flow(run, choices[0][1], clocked)
            return [self._case(run, s, [(n, self._flow(run, part, clocked)) for n, part in choices])]
        if k in _LOOPS and self._sets_next(s):
            text = f"loop at line {where[1]}"
            return [_Test(_place(s), text, where, [("none", "nothing", []), ("some", "last one", self._flow(run, s.body, clocked))])]
        if k in (S.Empty, S.VariableDeclaration, S.ImmediateAssertion, S.ConcurrentAssertion, S.EventTrigger):
            return []
        return [Op(_source(s), where, _spot(s.sourceRange.start))]

    def _sets_next(self, s):
        found = []

        def visit(n):
            if isinstance(n, ast.Expression) and n.kind == X.Assignment and \
                    any(_key(x) in self.nexts for x in self.reader._written(n.left)):
                found.append(n)
            return ast.VisitAction.Advance
        s.visit(visit)
        return bool(found)

    def _needs(self, exprs):
        return tuple({_key(x) for e in exprs for x in _names(e)} & (self.nexts - {self.reader.key}))

    def _if(self, run, conditions, yes, no):
        exprs = [c.expr for c in conditions]
        text = " && ".join(_text(e) for e in exprs)
        known, turned = None, False
        if len(exprs) == 1:                      # the same condition, or its opposite, can come again
            e = _bare(exprs[0])
            while e.kind == X.UnaryOp and e.op in (ast.UnaryOperator.LogicalNot, ast.UnaryOperator.BitwiseNot) \
                    and _size(e.operand.type) == 1:
                e, turned = _bare(e.operand), not turned
            known = self._fixed(run, e)
        return _Test(_place(exprs[0]), text, self.reader.locate(exprs[0].sourceRange.start),
                     [(True, "yes", yes), (False, "no", no)], known, turned,
                     lambda: run._conditions(conditions), self._needs(exprs), run)

    def _fixed(self, run, e):
        """What identifies a condition, if it has one value in all code; else None."""
        names = _names(e)
        if any(s.kind not in (K.Net, K.Variable, K.Parameter, K.EnumValue) or run._local(s) or _key(s) in self.nexts
               for s in names):
            return None
        return _text(e).replace("(", "").replace(")", ""), tuple(_key(s) for s in names)

    def _case(self, run, s, choices):
        plain = _bare(s.expr).kind in (X.IntegerLiteral, X.UnbasedUnsizedIntegerLiteral)      # case (1'b1)
        ways = []
        for n, items in choices:
            label = "otherwise" if n == "default" else " or ".join(_text(e) for e in s.items[n].expressions)
            ways.append((n, label, items))

        def late():
            now = _choices(run, s)
            return now[0][0] if len(now) == 1 else None
        exprs = [s.expr, *(e for i in s.items for e in i.expressions)]
        return _Test(_place(s.expr), "which holds first" if plain else _text(s.expr),
                     self.reader.locate(s.expr.sourceRange.start), ways,
                     None if plain or not (f := self._fixed(run, s.expr)) else ("case", _place(s.expr), f),
                     late=late, needs=self._needs(exprs), run=run)

    def _assigned(self, run, e, clocked):
        written = self.reader._written(e.left)
        own = next((_key(x) for x in written if _key(x) in self.nexts), None)
        if own is not None:
            return self._value(run, own, e, e.right, clocked, e.sourceRange.start)
        text = f"{_text(e.left)} {'<=' if e.isNonBlocking else '='} {self._resolved(run, e.right)}" \
            if not e.isCompound else _text(e)
        return [Op(text, self.reader.locate(e.sourceRange.start), _spot(e.sourceRange.start),
                   (_key(written[0]), _text(e.left)) if written else None)]

    @staticmethod
    def _resolved(run, e):
        """The text of a value, without choices that the state decides."""
        while (inner := _bare(e)).kind == X.ConditionalOp and (truth := run._conditions(inner.conditions)) is not None:
            e = inner.left if truth else inner.right
        return _text(inner)

    def _value(self, run, key, e, value, clocked, loc):
        """A next state, with a _Test for each ?: in it."""
        inner = _bare(value)
        if inner.kind == X.ConditionalOp and (e is None or self._whole(e)):
            truth = run._conditions(inner.conditions)
            sides = [self._value(run, key, e, part, clocked, part.sourceRange.start) if truth in (None, want) else []
                     for want, part in ((True, inner.left), (False, inner.right))]
            return sides[not truth] if truth is not None else [self._if(run, inner.conditions, *sides)]
        return [_Next(key, e, value, run, clocked, loc)]

    @staticmethod
    def _whole(e):
        return _bare(e.left).kind in _VALUES and not e.isCompound

    # ---- outputs that are assigned outside a procedure
    def _moore(self, codes):
        """{state: [Op]} of the assigns whose value differs between states. Zeros are left out."""
        found = {c: [] for c in codes}
        followed = {id(n) for n in self.nodes}
        for key, symbol in self.machines.symbols.items():
            node = self.machines.logic(key)
            if node is None or node.kind == K.ProceduralBlock or id(node) in followed or \
                    self.reader.key not in self.machines._reads.get(id(node), ()):
                continue
            e = node.assignment if node.kind == K.ContinuousAssign else None
            right, name = e.right if e else node.initializer, _text(e.left) if e else symbol.name
            loc = e.sourceRange.start if e else node.location
            each = {}
            for c, bits in codes.items():
                run = self._run(bits, node)
                run._prepare(right)
                value = run._eval(right)
                text = self._resolved(run, right)
                if value is not None and not value.strip("01"):
                    text = text if _named(right, run) else str(int(value, 2))
                each[c] = text, value is not None and not value.strip("0")
            if len({t for t, _ in each.values()}) > 1:
                for c, (text, zero) in each.items():
                    if not zero:
                        found[c].append(Op(f"{name} = {text}", self.reader.locate(loc), _spot(loc), (key, name)))
        return found

    # ---- from the items to blocks
    def _state(self, code, bits, moore, procedures):
        first, rest = list(moore), []
        for items in procedures:                 # what does not depend on a condition is in the state's box
            later, stopped, left = set(), False, []
            for i in items:
                stopped = stopped or isinstance(i, _Stop) or isinstance(i, _Test) and _stops(i)
                if isinstance(i, Op) and not stopped and not i.written() & later:
                    first.append(i)
                else:
                    later |= i.written()
                    left.append(i)
            rest.append(self._sorted(left))
        name = "other codes" if code == OTHER else self.machine.state(code)
        first = list({(i.key or i.spot): i for i in first}.values())
        start = Block(STATE, name, first[0].where if first else self.machine.where, first)
        for track in (True, False):
            try:
                after = _Builder(self, bits, rest, track).block
                if after is None:
                    after = Block(EXIT, name, to=bits, stays=True)
                start.outs = [((), "", after)]
                return start
            except (_TooMany, RecursionError):
                continue
        self.cut.add(code)
        start.outs = [((), "", Block(OUTPUT, "", self.machine.where,
                                     [Op("Too many ways to draw: see the list", self.machine.where)]))]
        return start

    @staticmethod
    def _sorted(items):
        """Decisions without an influence on the next state first: the ways meet again after them."""
        if any(isinstance(i, _Stop) or isinstance(i, _Test) and _stops(i) for i in items):
            return items
        before, after, fixed = [], [], set()
        for i in items:
            if _nexts(i) or i.written() & fixed or isinstance(i, _Test) and i.needs:
                after.append(i)
                fixed |= i.written()
            else:
                before.append(i)
        return before + after

    # ---- a recording
    def follow(self, watch, state, new, time):
        """({blocks and (block, number of the way out)} on the way at a clock edge, whether that is certain)."""
        decided = {}
        for node in self.nodes:
            clocked = node.kind == K.ProceduralBlock and _procedure(node)[1]
            try:
                symbol = next((s for s, n in self.machine.followed if n is node), self.machine.symbol)
                run = watch.finder._run(watch._as_code(symbol, node), time if clocked else time - 1)[1]
            except _CannotRun:
                continue
            decided.update(run.decided)
        start = self.starts.get(state if state in self.starts else OTHER)
        if start is None:
            return set(), False
        known = {}

        def ways(b):
            """What is marked from a block on, or None if the new state is not reached."""
            if id(b) in known:
                return known[id(b)]
            if b.kind == EXIT:
                found = ({b}, True) if b.to == new or not b.to else None
            elif not b.outs:
                found = {b}, False
            else:
                went = decided.get(b.place) if b.kind == TEST else None
                went = went if isinstance(went, set) else {went}
                some = [n for n, (wants, _, _) in enumerate(b.outs) if b.kind != TEST or went & set(wants)]
                sure = bool(some)
                ends = [(n, w) for n in some or range(len(b.outs)) if (w := ways(b.outs[n][2]))]
                found = (set().union({b}, *({(b, n)} | w[0] for n, w in ends)),
                         sure and all(w[1] for _, w in ends)) if ends else None
            known[id(b)] = found
            return found
        return ways(start) or ({start}, False)


def _named(e, run):
    """Whether what is left of an expression is a constant with a name or a number."""
    while (inner := _bare(e)).kind == X.ConditionalOp and (truth := run._conditions(inner.conditions)) is not None:
        e = inner.left if truth else inner.right
    return inner.kind in (X.IntegerLiteral, X.UnbasedUnsizedIntegerLiteral) or \
        inner.kind in _VALUES and inner.symbol.kind in (K.Parameter, K.EnumValue)


def _stops(test):
    return any(isinstance(i, _Stop) or isinstance(i, _Test) and _stops(i) for _, _, items in test.ways for i in items)


def _nexts(item):
    return isinstance(item, _Next) or isinstance(item, _Test) and any(_nexts(i) for _, _, items in item.ways for i in items)


class _Builder:
    """The blocks of one state. Ways that lead to the same meet again."""

    def __init__(self, chart, state, procedures, track):
        self.chart, self.state, self.track = chart, state, track
        self.made, self.cells, self.again, self.exits, self.count = {}, {}, {}, {}, 0
        work = None
        for items in reversed(procedures):
            work = self._cell(items, work, work)
        self.block = self._go(work, {}, {})

    def _cell(self, items, rest, end):
        """A list of (item, rest, what follows after a return), the same one for the same items."""
        key = id(items), id(rest)
        if key not in self.cells:
            cell = rest
            for i in reversed(items):
                cell = i, cell, end
            self.cells[key] = cell, items, rest
        return self.cells[key][0]

    def _used(self, cell):
        """The conditions that can come from here on."""
        if cell is None:
            return frozenset()
        if id(cell) not in self.again:
            def inside(i):
                return {i.known}.union(*(inside(j) for _, _, items in i.ways for j in items)) \
                    if isinstance(i, _Test) else set()
            self.again[id(cell)] = self._used(cell[1]) | inside(cell[0])
        return self.again[id(cell)]

    def _go(self, work, pending, known):
        """The first block for the work that is left. `pending`: key -> (what was assigned, text, where)."""
        used = self._used(work)
        known = {k: v for k, v in known.items() if k in used}
        key = id(work), tuple(sorted(pending.items(), key=str)), frozenset(known.items())
        if key not in self.made:
            self.made[key] = self._make(work, dict(pending), known)
        return self.made[key]

    def _make(self, work, pending, known):
        ops, after = [], None
        while work is not None:
            item, rest, end = work
            if ops and isinstance(item, _Test):  # a block of its own, which other ways can lead to as well
                after = self._go(work, pending, known)
                break
            if isinstance(item, _Stop):
                work = end
                continue
            work = rest
            if isinstance(item, Op):
                ops.append(item)
            elif isinstance(item, _Next):
                pending[item.key] = self._assign(item, pending)
            else:
                went = self._late(item, pending)
                if went is None and item.known is not None and item.known in known:
                    went = known[item.known]
                    went = went != item.turned if isinstance(went, bool) else went
                ways = [w for w in item.ways if went is None or w[0] == went]
                if len(ways) == 1:
                    work = self._cell(ways[0][2], rest, end)
                    continue
                after = self._test(item, ways, rest, end, pending, known)
                break
        else:
            after = self._exit(pending)
        if ops:
            ops = list({(o.key or o.spot): o for o in ops}.values())
            self._more()
            after = Block(OUTPUT, "", ops[0].where, ops, [((), "", after)])
        return after

    def _more(self):
        self.count += 1
        if self.count > MAX_BLOCKS:
            raise _TooMany

    def _late(self, item, pending):
        """How a condition about the next state goes, now that this is known."""
        if not item.needs or not any(k in pending for k in item.needs):
            return None
        for k in item.needs:
            value = pending.get(k, (None,))[0]
            item.run._set(self.chart.machines.symbols[k], value if isinstance(value, str) and value else None)
        return item.late()

    def _test(self, item, ways, rest, end, pending, known):
        found = {}
        for want, label, items in ways:
            now = dict(known)
            if self.track and item.known is not None:
                now[item.known] = want != item.turned if isinstance(want, bool) else want
            block = self._go(self._cell(items, rest, end), pending, now)
            wants, labels, _ = found.setdefault(id(block), ([], [], block))
            wants.append(want)
            labels.append(label)
        if len(found) == 1:
            return next(iter(found.values()))[2]
        self._more()
        return Block(TEST, item.text, item.where, place=item.place,
                     outs=[(tuple(w), "otherwise" if "otherwise" in n else " or ".join(n), b) for w, n, b in found.values()])

    def _assign(self, item, pending):
        """(bits, key of a signal or "", text, where) that an assignment leaves behind."""
        reader, e, symbol = self.chart.reader, item.e, self.chart.machines.symbols[item.key]
        reader._target = item.key
        old = pending.get(item.key, (None,))[0]
        way = _Way(to=old, loc=item.loc)
        try:
            if e is None or self.chart._whole(e):
                ways = reader._right(item.run, item.value, way, _size(symbol.type if e is None else e.left.type))
            else:
                ways = reader._assign(item.run, e, way, self.state if item.clocked else None)
        except _No:
            ways = []
        to, text = (ways[0].to, ways[0].text) if len(ways) == 1 else ("", _text(item.value))
        where = reader.locate(item.loc)
        if not isinstance(to, str) and to is not None:
            if _key(to) in pending:              # state <= next
                return pending[_key(to)]
            to = ""
        return to if to and not to.strip("01") else "", text, where

    def _exit(self, pending):
        to, text, where = pending.get(self.chart.reader.key, (self.state, "", None))
        key = to, text if not to else "", where
        if key not in self.exits:
            self.exits[key] = Block(EXIT, self.chart.machine.state(to) if to else text, where, to=to, stays=where is None)
        return self.exits[key]


# ------------------------------------------------------------------ where the blocks go

GAP, ROW, TRACK, STUB = 26, 26, 9, 12


class _Knee:
    """Where a line passes a row of blocks."""
    kind, h, x, y = "knee", 0, 0.0, 0.0

    def __init__(self, w):
        self.w = w


@dataclass
class Placed:
    """The blocks of one state with places from (0, 0) on, and the lines between them."""
    blocks: list
    lines: list                                  # [(block, number of the way out, [(x, y)])]
    width: float = 0
    height: float = 0


def arrange(start):
    """Place the blocks below each other; `w` and `h` of each have to be set."""
    blocks = start.all()
    level = dict.fromkeys(blocks, 0)
    for b in blocks:
        for _, _, n in b.outs:
            level[n] = max(level[n], level[b] + 1)
    rows = [[] for _ in range(max(level.values()) + 1)]
    links, down, up = [], {}, {}                 # (block, way, [nodes on the way])
    for b in blocks:
        rows[level[b]].append(b)
    for b in blocks:
        for i, (_, label, n) in enumerate(b.outs):
            way = [b]
            for r in range(level[b] + 1, level[n]):
                knee = _Knee(12 * min(len(label), 24) if r == level[b] + 1 and len(b.outs) > 2 else 8)
                rows[r].append(knee)
                way.append(knee)
            way.append(n)
            links.append((b, i, way))
            for p, q in zip(way, way[1:]):
                down.setdefault(p, []).append(q)
                up.setdefault(q, []).append(p)
    _order(rows, up, down)
    _spread(rows, up, down)
    ports = _ports(links)
    for b, i, way in links:                      # without small steps
        for p, n in zip(way, way[1:]):
            x = ports[b, i][0] if p is b else p.x
            if n.kind == "knee" and abs(n.x - x) < 10:
                n.x = x
    y, lines = 0.0, {id(link): [] for link in links}
    for r, row in enumerate(rows):
        for n in row:
            n.y = y
        bottom = y + max(n.h for n in row)
        steps = []                               # the lines to the next row
        for link in links:
            b, i, way = link
            at = r - level[b]
            if 0 <= at < len(way) - 1:
                x0, y0 = ports[b, i] if at == 0 else (way[at].x, 0)
                n = way[at + 1]
                x1 = x0 if n.kind != "knee" and abs(n.x - x0) < min(10, n.w / 4) and n.kind != TEST else n.x
                steps.append((x0, way[at].y + y0, x1, n, link, b if at == 0 else None))
        tracks = _tracks(steps)
        y = bottom + ROW + TRACK * max(tracks.values(), default=0) + (STUB if any(s[5] and s[5].kind == TEST for s in steps)
                                                                      else 0)
        for n, (x0, y0, x1, _, link, _) in enumerate(steps):
            points = lines[id(link)]
            points.append((x0, y0))
            if abs(x0 - x1) > 0.5:
                height = y - 14 - TRACK * tracks[n]
                points += [(x0, height), (x1, height)]
            points.append((x1, y))
    left = min(min(n.x - n.w / 2 for row in rows for n in row), 0)
    for row in rows:
        for n in row:
            n.x -= left
    placed = Placed(blocks, [(b, i, [(x - left, q) for x, q in lines[id(link)]]) for link in links for b, i, _ in [link]])
    placed.width = max(n.x + n.w / 2 for row in rows for n in row)
    placed.height = max(b.y + b.h for b in blocks)
    return placed


def _order(rows, up, down):
    """Sort the rows so that few lines cross."""
    for turn in range(6):
        for r in range(1, len(rows)) if turn % 2 == 0 else range(len(rows) - 2, -1, -1):
            beside = rows[r - 1] if turn % 2 == 0 else rows[r + 1]
            at = {n: i for i, n in enumerate(beside)}
            near = up if turn % 2 == 0 else down
            now = {n: i for i, n in enumerate(rows[r])}

            def middle(n):
                found = [at[q] + 0.1 * k for q in near.get(n, ()) for k in [_way_no(q, n) if turn % 2 == 0 else 0]]
                return sum(found) / len(found) if found else now[n]
            rows[r].sort(key=middle)


def _way_no(b, n):
    """Which way out of a block leads to another, to keep them in the order of the code."""
    return next((i for i, o in enumerate(getattr(b, "outs", ())) if o[2] is n), 0)


def _spread(rows, up, down):
    """Give the blocks of each row an x near those that they are connected to."""
    for row in rows:
        x = 0
        for n in row:
            n.x = x + n.w / 2
            x += n.w + GAP
    for turn in range(12):
        near = up if turn % 2 == 0 else down
        for row in rows if turn % 2 == 0 else reversed(rows):
            wish = [sum(q.x for q in near[n]) / len(near[n]) if near.get(n) else n.x for n in row]
            groups = []                          # [sum of wishes, count, width]: what touches moves together
            offset = 0
            offsets = []
            for i, n in enumerate(row):
                offset += (row[i - 1].w + n.w) / 2 + GAP if i else 0
                offsets.append(offset)
                groups.append([wish[i] - offset, 1])
                while len(groups) > 1 and groups[-2][0] / groups[-2][1] > groups[-1][0] / groups[-1][1]:
                    last = groups.pop()
                    groups[-1][0] += last[0]
                    groups[-1][1] += last[1]
            i = 0
            for total, count in groups:
                for _ in range(count):
                    row[i].x = total / count + offsets[i]
                    i += 1


def _ports(links):
    """{(block, way)}: (x, y from its top) where the line starts."""
    outs, ports = {}, {}
    for b, i, way in links:
        outs.setdefault(b, []).append((way[1].x, i))
    for b, found in outs.items():
        found.sort()
        half = b.w / 2
        if b.kind != TEST:
            places = [0] * len(found)
        elif len(found) == 2:
            places = [-half, half]
            for k in (0, 1):
                if abs(found[k][0] - b.x) < half * 0.5 and (found[1 - k][0] - b.x) * (-1 if k else 1) > half * 0.5:
                    places[k] = 0
        else:
            places = [half * (2 * k / (len(found) - 1) - 1) for k in range(len(found))]
        for (_, i), p in zip(found, places):
            ports[b, i] = b.x + p, (b.h / 2 * (2 - abs(p) / half) if b.kind == TEST else b.h)
    return ports


def _tracks(steps):
    """A height for the level part of each line, so that lines to different blocks do not run over each other."""
    used, tracks = [], {}
    for n in sorted(range(len(steps)), key=lambda n: abs(steps[n][0] - steps[n][2])):
        a, b = sorted((steps[n][0], steps[n][2]))
        if b - a <= 0.5:
            tracks[n] = 0
            continue
        t = 0
        while any(u == t and target is not steps[n][3] and a - 6 < d and c < b + 6 for u, c, d, target in used):
            t += 1
        used.append((t, a, b, steps[n][3]))
        tracks[n] = t
    return tracks


def columns(sizes, gap=46, shape=1.6):
    """Places for the charts of the states, in columns; `sizes`: [(width, height)]."""
    if not sizes:
        return []
    area = sum((w + gap) * (h + gap) for w, h in sizes)
    limit = max(max(h for _, h in sizes), math.sqrt(area / shape))
    places, x, y, wide = [], 0, 0, 0
    for w, h in sizes:
        if y and y + h > limit:
            x, y, wide = x + wide + gap, 0, 0
        places.append((x, y))
        y, wide = y + h + gap, max(wide, w)
    return places

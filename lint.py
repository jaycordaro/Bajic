"""Finds mistakes in the structure of a design: signals without a driver or with two, latches, loops, ...

    lint = Lint(design, tracer)
    lint.findings                        # list of Finding, the ones to look at first

slang tells which bits are driven, which conversions lose bits and where always_comb makes a latch. The
rest is found here. For loops, the code of all instances is read into one graph as in clocks.py, but in
the order in which it runs, so that a variable that is used several times in one block is not a loop.

Identical instances give one finding. No Qt in here.
"""
import re
from collections import deque
from dataclasses import dataclass, field

import pyslang
from pyslang import analysis, ast

import clocks
from clocks import _Block, _Dep, _Write
from model import K, X, Module, _flatten, _members
from tracing import _IN, _OUT, _SELECTS, Hit, _key, _overlap, _owner, _select_name, _size

S = ast.StatementKind
D = pyslang.Diags

BAD, CHECK, NOTE = "bad", "check", "note"
_ORDER = [BAD, CHECK, NOTE]
UNDRIVEN, MULTI, LOOP, LATCH, OPEN, WIDTH, UNDECLARED, STYLE, OTHERS, UNUSED = \
    RULES = [
    "Never driven", "Several drivers", "Combinational loops", "Latches", "Inputs left open", "Widths that differ",
    "Not declared", "= and <= mixed up", "Other warnings of Verilator", "Never read"]
MAX_NODES = 300_000          # of the graph in which loops are looked for
MAX_CASE = 12                # bits of a case expression whose values are counted
_MEANT = re.compile(r"unused", re.I)
_QUOTED = re.compile(r"'([^']+)'")

# What Verilator calls the same things; a warning belongs to the first rule if nothing was found here.
_CODES = {"UNDRIVEN": (UNDRIVEN, UNDECLARED), "MULTIDRIVEN": (MULTI,), "UNOPTFLAT": (LOOP,), "LATCH": (LATCH,),
          "PINMISSING": (OPEN,), "WIDTHTRUNC": (WIDTH,), "WIDTHEXPAND": (WIDTH,), "WIDTHXZEXPAND": (WIDTH,),
          "WIDTH": (WIDTH,), "IMPLICIT": (UNDECLARED,), "BLKSEQ": (STYLE,), "COMBDLY": (STYLE,),
          "BLKANDNBLK": (STYLE,), "UNUSEDSIGNAL": (UNUSED, UNDRIVEN), "UNUSED": (UNUSED, UNDRIVEN)}
_MINOR = {"UNUSEDSIGNAL", "UNUSED", "UNUSEDPARAM", "UNUSEDGENVAR", "UNUSEDLOOP", "DECLFILENAME", "GENUNNAMED",
          "PINCONNECTEMPTY", "PINNOCONNECT", "TIMESCALEMOD", "IMPORTSTAR", "EOFNEWLINE", "INCABSPATH", "DEFPARAM"}


@dataclass(eq=False)
class Finding:
    rule: str                # one of RULES
    status: str              # BAD, CHECK or NOTE
    what: str                # in short: "never driven", "9 bits into 4"
    name: str                # the signal or port, as its module calls it; "" for an expression
    hit: Hit                 # the code to look at
    why: str                 # what it means
    paths: list = field(default_factory=list)    # of the instances it is in
    signals: list = field(default_factory=list)  # full paths of the signals it is about
    boxes: list = field(default_factory=list)    # paths of the instances with the port it is about
    by_us: bool = True       # whether it was found here
    verilator: list = field(default_factory=list)    # codes of the warnings of Verilator that say the same


# ------------------------------------------------------------------ code in the order in which it runs

def _mask(bits):
    return (1 << bits[1] + 1) - (1 << bits[0])


def _runs(mask):
    """(lowest, highest) of each group of ones."""
    at = 0
    while mask:
        skip = (mask & -mask).bit_length() - 1
        mask >>= skip
        size = (~mask & mask + 1).bit_length() - 1
        yield at + skip, at + skip + size - 1
        at += skip + size
        mask >>= size


@dataclass(slots=True)
class _Now:
    """What a variable holds at one point of a run."""
    symbol: object
    parts: tuple             # of (_Dep): what its bits were computed from, before the run
    sure: int                # mask of the bits that are written on every path to here
    maybe: int               # and on some
    loc: object              # of a write that is not made on every path, if there is one


class _Reader(clocks._Reader):
    """Reads a module body; within a procedure of logic, a variable stands for what was written to it."""

    def _fresh(self):
        super()._fresh()
        self.now, self.exact = None, True        # key -> _Now, in a procedure of logic

    def _instance(self, s):
        for c in s.portConnections:
            if c.port.kind == K.Port and c.port.direction not in (_IN, _OUT) and c.port.internalSymbol:
                self.graph.both_ways.add(_key(c.port.internalSymbol))
        super()._instance(s)

    def _procedure(self, s):
        self.node = s
        super()._procedure(s)
        now, block = self.now, self.block
        self.now = None
        if now is None or block.word == "always_latch":
            return
        for key, v in now.items():
            if v.symbol.parentScope.isProceduralContext:
                continue
            for d in v.parts:
                self.graph.add(_Write(key, v.symbol, d.to, [d], block, v.loc))
            missing = v.maybe & ~v.sure
            if missing and block.word == "always" and v.symbol.type.canonicalType.isIntegral:
                self.graph.latches.append((self.module, s, v.symbol, missing, v.loc))

    def _run(self, s):
        if self.block.kind == "logic" and self.now is None:
            self.now = {}
        if s.kind == S.Case and self.now is not None and s.defaultCase is None and self._full(s):
            reads = self._reads(s.expr)
            reads += [r for item in s.items for e in item.expressions for r in self._reads(e)]
            self._under(reads, *(i.stmt for i in s.items))
            return
        super()._run(s)

    def _full(self, s):
        """Whether the items of a case name all values."""
        e, values = s.expr, set()
        while e.kind == X.Conversion and not e.type.isSigned:    # made as wide as the items
            e = e.operand
        type_ = e.type.canonicalType
        if not type_.isIntegral or type_.bitWidth > MAX_CASE:
            return False
        for item in s.items:
            values |= {self._constant(e) for e in item.expressions}
        return len(values & set(range(1 << type_.bitWidth))) == 1 << type_.bitWidth

    def _under(self, reads, *statements):
        if self.now is None:
            super()._under(reads, *statements)
            return
        self.path.append(reads)
        before, after = self.now, []
        for s in statements:
            self.now = dict(before)
            if s is not None:
                self._run(s)
            after.append(self.now)
        self.now = _merge(before, after)
        self.path.pop()

    def _deps(self, e, to, exact=True):
        found = super()._deps(e, to, exact)
        if not self.now:
            return found
        out = {}
        for d in found:
            v = self.now.get(d.key)
            if v is None:
                out[d.key, d.bits, d.to] = d
                continue
            for p in v.parts:
                p = p.only(d.bits)
                if p is None:
                    continue
                shift = d.to[0] - d.bits[0]
                to_ = (p.to[0] + shift, p.to[1] + shift) if d.exact else d.to
                out.setdefault((p.key, p.bits, to_),
                               _Dep(p.key, p.symbol, p.bits, to_, d.exact and p.exact))
            for bits in _runs(_mask(d.bits) & ~v.sure) if d.bits[1] < 1 << 16 else ():
                shift = d.to[0] - d.bits[0]      # as it was before this run
                to_ = (bits[0] + shift, bits[1] + shift) if d.exact else d.to
                out[d.key, bits, to_] = _Dep(d.key, d.symbol, bits, to_, d.exact)
        return list(out.values())

    def _target(self, e, deps, to, value, temporary, loc):
        if e.kind in _SELECTS and (part := self._select(e)):
            self.exact = part[2]
        super()._target(e, deps, to, value, temporary, loc)
        self.exact = True

    def _assign(self, e):
        if e.kind == X.Assignment and self.block.word.startswith("always"):
            wrong = e.isNonBlocking if self.block.kind == "logic" else not e.isNonBlocking
            if wrong and self.block.word != "always_latch":
                self.graph.styles.append((self.module, self.node, self.block.kind, e, self._written(e.left)))
        super()._assign(e)

    def _written(self, e):
        if e.kind == X.Concatenation:
            return [s for o in e.operands for s in self._written(o)]
        if e.kind == X.Conversion:
            return self._written(e.operand)
        part = self._select(e) if e.kind in _SELECTS else None
        return [part[0]] if part else []

    def _write(self, symbol, bits, deps, loc, value=None, temporary=False):
        if self.now is None or symbol.kind not in clocks._SIGNALS:
            if self.block.kind == "logic":       # an assign, a port or a gate
                super()._write(symbol, bits, deps, loc, value, temporary)
            return
        key, old = _key(symbol), self.now.get(_key(symbol))
        new = [_Dep(d.key, d.symbol, d.bits, d.to, d.exact) for d in deps]
        new += [_Dep(d.key, d.symbol, d.bits, bits, False) for level in self.path for d in level]
        new = list({(d.key, d.bits, d.to): d for d in new}.values())
        mask = _mask(bits) if bits[1] < 1 << 16 else 0
        sure = mask if self.exact else 0
        if old is None:
            self.now[key] = _Now(symbol, tuple(new), sure, mask, loc)
            return
        kept = []
        for d in old.parts:
            if not sure or not _overlap(d.to, bits):
                kept.append(d)
            else:
                kept += [p for p in (d.only((0, bits[0] - 1)) if bits[0] else None,
                                     d.only((bits[1] + 1, float("inf")))) if p]
        self.now[key] = _Now(symbol, tuple(kept + new), old.sure | sure, old.maybe | mask,
                             loc if mask & ~old.sure else old.loc)


def _merge(before, after):
    """What the variables hold after one of several branches."""
    if len(after) == 1:
        # The body of a loop or a function: it is taken to run.
        return after[0]
    out = {}
    for key in dict.fromkeys(k for a in after for k in a):
        there = [a.get(key) for a in after]
        first = next(v for v in there if v)
        if all(v is first for v in there):
            out[key] = first
            continue
        parts, sure, maybe = {}, -1, 0
        for v in there:
            sure &= v.sure if v else 0
            if v:
                maybe |= v.maybe
                parts.update({(d.key, d.bits, d.to): d for d in v.parts})
        at = next((v for v in there if v and v.maybe & ~sure), first)        # a write that can be missing
        out[key] = _Now(first.symbol, tuple(parts.values()), sure, maybe, at.loc)
    return out


class _Graph:
    """The logic of the whole design, for clocks._Reader to fill."""

    def __init__(self, design, benches):
        self.design, self.writes, self.indexed, self.boxes, self.keep = design, {}, set(), {}, []
        self.latches, self.styles = [], []
        self.incomplete = False
        self.both_ways = set()                   # keys of inout ports, where a value is not followed
        waiting = deque(t.symbol for t in design.tops)
        while waiting:
            module = Module(design, waiting.popleft())
            waiting.extend(_Reader(module, self).children)

    def add(self, write):
        if write.block.kind == "logic":
            self.writes.setdefault(write.key, []).append(write)

    def _next(self, node):
        """[(node, certain, _Write)] that some bits are computed from."""
        found = {}
        for w in self.writes.get(node[0], ()):
            both = _overlap(w.bits, node[1])
            for d in w.deps if both else ():
                part = d.only(both)
                if part and part.key in self.writes and part.key not in self.both_ways and not _in_struct(part.symbol):
                    to = (part.key, part.bits)
                    certain = part.exact or d.to[0] == d.to[1]
                    if to not in found or certain and not found[to][0]:
                        found[to] = certain, w
        return [(n, *how) for n, how in found.items()]

    def loops(self):
        """Lists of (node, certain, _Write), one for each group of signals that depend on each other."""
        index, low, on, stack, after, found = {}, {}, set(), [], {}, []
        for key, writes in self.writes.items():
            for bits in dict.fromkeys(w.bits for w in writes):
                if (key, bits) in index or _in_struct(writes[0].symbol):
                    continue
                walk = [((key, bits), None)]
                while walk:                      # Tarjan's algorithm, without recursion
                    node, rest = walk.pop()
                    if rest is None:
                        if len(index) > MAX_NODES:
                            self.incomplete = True
                            return found
                        index[node] = low[node] = len(index)
                        stack.append(node)
                        on.add(node)
                        after[node] = self._next(node)
                        rest = iter(after[node])
                    for n, _, _ in rest:
                        if n not in index:
                            walk += [(node, rest), (n, None)]
                            break
                        if n in on:
                            low[node] = min(low[node], index[n])
                    else:
                        if walk:
                            parent = walk[-1][0]
                            low[parent] = min(low[parent], low[node])
                        if low[node] == index[node]:
                            group = set()
                            while node not in group:
                                group.add(stack.pop())
                            on -= group
                            if len(group) > 1 or any(n == node for n, _, _ in after[node]):
                                found.append(_shortest(group, after))
        return found


def _in_struct(symbol):
    """Fields of an unpacked struct are not told apart, so it cannot be said what depends on what."""
    type_ = symbol.type.canonicalType
    while type_.isUnpackedArray and type_.arrayElementType is not None:
        type_ = type_.arrayElementType.canonicalType
    return not type_.isIntegral


def _shortest(group, after):
    """A shortest way round in a group of nodes; one that is certain, if there is any."""
    best = None
    for certain in (True, False):
        for start in sorted(group, key=lambda n: (n[0], n[1]))[:200]:
            came, queue = {}, deque([start])
            while queue and start not in came:
                node = queue.popleft()
                for n, sure, w in after[node]:
                    if n in group and n not in came and (sure or not certain):
                        came[n] = node, sure, w
                        queue.append(n)
            if start in came:
                way, node = [], start
                while not way or node != start:
                    before, sure, w = came[node]
                    way.append((before, sure, w))
                    node = before
                if best is None or len(way) < len(best):
                    best = way[::-1]
        if best:
            return best
    return best


# ------------------------------------------------------------------ the checks

class Lint:
    def __init__(self, design, tracer):
        self.design, self.tracer = design, tracer
        self.findings, self._known = [], {}
        self.skipped = [t.path for t in design.tops if not list(t.symbol.body.portList)]     # testbenches
        compilation = design._compilation
        diagnostics = list(compilation.getAllDiagnostics())
        options = analysis.AnalysisOptions()
        self._manager = analysis.AnalysisManager(options)
        self._manager.analyze(compilation)
        # Where the source has errors, slang leaves code out: what is missing there says nothing.
        self.broken = {self._module_of(d.symbol).module for d in diagnostics
                       if d.isError() and d.code != D.UnknownModule and self._module_of(d.symbol)}
        self._groups()
        for modules in self.groups.values():
            if modules[0].path not in self.skipped:
                self._signals(modules)
                self._instances(modules)
        for module in self.interfaces:
            self._interface(module)
        for d in diagnostics:
            self._reported(d)
        for d in self._manager.getDiagnostics():
            if d.code == D.InferredLatch:
                self._latch(self._module_of(d.symbol), d.args[0], d.location, "always_comb")
        graph = _Graph(design, self.skipped)
        self._latches(graph)
        self._styles(graph)
        self._loops(graph)
        self.incomplete = graph.incomplete       # whether loops can be missing
        self.verilator = None                    # number of its warnings, once add_reports() was called
        self._index()

    def _index(self):
        """Sort the findings, and file them for the diagram."""
        self.findings.sort(key=lambda f: (_ORDER.index(f.status), RULES.index(f.rule), f.hit.where, f.name))
        self._own, self._below, self._at, self._signal = {}, {}, {}, {}      # path -> findings, sorted
        for f in self.findings:
            for path in f.paths:
                if not f.boxes:
                    self._own.setdefault(path, []).append(f)
                while path:                      # the module, and all that hold it
                    there = self._below.setdefault(path, [])
                    if not there or there[-1] is not f:
                        there.append(f)
                    path = path.rpartition(".")[0]
            for path in f.boxes:
                self._at.setdefault(path, []).append(f)
            for path in f.signals:
                self._signal.setdefault(path, []).append(f)

    # ---- what Verilator reports
    def add_reports(self, reports):
        """Add the warnings of Verilator (verilator_link.Report). What was found here too gets its name."""
        places = [(m[0], *m[0].source()) for m in self.groups.values()] \
            + [(m, *m.source()) for m in self.interfaces]
        known = {}                               # (code, file, line, text) -> Finding
        count = 0
        for r in reports:
            module = next((m for m, file, first, last in places
                           if file == r.where[0] and first <= r.where[1] <= last), None)
            if r.instance and module and r.instance in self.same:
                named = self.same[r.instance][0]             # not so for a signal of an interface
                module = named if named.module == module.module else module
            if module is not None and module.path in self.skipped and not r.error:
                continue
            count += 1
            names = _QUOTED.findall(r.text)
            same = next((f for f in self.findings if _same(f, r, names)), None)
            if same is not None:
                if r.code not in same.verilator:
                    same.verilator.append(r.code)
                continue
            key = r.code, r.where, r.text
            f = known.get(key)
            if f is None:
                rule = _CODES.get(r.code, (OTHERS,))[0]
                status = BAD if r.error and r.code != "UNSUPPORTED" or rule in (UNDRIVEN, MULTI) and not r.error \
                    else NOTE if r.code in _MINOR else CHECK
                name = names[0] if names and rule != OTHERS else ""
                if module and name.startswith(module.path + "."):
                    name = name[len(module.path) + 1:]
                hit = Hit(module, "verilator", module.path if module else "", r.where, self.tracer._line(r.where))
                f = known[key] = Finding(rule, status, r.text, name, hit, r.text, by_us=False,
                                         verilator=[r.code or "error"])
                self.findings.append(f)
            for m in self.same[module.path] if module else ():
                if m.path not in f.paths:
                    f.paths.append(m.path)
                    if f.name:
                        f.signals.append(f"{m.path}.{f.name}")
        self.verilator = count
        self._index()

    # ---- the instances
    def _groups(self):
        """Instances with the same contents, as slang groups them, and the interfaces.

        slang looks at one of them only, which comes first here. Below the others it does not say what
        is the same as what, so each instance also has a twin: the one at its place in the first."""
        self.groups, self.interfaces, self.same = {}, [], {}
        inside = {}                              # path of an instance -> {path below it: instance}

        def children(s):
            path = s.hierarchicalPath
            if path not in inside:
                inside[path] = {i.hierarchicalPath[len(path):]: i for m in _members(s.body)
                                for i in ([m] if m.kind == K.Instance else _flatten(m)
                                          if m.kind == K.InstanceArray else ()) if i.kind == K.Instance}
            return inside[path]
        waiting = deque((t.symbol, t.symbol) for t in self.design.tops)
        while waiting:
            s, twin = waiting.popleft()
            module = Module(self.design, s)
            if s.isInterface:
                self.interfaces.append(module)
                self.same[module.path] = [module]
            else:
                if twin.canonicalBody is not None:
                    twin = twin.canonicalBody.parentInstance
                self.same[module.path] = self.groups.setdefault(twin.hierarchicalPath, [])
                self.same[module.path].append(module)
            first = children(twin)
            waiting.extend((i, first.get(path, i)) for path, i in children(s).items())
        for path, modules in self.groups.items():
            modules.sort(key=lambda m: m.path != path)

    def _module_of(self, symbol):
        if symbol is None:
            return None
        if symbol.kind == K.InstanceBody:
            instance = symbol.parentInstance
        elif symbol.kind == K.Instance:
            instance = symbol
        else:
            instance = _owner(symbol)
        return Module(self.design, instance) if instance is not None else None

    def _add(self, rule, status, what, name, module, kind, loc, why, box="", everywhere=True):
        """`name`: a signal of the module; `box`: the name of an instance in it."""
        if module is None or module.path in self.skipped:
            return None
        where = self.design.locate(loc)
        key = rule, what, name, where, box
        f = self._known.get(key)
        if f is None:
            hit = Hit(module, kind, f"{module.path}.{name}" if name else module.path, where,
                      self.tracer._line(where))
            f = self._known[key] = Finding(rule, status, what, name, hit, why)
            self.findings.append(f)
        for m in self.same[module.path] if everywhere else [module]:
            if m.path not in f.paths:
                f.paths.append(m.path)
                if name and not box:
                    f.signals.append(f"{m.path}.{name}")
                if box:
                    f.boxes.append(f"{m.path}.{box}")
        return f

    # ---- drivers and loads
    def _signals(self, modules):
        module = modules[0]
        body, broken = self.tracer._body(module), module.module in self.broken
        outputs = {k for k, p in body.ports.items() if p.direction != _IN}
        for s in _members(module.symbol.body):
            if s.kind not in (K.Net, K.Variable) or not _size(s.type) < 1 << 20:
                continue
            key, whole = _key(s), _mask((0, _size(s.type) - 1))
            drivers = self._manager.getDrivers(s)
            links = body.by_signal.get(key, ())
            driven, read, undirected = 0, 0, 0
            for d in drivers:
                driven |= _mask(d.bounds)
            if s.initializer is not None:
                driven = whole
            for c, p in links:
                if c.dir is None:                # an instance without source: it may do both
                    undirected |= _mask(p.bits)
                elif c.dir != _OUT:
                    read |= _mask(p.bits)
            for u in body.uses.get(key, ()):
                if not u.write:
                    read |= _mask(u.bits) if u.bits[1] < float("inf") else whole
            driven, read = driven | undirected, read | undirected
            port = body.ports.get(key)
            if not broken and not getattr(s, "isImplicit", False):       # that says it already
                self._gaps(module, s, port, whole, driven & whole, whole if key in outputs else read & whole)
            self._several(module, s, port, drivers)

    def _gaps(self, module, s, port, whole, driven, read):
        path = s.hierarchicalPath
        name = path[len(module.path) + 1:]
        out = port is not None and port.direction != _IN
        type_ = s.type.canonicalType
        supply = s.kind == K.Net and s.netType.name.startswith("supply")
        if read & ~driven and not (port and port.direction == _IN) and not supply and (
                port is None or port.direction == _OUT):
            some = driven & read
            missing = read & ~driven
            bits = self._bits(s, missing, whole)
            if type_.isIntegral or not some:     # not the words of a memory
                kind = "output" if out else "signal"
                self._add(UNDRIVEN, BAD, f"{kind} never driven" if not bits else f"bits {bits} never driven",
                          name, module, "declaration", s.location,
                          "Nothing gives it a value, so it is X in simulation, or Z if it is a wire, and synthesis "
                          "may choose any value." + (" The other bits are driven." if bits else ""))
        elif not read and not driven and port is None:
            if not _MEANT.search(name):
                self._add(UNUSED, NOTE, "never used", name, module, "declaration", s.location,
                          "It is declared, but nothing drives or reads it.")
            return
        idle = whole & ~read
        if idle and not out and not _MEANT.search(name):
            bits = self._bits(s, idle, whole)
            if bits and not type_.isIntegral:
                return
            kind = "input" if port else "signal"
            self._add(UNUSED, NOTE, f"{kind} never read" if not bits else f"bits {bits} never read", name, module,
                      "declaration", s.location,
                      "Nothing in the module uses it" + (". Synthesis removes what only computes it." if not port else
                                                         ", so what is connected to it does not matter.")
                      if not bits else "Nothing in the module uses these bits; the others are used.")

    @staticmethod
    def _bits(s, mask, whole):
        """"7:4, 1" as the signal numbers them, or "" for all."""
        if mask == whole:
            return ""
        path, found = s.hierarchicalPath, []
        runs = list(_runs(mask))
        for bits in reversed(runs[-4:]):
            text = _select_name(s, bits)[len(path):]
            found.append(text[1:-1] if text.count("[") == 1 else text)
        return ", ".join(found) + (", …" if len(runs) > 4 else "")

    def _several(self, module, s, port, drivers):
        """Drivers that can fight. Those that let go of the signal, or a testbench, are meant."""
        real = []
        for d in drivers:
            at = d.containingSymbol
            if d.isInputPort or d.source.name in ("Initial", "Final"):
                continue
            if at.kind in (K.Instance, K.InstanceBody) and not d.isUnidirectionalPort or _lets_go(at):
                return
            real.append(d)
        if s.kind == K.Net and s.netType.name not in ("wire", "tri", "uwire", "logic"):
            return
        real.sort(key=lambda d: self.design.locate(d.sourceRange.start))
        for i, a in enumerate(real):
            for b in real[i + 1:]:
                both = _overlap(a.bounds, b.bounds)
                if both and (a.containingSymbol.location != b.containingSymbol.location
                             or a.containingSymbol.kind == K.Instance
                             and a.containingSymbol != b.containingSymbol):
                    name = s.hierarchicalPath[len(module.path) + 1:]
                    bits = self._bits(s, _mask(both), _mask((0, _size(s.type) - 1)))
                    first = self.design.locate(a.sourceRange.start)
                    line = f"line {first[1]} of {first[0].rpartition('/')[2]}"
                    if s.type.canonicalType.isUnpackedArray and all(
                            d.containingSymbol.kind == K.ProceduralBlock for d in (a, b)):
                        self._add(MULTI, CHECK, "two write ports", name, module, "second port", b.sourceRange.start,
                                  f"The memory is also written in {line}. Some tools make a memory with two write "
                                  "ports from this, others report an error; always_ff does not allow it.")
                        return
                    self._add(MULTI, BAD, f"bits {bits} driven twice" if bits else "driven twice", name, module,
                              "second driver", b.sourceRange.start,
                              f"It is also driven in {line}. If the two differ, "
                              "the result is X in simulation and a short circuit or an error in synthesis.")
                    return

    def _interface(self, module):
        """An interface is used by the modules it is given to, so all of them are looked at."""
        bodies = self.tracer._users(module)
        if any(b.module.module in self.broken for b in bodies) or not bodies:
            return
        if any(b.module.path in self.skipped for b in bodies):
            return                               # a testbench can use it in ways not seen here
        inputs = {k for k, p in self.tracer._body(module).ports.items() if p.direction != _OUT}
        for s in _members(module.symbol.body):
            if s.kind not in (K.Net, K.Variable):
                continue
            key, name = _key(s), s.hierarchicalPath[len(module.path) + 1:]
            uses = [u for b in bodies for u in b.uses.get(key, ())]
            links = [c for b in bodies for c, _ in b.by_signal.get(key, ())]
            driven = key in inputs or s.initializer is not None or any(u.write for u in uses) \
                or any(c.dir != _IN for c in links)
            read = any(not u.write for u in uses) or any(c.dir != _OUT for c in links)
            if read and not driven:
                self._add(UNDRIVEN, BAD, "signal never driven", name, module, "declaration", s.location,
                          "None of the modules that share the interface gives it a value.", everywhere=False)
            elif not read and key not in inputs and not _MEANT.search(name):
                self._add(UNUSED, NOTE, "signal never read" if driven else "never used", name, module, "declaration",
                          s.location, "None of the modules that share the interface reads it.", everywhere=False)

    # ---- instances
    def _instances(self, modules):
        module = modules[0]
        for s in _members(module.symbol.body):
            for i in [s] if s.kind == K.Instance else _flatten(s) if s.kind == K.InstanceArray else ():
                if i.kind != K.Instance:
                    continue
                box = i.hierarchicalPath[len(module.path) + 1:]
                for c in i.portConnections:
                    if c.port.kind != K.Port or c.port.direction != _IN or c.expression is not None:
                        continue
                    self._add(OPEN, CHECK, f"input {c.port.name} left open", "", module, "instance", i.location,
                              f"Nothing is connected to the input {c.port.name} of {i.definition.name}, so it is Z "
                              "in simulation, which its logic reads as X.", box)

    # ---- what slang reports
    def _reported(self, d):
        if d.code not in (D.WidthTruncate, D.PortWidthTruncate, D.PortWidthExpand, D.ImplicitNet):
            return
        module = self._module_of(d.symbol)
        if module is None:
            return
        if d.code == D.ImplicitNet:
            self._add(UNDECLARED, CHECK, "not declared", d.args[0], module, "used", d.location,
                      "A name without a declaration becomes a wire of one bit. If it is a typing mistake, nothing "
                      "else is connected to it. `default_nettype none makes this an error.")
            return
        a, b = d.args[:2]
        if d.code == D.WidthTruncate:
            self._add(WIDTH, CHECK, f"{a} bits into {b}", "", module, "expression", d.location,
                      f"The upper {a - b} bit{'s' * (a - b != 1)} of the value are lost.")
            return
        box, out = self._connection(module, d.location)
        side = "The output drives" if out else "The port gets"
        if d.code == D.PortWidthTruncate:
            why = f"{side} only the lower {b} bits; the upper {a - b} are lost."
        else:
            why = f"{side} {a} bits; the upper {b - a} are filled with zeros or copies of the sign."
        self._add(WIDTH, CHECK, f"{a} bits connected to {b}", "", module, "port connection", d.location, why, box)

    def _connection(self, module, loc):
        """(name of the instance, whether it is an output) for a place in a port connection."""
        for s in _members(module.symbol.body):
            for i in [s] if s.kind == K.Instance else _flatten(s) if s.kind == K.InstanceArray else ():
                for c in i.portConnections if i.kind == K.Instance else ():
                    e = c.expression if c.port.kind == K.Port else None
                    if e is None:
                        continue
                    r = (e.left if e.kind == X.Assignment else e).sourceRange
                    if r.start.buffer == loc.buffer and r.start.offset <= loc.offset <= r.end.offset:
                        return i.hierarchicalPath[len(module.path) + 1:], c.port.direction == _OUT
        return "", False

    # ---- procedures
    def _latch(self, module, name, loc, word, bits=""):
        what = f"bits {bits} become latches" if bits else "becomes a latch"
        self._add(LATCH, BAD if word == "always_comb" else CHECK, what, name, module, word, loc,
                  "It is not assigned on every path through the block, so it keeps its old value there. Give it a "
                  "value at the top of the block, or in the missing else or default." +
                  ("" if word == "always_comb" else " If the latch is wanted, always_latch says so."))

    def _latches(self, graph):
        for module, node, symbol, missing, loc in graph.latches:
            if module is None or not self._outside(module, node, symbol):
                continue
            whole = _mask((0, _size(symbol.type) - 1))
            self._latch(module, symbol.hierarchicalPath[len(module.path) + 1:], loc, "always",
                        self._bits(symbol, missing, whole))

    def _outside(self, module, node, symbol):
        """Whether anything but a procedure itself reads a signal that it writes."""
        body, key = self.tracer._body(module), _key(symbol)
        return symbol.hierarchicalPath.rpartition(".")[0] != module.path and _owner(symbol) != module.symbol \
            or key in body.ports or any(c.dir != _OUT for c, _ in body.by_signal.get(key, ())) \
            or any(not u.write and u.node.location != node.location for u in body.uses.get(key, ()))

    def _styles(self, graph):
        for module, node, kind, e, symbols in graph.styles:
            shown = [s for s in symbols if not s.parentScope.isProceduralContext
                     and self._outside(module, node, s)]
            if not shown:
                continue
            name = shown[0].hierarchicalPath
            name = name[len(module.path) + 1:] if name.startswith(module.path + ".") else ""
            if kind == "clocked":
                self._add(STYLE, CHECK, "= for a register", name, module, "always_ff", e.sourceRange.start,
                          "Other code that runs on the same clock edge may see the old or the new value, depending on "
                          "the simulator. Use <= for registers.")
            else:
                self._add(STYLE, CHECK, "<= for logic", name, module, "always_comb", e.sourceRange.start,
                          "The value changes only after the block has run, so simulation can differ from the "
                          "synthesized logic. Use = in combinational blocks.")

    # ---- loops
    def _loops(self, graph):
        for way in graph.loops():
            symbols = {}
            for (key, bits), _, _ in way:
                symbol = graph.writes[key][0].symbol
                symbols.setdefault(key, (symbol, bits))
            certain = len(way) == 1 or all(sure for _, sure, _ in way)
            write = way[0][2]
            module = write.block.module
            if any(w.block.module.path in self.skipped for _, _, w in way):
                continue
            first = way[0][0][0]
            name = symbols[first][0].hierarchicalPath
            inside = name.startswith(module.path + ".")
            names = [_select_name(s, b) for s, b in symbols.values()]
            chain = " ← ".join(names[:8] + ["…"] * (len(names) > 8) + names[:1])
            n = len(symbols)
            f = self._add(LOOP, BAD if certain else CHECK,
                          ("depends on itself" if n == 1 else f"loop through {n} signals")
                          + ("" if certain else ", perhaps"),
                          name[len(module.path) + 1:] if inside else name, module, write.block.word, write.loc,
                          f"{chain}. No register breaks this loop, so it can oscillate or hold a value by itself."
                          + ("" if certain else " It goes through whole words, so it may be that no single bit really "
                                                "depends on itself."), everywhere=False)
            if f is not None:
                for _, _, w in way:
                    if w.block.module.path not in f.paths:
                        f.paths.append(w.block.module.path)
                f.signals = list(dict.fromkeys(f.signals + [s.hierarchicalPath for s, _ in symbols.values()]))

    # ---- for the diagram
    def of_code(self, path):
        """Findings in the own code of an instance."""
        return self._own.get(path, [])

    def of_boxes(self, paths):
        """Findings in some instances and all below them, and at their ports."""
        found = {f: None for p in paths for there in (self._at, self._below) for f in there.get(p, ())}
        return sorted(found, key=lambda f: _ORDER.index(f.status))

    def of_signals(self, paths):
        """The worst status of some signals, or None."""
        return min((f.status for p in paths for f in self._signal.get(p, ())), key=_ORDER.index, default=None)


def _same(finding, report, names):
    """Whether a warning of Verilator is about something that was found here."""
    f = finding
    if not f.by_us or f.rule not in _CODES.get(report.code, ()):
        return False
    if any(n in f.signals for n in names):       # a full path
        return True
    if f.hit.where[0] != report.where[0]:
        return False
    if f.name and f.name.rpartition(".")[2] in {n.rpartition(".")[2] for n in names}:
        return f.hit.where == report.where or not report.instance or report.instance in f.paths
    if f.hit.where[1] != report.where[1]:
        return False
    if f.rule == OPEN:
        return any(f"input {n} " in f.what for n in names)
    return f.rule in (WIDTH, STYLE)


def _lets_go(symbol):
    """Whether an assign or a procedure can give Z."""
    if symbol.kind not in (K.ContinuousAssign, K.ProceduralBlock, K.PrimitiveInstance):
        return False
    if symbol.kind == K.PrimitiveInstance:
        return symbol.primitiveType.name not in (
            "and", "or", "nand", "nor", "xor", "xnor", "buf", "not")
    found = []

    def visit(n):
        if isinstance(n, ast.Expression) and n.kind in (X.IntegerLiteral, X.UnbasedUnsizedIntegerLiteral) \
                and "z" in str(n.value).lower():
            found.append(n)
        return ast.VisitAction.Advance
    symbol.visit(visit)
    return bool(found)

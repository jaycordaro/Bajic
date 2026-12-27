import random
from collections import defaultdict

import pytest

from gates import Shape
from layout import Node, layout
from model import Box, Pin
from netlist import Symbol


def random_nodes(rng):
    count, nets = rng.randint(1, 14), rng.randint(1, 40)
    nodes = [Node(f"n{i}", rng.randint(60, 200)) for i in range(count)]
    boxes = nodes[:]
    for net in range(nets):
        for _ in range(rng.choice([1, 1, 1, 2])):
            rng.choice(boxes).right.append((f"o{net}", net))
        for _ in range(rng.choice([1, 1, 2, 5])):
            rng.choice(boxes).left.append((f"i{net}", net))
        if rng.random() < 0.2:
            nodes.append(Node(("port", net), 50, [], [("p", net)], "first", False))
        if rng.random() < 0.2:
            nodes.append(Node(("port", -net), 50, [("p", net)], [], "last", False))
    return nodes


def check(nodes, wires):
    for i, a in enumerate(nodes):
        for b in nodes[:i]:
            assert (a.x + a.width <= b.x or b.x + b.width <= a.x
                    or a.y + a.height <= b.y or b.y + b.height <= a.y), "boxes overlap"
    runs = defaultdict(list)
    for net, wire in wires.items():
        for x1, y1, x2, y2 in wire.lines:
            assert x1 == x2 or y1 == y2
            lo, hi = sorted((x1, x2)) if y1 == y2 else sorted((y1, y2))
            if hi > lo:
                runs["h" if y1 == y2 else "v", y1 if y1 == y2 else x1].append((lo, hi, net))
            for n in nodes:
                inside_x = max(min(x1, x2), n.x) < min(max(x1, x2), n.x + n.width) \
                    or n.x < x1 == x2 < n.x + n.width
                inside_y = max(min(y1, y2), n.y) < min(max(y1, y2), n.y + n.height) \
                    or n.y < y1 == y2 < n.y + n.height
                assert not (inside_x and inside_y), "wire over a box"
    for group in runs.values():
        group.sort()
        reach, owner = float("-inf"), None
        for lo, hi, net in group:
            assert net == owner or lo >= reach, "two nets on the same line"
            if hi > reach:
                reach, owner = hi, net
    # Every pin of a net must be joined to every other one.
    for net, wire in wires.items():
        parent = list(range(len(wire.lines)))

        def root(i):
            while parent[i] != i:
                i = parent[i]
            return i

        def touch(a, b):
            return (max(min(a[0], a[2]), min(b[0], b[2])) <= min(max(a[0], a[2]), max(b[0], b[2]))
                    and max(min(a[1], a[3]), min(b[1], b[3]))
                    <= min(max(a[1], a[3]), max(b[1], b[3])))
        for i, a in enumerate(wire.lines):
            for j in range(i):
                if touch(a, wire.lines[j]):
                    parent[root(i)] = root(j)
        assert len({root(i) for i in range(len(parent))}) == 1, "net is in pieces"
        for n in nodes:
            for side, x in (("left", n.x), ("right", n.x + n.width)):
                for i, (_, k) in enumerate(getattr(n, side)):
                    if k == net:
                        y = n.pin_y(i, side)
                        assert any(touch(line, (x, y, x, y)) for line in wire.lines), "loose pin"


@pytest.mark.parametrize("seed", range(300))
def test_random_netlists(seed):
    nodes = random_nodes(random.Random(seed))
    check(nodes, layout(nodes, lambda net: 40))


@pytest.mark.parametrize("seed", range(300))
def test_random_gates(seed):
    """With pins in rows of their own, as gates have them, some of them in a fixed order."""
    rng = random.Random(seed)
    nodes = random_nodes(rng)
    symbols = [Symbol("and"), Symbol("not", operands="A"), Symbol("op", fixed=True, named=True),
               Symbol("mux", fixed=True, select="S"), Symbol("buf", operands="A", select="E")]
    gates = [n for n in nodes if n.box and rng.random() < 0.7]
    for n in gates:
        left = [(Pin(rng.choice(["A", "B", "S", "E", "A[1] = x"]), "in", nets=[k]), k)
                for _, k in n.left]
        right = [(Pin("Y", "out", nets=[k]), k) for _, k in n.right]
        n.shape = Shape(Box("g", "gate", "", "", [], symbol=rng.choice(symbols)), left, right, len)
        n.left, n.right, n.width = n.shape.left, right, n.shape.width
    check(nodes, layout(nodes, lambda net: 40))
    for n in gates:
        ranks = [n.rank(p) for p, _ in n.left]
        assert ranks == sorted(ranks)
        rows = n.shape.places[0]
        assert len(set(rows)) == len(rows) == len(n.left) and max(rows, default=0) < n.rows


def test_empty():
    assert layout([], lambda net: 0) == {}

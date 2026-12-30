"""Draws the cells of a schematic as the usual symbols: gates, muxes, adders.

Shape(box, left, right, text_width) says which row each pin gets and how wide it all is; the layout
works with that. `paint` draws it.
"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen, QPolygonF

from layout import ROW

STUB = 10                    # shortest line between the edge and the symbol
BUBBLE = 4                   # radius of the circle of an inverting output
HALF = 27                    # half the height of a gate
_WIDTH = {"and": 50, "or": 54, "xor": 54, "not": 22, "buf": 22, "mux": 34, "adder": 40, "op": 52}


def _middle(count):
    """(rows for `count` pins around a free middle row or on it, number of rows)"""
    if count == 0:
        return [], 1
    if count % 2:
        return list(range(count)), count
    return [i + (i >= count // 2) for i in range(count)], count + 1


def label(symbol, pin):
    """What to write at an input: a constant, which bits of the wire, or which operand it is."""
    name, _, text = pin.name.partition(" = ")
    return pin.name if symbol.named or "[" in name and len(symbol.operands) > 1 else text


class Shape:
    """The rows and sizes of one symbol."""

    def __init__(self, box, left, right, text_width):
        s = self.symbol = box.symbol
        self.left = sorted(left, key=lambda p: self.rank(p[0]))
        self.low = sum(s.below(p.name) for p, _ in left)     # pins that enter from below
        beside, rows = _middle(len(left) - self.low)
        out, out_rows = _middle(len(right))
        self.body = max(rows, out_rows, 1 if s.shape in ("not", "buf") else 3)
        if self.body % 2 == 0:
            self.body += 1
        self.rows = self.body + self.low
        self.places = ([r + (self.body - rows) // 2 for r in beside]
                       + list(range(self.body, self.rows)),
                       [r + (self.body - out_rows) // 2 for r in out])
        self.x = max((text_width(label(s, p)) for p, _ in left), default=0) + STUB + 4
        self.size = _WIDTH[s.shape]
        self.width = self.x + self.size + (2 * BUBBLE if s.inverted else 0) + STUB

    def rank(self, pin):
        return self.symbol.rank(pin.name) if pin else 0


def body(symbol, x, width, middle, rows):
    """The outline as (QPainterPath, extra line of an xor or None)."""
    path, top, low, right = QPainterPath(), middle - HALF, middle + HALF, x + width
    extra = None
    if symbol.shape == "and":
        path.moveTo(x, top)
        path.lineTo(right - HALF, top)
        path.arcTo(QRectF(right - 2 * HALF, top, 2 * HALF, 2 * HALF), 90, -180)
        path.lineTo(x, low)
        path.closeSubpath()
    elif symbol.shape in ("or", "xor"):
        back = x + (6 if symbol.shape == "xor" else 0)
        path.moveTo(back, top)
        path.cubicTo(back + 24, top, right - 14, top + 6, right, middle)
        path.cubicTo(right - 14, low - 6, back + 24, low, back, low)
        path.quadTo(back + 18, middle, back, top)
        if symbol.shape == "xor":
            extra = QPainterPath(QPointF(x, low))
            extra.quadTo(x + 18, middle, x, top)
    elif symbol.shape in ("not", "buf"):
        path.addPolygon(QPolygonF([QPointF(x, middle - 11), QPointF(right, middle),
                                   QPointF(x, middle + 11), QPointF(x, middle - 11)]))
    elif symbol.shape == "mux":
        half = rows * ROW / 2 - 2
        slope = 11
        path.addPolygon(QPolygonF([QPointF(x, middle - half), QPointF(right, middle - half + slope),
                                   QPointF(right, middle + half - slope), QPointF(x, middle + half),
                                   QPointF(x, middle - half)]))
    elif symbol.shape == "adder":
        path.addPolygon(QPolygonF([QPointF(x, top), QPointF(right, top + 13),
                                   QPointF(right, low - 13), QPointF(x, low),
                                   QPointF(x, middle + 7), QPointF(x + 8, middle),
                                   QPointF(x, middle - 7), QPointF(x, top)]))
    else:
        r = width / 2
        path.addEllipse(QPointF(x + r, middle), r, r)
    return path, extra


def paint(p, node, box, colors, fonts, edge, pen_width):
    shape = node.shape
    s, x, size = shape.symbol, shape.x, shape.size
    middle = shape.body * ROW / 2
    outline, extra = body(s, x, size, middle, shape.body)
    right = x + size
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # The lines to the pins first: the symbol covers what is too long.
    p.setFont(fonts.net)
    lines = QPen(edge, 1.1)
    centre = x + size / 2
    beside = len(node.left) - shape.low
    for i, (pin, _) in enumerate(node.left):
        y = (shape.places[0][i] + 0.5) * ROW
        text = label(s, pin)
        from_ = 0
        if text:
            p.setPen(colors["dim"])
            if pin.nets:
                p.drawText(QPointF(3, y - 3), text)
            else:
                p.drawText(QRectF(0, y - ROW / 2, x - STUB + 2, ROW),
                           Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)
                from_ = x - STUB + 5
        elif not pin.nets:
            from_ = x - STUB
        p.setPen(lines)
        if i >= beside:                           # a select or enable: in from below
            n = i - beside
            to = centre + (n - (shape.low - 1) / 2) * min(6, (size - 8) / shape.low)
            p.drawLine(QPointF(from_, y), QPointF(to, y))
            p.drawLine(QPointF(to, y), QPointF(to, middle))
        elif s.shape == "mux" or abs(y - middle) < HALF - 2:
            p.drawLine(QPointF(from_, y), QPointF(centre if s.shape != "mux" else x, y))
        else:                                     # more inputs than fit: a longer back
            p.drawLine(QPointF(from_, y), QPointF(x, y))
            p.drawLine(QPointF(x, y), QPointF(x, middle))
    for i in range(len(node.right)):
        y = (shape.places[1][i] + 0.5) * ROW
        out = right + (2 * BUBBLE if s.inverted else 0)
        turn = out + STUB / 2
        p.setPen(lines)
        p.drawLine(QPointF(out if y == middle else turn, y), QPointF(shape.width, y))
        if y != middle:
            p.drawLine(QPointF(out, middle), QPointF(turn, middle))
            p.drawLine(QPointF(turn, middle), QPointF(turn, y))

    p.setPen(QPen(edge, pen_width))
    if extra:
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(extra)
    p.setBrush(colors[box.kind])
    p.drawPath(outline)
    if s.inverted:
        p.drawEllipse(QPointF(right + BUBBLE, middle), BUBBLE, BUBBLE)

    p.setPen(colors["text"])
    if s.text:
        p.setFont(fonts.title if len(s.text) < 4 else fonts.net)
        shift = {"or": 5, "xor": 8, "adder": 4, "and": -2}.get(s.shape, 0)
        p.drawText(QRectF(x - 20 + shift, middle - 12, size + 40, 24),
                   Qt.AlignmentFlag.AlignCenter, s.text)
    if s.inside:
        p.setFont(fonts.net)
        for i, (pin, _) in enumerate(node.left[:beside]):
            y = (shape.places[0][i] + 0.5) * ROW
            p.drawText(QRectF(x + 5, y - ROW / 2, size, ROW), Qt.AlignmentFlag.AlignVCenter,
                       s.inside.get(pin.name[0], ""))


def clock_mark(p, y, edge):
    """The small triangle at the clock of a register."""
    p.setPen(QPen(edge, 1.2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline(QPolygonF([QPointF(0, y - 5), QPointF(8, y), QPointF(0, y + 5)]))

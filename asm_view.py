"""Draws the ASM chart of a state machine (see asm_chart.py), and the canvas that it shares with the state graph."""
import html
import textwrap

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView

from asm_chart import EXIT, OUTPUT, STATE, TEST, Block, Chart, arrange, columns
from fsm import OTHER

LEAST = 0.6                                   # scale; what does not fit then is reached by scrolling
LINES, WIDE = 14, 48                          # of text in a box
MARGIN = 16                                   # around the chart of a state
_ALWAYS = "In every state, unless a box says otherwise"


def short(text, size):
    return text if len(text) <= size else text[:size - 1] + "…"


class Canvas(QGraphicsView):
    """A drawing that fits the window, up to a limit, and can be moved and zoomed."""

    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(colors["canvas"])
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._press, self._fitted = None, True

    def recolor(self):
        self.setBackgroundBrush(self.colors["canvas"])
        self.viewport().update()

    def middle(self):
        """What to show first if not everything fits: an item or a point."""
        return self.sceneRect().center()

    def clicked(self, item, place):
        """`place`: in the scene."""

    def fits(self):
        return self.viewport().rect().contains(self.mapFromScene(self.sceneRect()).boundingRect().adjusted(9, 9, -9, -9))

    def fit(self, least=LEAST):
        self._fitted = True
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        scale = self.transform().m11()
        if not least <= scale <= 1.25:
            self.resetTransform()
            scale = min(max(scale, least), 1.25)
            self.scale(scale, scale)
            self.centerOn(self.middle())

    def zoom(self, factor):
        if 0.05 < self.transform().m11() * factor < 6:
            self._fitted = False
            self.scale(factor, factor)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fitted:
            self.fit()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.0015 ** event.angleDelta().y())
        else:
            super().wheelEvent(event)

    def mousePressEvent(self, event):
        self._press = event.position() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        press, self._press = self._press, None
        if press is None or (event.position() - press).manhattanLength() > 5:
            self._fitted = self._fitted and press is None
            return
        place = event.position().toPoint()
        self.clicked(self.itemAt(place), self.mapToScene(place))


class _Frame(QGraphicsItem):
    """Around everything that one state does."""

    def __init__(self, rect, colors):
        super().__init__()
        self.rect, self.colors, self.current, self.selected = rect, colors, False, False
        self.setZValue(-1)

    def boundingRect(self):
        return self.rect.adjusted(-3, -3, 3, 3)

    def shape(self):
        return QPainterPath()                     # clicks go through it

    def paint(self, p, option, widget=None):
        c = self.colors
        p.setPen(QPen(c["hot"] if self.current else c["value"] if self.selected else c["hier_edge"],
                      2 if self.current or self.selected else 1, Qt.PenStyle.DashLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(self.rect, 6, 6)


class _Box(QGraphicsItem):
    def __init__(self, block, colors, font, bold):
        super().__init__()
        self.block, self.colors, self.font, self.bold = block, colors, font, bold
        self.current = self.selected = self.reset = False
        self.taken = ""                           # "sure" or "maybe", at the cursor
        m, b = QFontMetricsF(font), QFontMetricsF(bold)
        self.line = m.height() + 1
        self.lines = [short(o.text, WIDE) for o in block.ops]
        if len(self.lines) > LINES:
            self.lines[LINES - 1:] = [f"… {len(self.lines) - LINES + 1} more"]
        wide = max((m.horizontalAdvance(t) for t in self.lines), default=0)
        self.top = 0
        if block.kind == TEST:
            self.lines = textwrap.wrap(short(block.text, 52), 26) or ["?"]
            wide = max(m.horizontalAdvance(t) for t in self.lines)
            block.w, block.h = max(90, wide / (0.7 if len(self.lines) == 1 else 0.56) + 22), 42 + self.line * (len(self.lines) - 1)
        elif block.kind == EXIT:
            self.text = short(block.text, 30)
            block.w, block.h = b.horizontalAdvance(self.text) + 40, 26
        else:
            self.top = b.height() + 8 if block.text else 0
            block.w = max(70, wide + (36 if block.kind == OUTPUT else 20), b.horizontalAdvance(block.text) + 24)
            block.h = self.top + (self.line * len(self.lines) + 10 if self.lines else 0)
        self.rect = QRectF(-block.w / 2, 0, block.w, block.h)
        tips = [block.text] if block.kind == TEST else [o.text for o in block.ops]
        if block.kind == EXIT:
            tips = ["Stays in this state: nothing is assigned" if block.stays else
                    f"Next state: {block.text}. Double-click to go there" if block.to else f"Next state: {block.text}"]
        self.setToolTip("<br>".join(html.escape(short(t, 300)) for t in tips[:40]))

    def boundingRect(self):
        return self.rect.adjusted(-4, -22 if self.reset else -4, 4, 4)

    def shape(self):
        shape = QPainterPath()
        shape.addRect(self.rect)
        return shape

    def where(self, y):
        """The line of the source for a click, `y` from the top."""
        ops, n = self.block.ops, int((y - self.top - 5) // self.line)
        if ops and y >= self.top and not (len(ops) > LINES and n >= LINES - 1):
            return ops[min(max(n, 0), len(ops) - 1)].where
        return self.block.where

    def paint(self, p, option, widget=None):
        c, r, kind = self.colors, self.rect, self.block.kind
        hot = self.taken or self.current
        edge = c["hot"] if hot else c["value"] if self.selected else c["hier_edge"]
        pen = QPen(edge, 2.6 if hot else 2 if self.selected else 1.2)
        if self.taken == "maybe" or kind == "always":
            pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(c["band"] if self.current else c["canvas"] if kind in (EXIT, "always") else c["hier"])
        if kind == TEST:
            x, y, w, h = r.x(), r.y(), r.width() / 2, r.height() / 2
            p.drawPolygon(QPolygonF([QPointF(x, y + h), QPointF(x + w, y), QPointF(x + 2 * w, y + h), QPointF(x + w, y + 2 * h)]))
        elif kind in (OUTPUT, EXIT):
            p.drawRoundedRect(r, 13, 13)
        else:
            p.drawRect(r)
        p.setPen(c["text"])
        center = Qt.AlignmentFlag.AlignCenter
        if kind == EXIT:
            p.setFont(self.bold)
            p.drawText(r, center, ("↻ " if self.block.stays else "→ ") + self.text)
            return
        if self.top:
            p.setFont(self.bold)
            p.drawText(QRectF(r.x(), r.y(), r.width(), self.top), center, self.block.text)
        p.setFont(self.font)
        if self.reset:
            p.setPen(c["dim"])
            p.drawText(QRectF(r.x(), r.y() - 20, r.width(), 18), center, "reset ↓")
            p.setPen(c["text"])
        if kind == TEST:
            p.drawText(r, center, "\n".join(self.lines))
            return
        if self.top and self.lines:
            p.setPen(QPen(edge, 1))
            p.drawLine(QPointF(r.left(), self.top), QPointF(r.right(), self.top))
            p.setPen(c["text"])
        for i, t in enumerate(self.lines):
            p.drawText(QRectF(r.x() + (18 if kind == OUTPUT else 10), self.top + 5 + i * self.line, r.width(), self.line),
                       Qt.AlignmentFlag.AlignVCenter, t)


class _Line(QGraphicsItem):
    def __init__(self, points, label, side, colors, font, many=False):
        """`many`: ways out of one block; then the label is at the other end of the first piece."""
        super().__init__()
        self.colors, self.font, self.label, self.taken = colors, font, short(label, 24), ""
        self.points = QPolygonF([QPointF(*q) for q in points])
        end = self.points[self.points.count() - 1]
        self.head = QPolygonF([end, end + QPointF(-4, -8), end + QPointF(4, -8)])
        m, start = QFontMetricsF(font), self.points[0]
        w = m.horizontalAdvance(self.label) + 2
        self.text = QRectF(start.x() - w - 4 if side < 0 else start.x() + 4, start.y() + 1, w, m.height())
        if many:
            down = self.points[3] if len(points) > 3 and points[1][1] == points[2][1] else self.points[1]
            self.text.moveTo(down.x() + 5, down.y() - m.height() - 1)
        self.setToolTip(html.escape(short(label, 300)))

    def boundingRect(self):
        return self.points.boundingRect().united(self.text).adjusted(-6, -4, 6, 4)

    def shape(self):
        shape = QPainterPath()
        if self.label:
            shape.addRect(self.text)
        return shape

    def paint(self, p, option, widget=None):
        c = self.colors
        pen = QPen(c["hot"] if self.taken else c["wire"], 2.6 if self.taken else 1.2)
        if self.taken == "maybe":
            pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(self.points)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(pen.color())
        p.drawPolygon(self.head)
        if self.label:
            p.setPen(c["hot"] if self.taken else c["dim"])
            p.setFont(self.font)
            p.drawText(self.text, Qt.AlignmentFlag.AlignCenter, self.label)


class AsmGraph(Canvas):
    place_clicked = pyqtSignal(tuple)             # (file, line)

    def __init__(self, colors):
        super().__init__(colors)
        self.machine = self.chart = None
        self.boxes, self.lines, self.frames, self._now = {}, {}, {}, None

    # ---- building
    def show_machine(self, machine):
        if machine is self.machine and machine is not None:
            return
        self.scene().clear()
        self.machine, self.chart = machine, None
        self.boxes, self.lines, self.frames, self._now = {}, {}, {}, None
        if machine is not None:
            self.chart = Chart(machine)
            self._build()
        self.scene().setSceneRect(self.scene().itemsBoundingRect().adjusted(-20, -20, 20, 20))
        self.fit()

    def _build(self):
        font, bold = QFont(self.font()), QFont(self.font())
        font.setPointSizeF(font.pointSizeF() * 0.9)
        bold.setBold(True)
        groups = []                               # [(state, Placed)]
        if self.chart.always:
            note = Block("always", _ALWAYS, self.chart.always[0].where, self.chart.always)
            self._box(note, font, bold)
            groups.append((None, arrange(note)))
        for state, start in self.chart.starts.items():
            for b in start.all():
                self._box(b, font, bold)
            self.boxes[start].reset = state == self.machine.reset
            groups.append((state, arrange(start)))
        sizes = [(g.width + 2 * MARGIN, g.height + 2 * MARGIN + 10) for _, g in groups]
        for (state, g), (x, y), (w, h) in zip(groups, columns(sizes), sizes):
            if state is not None:
                self.frames[state] = _Frame(QRectF(x, y, w, h), self.colors)
                self.scene().addItem(self.frames[state])
            at = QPointF(x + MARGIN, y + MARGIN + 10)
            for b in g.blocks:
                self.boxes[b].setPos(at + QPointF(b.x, b.y))
            for b, i, points in g.lines:
                line = self.lines[b, i] = _Line(points, b.outs[i][1], points[0][0] - b.x, self.colors, font,
                                                      len(b.outs) > 2)
                line.setPos(at)
                self.scene().addItem(line)

    def _box(self, block, font, bold):
        self.boxes[block] = _Box(block, self.colors, font, bold)
        self.scene().addItem(self.boxes[block])

    def _start(self, state):
        start = self.chart and self.chart.starts.get(state)
        return self.boxes.get(start)

    # ---- what is shown on it
    def mark(self, watch, seen):
        """The state at the cursor, and what was done at the last clock edge."""
        if self.chart is None:
            return
        bits = seen.bits if seen else None
        state = bits if bits in self.chart.starts else OTHER if bits and not bits.strip("01") else None
        r = seen and (seen.stay or seen.change)
        way, sure = set(), False
        if r and r.time is not None and not r.old.strip("01") and not any(t.reset for t in r.taken):
            way, sure = self.chart.follow(watch, r.old, r.new, r.time)
        taken = "sure" if sure else "maybe"
        for b, box in self.boxes.items():
            box.taken, box.current = taken if b in way else "", False
        for key, line in self.lines.items():
            line.taken = taken if key in way else ""
            line.setZValue(1 if line.taken else 0)
        for s, frame in self.frames.items():
            frame.current = s == state
        if box := self._start(state):
            box.current = True
            if self._now != state and not self.fits():
                self.ensureVisible(box, 80, 60)
        self._now = state
        self.scene().update()

    def select(self, transitions, state=None):
        if self.chart is None:
            return
        sources = {t.source for t in transitions} | {state}
        chosen = {(t.to, t.where) if t.where else t.source for t in transitions}
        for s, frame in self.frames.items():
            frame.selected = s in sources
            for b in self.chart.starts[s].all():
                self.boxes[b].selected = b.kind == EXIT and (s in sources or "" in sources) and \
                    (s in chosen if b.stays else (b.to, b.where) in chosen)
        box = next((x for s in (state, *(t.source for t in transitions)) if (x := self._start(s))), None)
        if box and not self.fits():
            self.ensureVisible(box, 80, 60)
        self.scene().update()

    def middle(self):
        return self._start(self._now) or self._start(self.machine and self.machine.states[0]) or super().middle()

    # ---- the mouse
    def clicked(self, item, place):
        if isinstance(item, _Box):
            where = item.where(item.mapFromScene(place).y())
            if where:
                self.place_clicked.emit(tuple(where))

    def mouseDoubleClickEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if isinstance(item, _Box) and item.block.kind == EXIT and (box := self._start(item.block.to)):
            self.select([], item.block.to)
            self.centerOn(box)
            self._fitted = False
        else:
            super().mouseDoubleClickEvent(event)

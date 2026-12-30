"""The tab with the state machines of a module: a drawing as state graph or ASM chart, the transitions with their conditions, and where the
machine is at the cursor of the waves."""
import html
import math
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QFontMetricsF, QPainterPath, QPainterPathStroker, QPen, QPolygonF
from PyQt6.QtWidgets import (QButtonGroup, QComboBox, QGraphicsItem, QHBoxLayout, QHeaderView, QLabel, QSplitter,
                             QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from asm_view import AsmGraph, Canvas, short
from fsm import OTHER, Problem

HINT = "Draws the state machines of a module: right-click the module and choose “Show state machines”."
_NONE = "No state machine was found in <b>{}</b>. Bajic looks for a register whose next value depends on its own value, " \
        "with an enum, a case or a name such as “state”."
_CLICK = "Click a transition to see its assignment, or a condition below it to see that."
_CLICK_ASM = "Click a line in a box, or a decision, to see its code. Double-click a next state to go to its chart."
_DATA = Qt.ItemDataRole.UserRole
LABELS = 14                                   # arrows; with more, conditions are only in the list and tooltips
_MARKS = {True: "✓", False: "✗", None: "?"}


class _Node(QGraphicsItem):
    def __init__(self, name, state, colors, font):
        super().__init__()
        self.name, self.state, self.colors, self.font = name, state, colors, font
        self.current = self.selected = self.reset = False
        width = QFontMetricsF(font).horizontalAdvance(name) + 28
        self.rect = QRectF(-width / 2, -15, width, 30)
        self.setZValue(2)

    def boundingRect(self):
        return self.rect.adjusted(-4, -4, 4, 4)

    def paint(self, p, option, widget=None):
        c = self.colors
        edge = c["hot"] if self.current else c["value"] if self.selected else c["hier_edge"]
        p.setPen(QPen(edge, 3 if self.current else 2 if self.selected else 1.2))
        p.setBrush(c["band"] if self.current else c["hier"])
        p.drawRoundedRect(self.rect, 14, 14)
        if self.reset:
            p.setPen(QPen(edge, 1))
            p.drawRoundedRect(self.rect.adjusted(3, 3, -3, -3), 11, 11)
        p.setPen(c["text"])
        p.setFont(self.font)
        p.drawText(self.rect, Qt.AlignmentFlag.AlignCenter, self.name)


class _Arrow(QGraphicsItem):
    """All transitions between two states, or one that comes from outside."""

    def __init__(self, transitions, points, label, at, colors, font, tail=""):
        super().__init__()
        self.transitions, self.colors, self.font = transitions, colors, font
        self.label, self.at, self.tail = label, at, tail
        self.taken = ""                           # "sure" or "maybe", at the cursor
        self.selected = self.hover = False
        self.quiet = all(t.where is None for t in transitions)
        self.path = QPainterPath(points[0])
        for q in points[1:]:
            self.path.lineTo(q)
        end = points[-1]
        back = next((q for q in reversed(points) if math.dist((q.x(), q.y()), (end.x(), end.y())) > 7), points[0])
        angle = math.atan2(end.y() - back.y(), end.x() - back.x())
        self.head = QPolygonF([end, *(end - QPointF(10 * math.cos(angle + s), 10 * math.sin(angle + s))
                                      for s in (0.4, -0.4))])
        stroker = QPainterPathStroker()
        stroker.setWidth(9)
        self.hit = stroker.createStroke(self.path)
        m = QFontMetricsF(font)
        self.box = QRectF()
        if label:
            w = m.horizontalAdvance(label) + 6
            self.box = QRectF(at.x() - w / 2, at.y() - m.height() / 2, w, m.height())
        self.setAcceptHoverEvents(True)
        self.setZValue(1)

    def boundingRect(self):
        return self.hit.boundingRect().united(self.head.boundingRect()).united(self.box).adjusted(-3, -3, 3, 3)

    def shape(self):
        shape = QPainterPath(self.hit)
        shape.addRect(self.box)
        return shape

    def hoverEnterEvent(self, _):
        self.hover = True
        self.restack()

    def hoverLeaveEvent(self, _):
        self.hover = False
        self.restack()

    def restack(self):
        self.setZValue(1.5 if self.taken or self.selected or self.hover else 1)
        self.update()

    def paint(self, p, option, widget=None):
        c = self.colors
        color = c["hot"] if self.taken else c["value"] if self.selected or self.hover else \
            c["clock"] if self.quiet else c["wire"]
        pen = QPen(color, 2.8 if self.taken else 2 if self.selected or self.hover else 1.2)
        if self.taken == "maybe":
            pen.setStyle(Qt.PenStyle.DashLine)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(pen)
        p.drawPath(self.path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPolygon(self.head)
        if self.label:
            if not self.tail:
                p.setBrush(c["canvas"])
                p.drawRect(self.box)
            p.setPen(color if self.taken or self.selected or self.hover else c["dim"])
            p.setFont(self.font)
            p.drawText(self.box, Qt.AlignmentFlag.AlignCenter, self.label)


class StateGraph(Canvas):
    state_clicked = pyqtSignal(str)               # its bits
    arrow_clicked = pyqtSignal(object)            # list of fsm.Transition

    def __init__(self, colors):
        super().__init__(colors)
        self.nodes, self.arrows = {}, []

    # ---- building
    def show_machine(self, machine):
        self.scene().clear()
        self.nodes, self.arrows = {}, []
        if machine is not None:
            self._build(machine)
        self.scene().setSceneRect(self.scene().itemsBoundingRect().adjusted(-20, -20, 20, 20))
        self.fit()

    def _build(self, m):
        font, small = QFont(self.font()), QFont(self.font())
        small.setPointSizeF(font.pointSizeF() * 0.85)
        groups = {}
        for t in m.transitions:
            if t.source or t.to:                  # not: every state stays
                groups.setdefault((t.source, t.to or t.text, t.reset), []).append(t)
        between = [k for k in groups if k[0] in m.states and k[1] in m.states and k[0] != k[1]]
        labels = len(between) <= LABELS
        for s in self._order(m, between):
            node = self.nodes[s] = _Node(m.state(s), s, self.colors, font)
            node.reset = s == m.reset
            self.scene().addItem(node)
        self._place(60 if labels else 24, 110 if labels else 30)
        stubs = {}
        for (source, to, reset), there in groups.items():
            if source in self.nodes and to in self.nodes:
                text = ""
                if labels and source != to:
                    text = short(there[0].condition, 26) + (f"  +{len(there) - 1}" if len(there) > 1 else "")
                points, at = self._loop(self.nodes[to]) if source == to else \
                    self._between(self.nodes[source], self.nodes[to])
                self._add(_Arrow(there, points, text, at, self.colors, small), m)
            else:
                at = to if to in self.nodes else source
                if at in self.nodes:
                    stubs.setdefault(at, []).append((source, to, reset, there))
        for state, found in stubs.items():
            for i, (source, to, reset, there) in enumerate(found):
                inward = to in self.nodes
                text = "reset" if reset else "other codes" if source == OTHER else \
                    f"any state: {short(there[0].condition or 'always', 22)}" if inward else short(there[0].text, 22)
                points, at = self._stub(self.nodes[state], i, inward, QFontMetricsF(small).horizontalAdvance(text))
                self._add(_Arrow(there, points, text, at, self.colors, small, tail="stub"), m)

    def _add(self, arrow, m):
        def line(t):
            source = {"": "any state", OTHER: "other codes"}.get(t.source) or m.state(t.source)
            to = m.state(t.to) if t.to else t.text
            return f"{source} → {to}: {t.condition or 'always'}"
        tips = [line(t) for t in arrow.transitions]
        arrow.setToolTip("<br>".join(html.escape(short(t, 200)) for t in tips[:12]) + "<br>…" * (len(tips) > 12))
        self.arrows.append(arrow)
        self.scene().addItem(arrow)

    @staticmethod
    def _order(m, between):
        """The states so that most follow one of those they are reached from."""
        after = {s: [to for a, to, _ in between if a == s] for s in m.states}
        order, todo = [], list(reversed(m.states))
        while todo:
            s = todo.pop()
            if s not in order:
                order.append(s)
                todo += reversed(after[s])
        return order

    def _place(self, gap, side):
        """Put the states on an ellipse, wide enough for them: no straight line between two meets a third."""
        nodes, n = list(self.nodes.values()), len(self.nodes)
        self.radius = 60 + 14 * n
        while True:
            for i, node in enumerate(nodes):
                angle = math.pi + 2 * math.pi * i / n
                node.setPos(2 * self.radius * math.cos(angle), self.radius * math.sin(angle))
            rects = [q.rect.translated(q.pos()) for q in nodes]
            if not any(a.adjusted(-side, -gap, side, gap).intersects(b)
                       for i, a in enumerate(rects) for b in rects[i + 1:]) or self.radius > 5000:
                return
            self.radius *= 1.12

    @staticmethod
    def _clipped(points, a, b):
        """The part of a line outside the boxes that it connects."""
        def inside(q, node):
            return node is not None and node.rect.adjusted(-2, -2, 2, 2).translated(node.pos()).contains(q)
        half = len(points) // 2
        first = next((i for i in range(half, -1, -1) if inside(points[i], a)), -1) + 1
        last = next((i for i in range(half, len(points)) if inside(points[i], b)), len(points)) - 1
        return points[first:last + 1] if last > first else points

    @staticmethod
    def _curve(*c):
        """Points on a Bézier curve."""
        n, out = len(c) - 1, []
        for i in range(61):
            t = i / 60
            x = y = 0
            for k, q in enumerate(c):
                f = math.comb(n, k) * t ** k * (1 - t) ** (n - k)
                x, y = x + f * q.x(), y + f * q.y()
            out.append(QPointF(x, y))
        return out

    def _between(self, a, b):
        p, q = a.pos(), b.pos()
        d = q - p
        length = math.hypot(d.x(), d.y())
        bow = 14 + 0.1 * length                   # to its own side, so that there and back are two lines
        middle = (p + q) / 2 + QPointF(-d.y(), d.x()) * (bow / length)
        points = self._curve(p, middle, q)
        return self._clipped(points, a, b), points[30]

    def _outward(self, node):
        x, y = node.pos().x() / 2, node.pos().y()
        size = math.hypot(x, y) or 1
        return QPointF(x / size, y / size)

    def _loop(self, node):
        up = -1 if self._outward(node).y() <= 0.01 else 1
        p = node.pos() + QPointF(node.rect.width() / 2 - 22, 0)
        points = self._curve(p + QPointF(-9, 0), p + QPointF(-20, up * 58), p + QPointF(20, up * 58), p + QPointF(9, 0))
        return self._clipped(points, node, node), points[30]

    def _stub(self, node, i, inward, width):
        """An arrow from outside; `i`: how many are there already."""
        out = self._outward(node)
        up = -1 if out.y() <= 0.01 else 1
        far = node.pos() + QPointF(-node.rect.width() / 2 - 26 if out.x() <= 0.01 else node.rect.width() / 2 + 26,
                                   up * (34 + 20 * i))
        near = node.pos() + QPointF((far.x() - node.pos().x()) * 0.4, 0)
        points = [far + (near - far) * (k / 60) for k in range(61)]
        points = self._clipped(points, None, node)
        side = -1 if out.x() <= 0.01 else 1
        return points if inward else points[::-1], far + QPointF(side * (width / 2 + 7), 0)

    # ---- what is shown on it
    def mark(self, state, taken, sure):
        """The state at the cursor, and the transitions that may have led there."""
        for s, node in self.nodes.items():
            node.current = s == state
            node.update()
        for a in self.arrows:
            a.taken = ("sure" if sure else "maybe") if any(t in taken for t in a.transitions) else ""
            a.restack()
        if state in self.nodes and not self.fits():
            self.ensureVisible(self.nodes[state], 80, 60)

    def select(self, transitions, state=None):
        for s, node in self.nodes.items():
            node.selected = s == state
            node.update()
        for a in self.arrows:
            a.selected = any(t in transitions for t in a.transitions)
            a.restack()

    def middle(self):
        return next((n for n in self.nodes.values() if n.current), None) or super().middle()

    def clicked(self, item, place):
        if isinstance(item, _Node):
            self.state_clicked.emit(item.state)
        elif isinstance(item, _Arrow):
            self.arrow_clicked.emit(item.transitions)


class StateView(QWidget):
    wanted = pyqtSignal()                         # the machines of the module that is shown
    chosen = pyqtSignal(object, tuple)            # Machine or Problem, (file, line)
    waves_wanted = pyqtSignal(object)             # Machine

    def __init__(self, colors):
        super().__init__()
        self.module, self.found, self.machine = None, [], None
        self.seen, self._watch, self._link, self._items = None, None, None, {}
        self.title = QLabel(HINT)
        self.title.setMinimumWidth(1)
        self.choice = QComboBox(toolTip="The state machines of this module")
        self.choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.choice.currentIndexChanged.connect(self._choose)
        self.waves = QToolButton(text="Add to the waves", autoRaise=True, toolTip="Show the state in the Waves tab")
        self.waves.clicked.connect(lambda: self.waves_wanted.emit(self.machine))
        self.graph = StateGraph(colors)
        self.graph.state_clicked.connect(self._click_state)
        self.graph.arrow_clicked.connect(lambda found: self._pick(found[0]))
        self.chart = AsmGraph(colors)
        self.chart.place_clicked.connect(lambda where: self.chosen.emit(self.found[self.choice.currentIndex()], where))
        self.chart.hide()
        self.kinds, self.zooms = QButtonGroup(self), []
        for text, tip in (("FSM", "Draw the states and the transitions between them"),
                          ("ASM", "Draw what each state does, with its decisions, as an ASM chart")):
            b = QToolButton(text=text, autoRaise=True, checkable=True, toolTip=tip)
            self.kinds.addButton(b, len(self.zooms))
            self.zooms.append(b)
        self.kinds.button(0).setChecked(True)
        self.kinds.idClicked.connect(lambda _: self._draw())
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 3, 6, 3)
        bar.addWidget(self.title, 1)
        bar.addWidget(self.waves)
        bar.addWidget(self.choice)
        for b in self.zooms:
            bar.addWidget(b)
        for text, tip, slot in (("−", "Zoom out", lambda: self.drawing().zoom(0.8)),
                                ("+", "Zoom in", lambda: self.drawing().zoom(1.25)),
                                ("Fit", "Show all of it", lambda: self.drawing().fit(0))):
            b = QToolButton(text=text, autoRaise=True, toolTip=tip)
            b.clicked.connect(lambda _, s=slot: s())
            self.zooms.append(b)
            bar.addWidget(b)
        self.list = QTreeWidget(uniformRowHeights=True)
        self.list.setHeaderLabels(["From", "To", "Condition", "Line"])
        self.list.header().setStretchLastSection(False)
        self.list.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.list.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.list.itemClicked.connect(self._click)
        self.list.currentItemChanged.connect(lambda item, _: item and self._light(item))
        self.now = QLabel(wordWrap=True)
        self.now.setContentsMargins(10, 4, 10, 6)
        self.now.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.both = QSplitter()
        self.both.addWidget(self.graph)
        self.both.addWidget(self.chart)
        self.both.addWidget(self.list)
        self.both.setSizes([700, 700, 500])
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(self.both, 1)
        column.addWidget(self.now)
        self.clear()

    def showEvent(self, event):
        super().showEvent(event)
        if self.module is None:
            self.wanted.emit()
        self._follow()

    def clear(self):
        self.show_machines(None, [])

    def drawing(self):
        return self.chart if self.kinds.checkedId() else self.graph

    def _draw(self):
        """Show the state graph or the ASM chart, which is made when it is first shown."""
        now, other = (self.chart, self.graph) if self.kinds.checkedId() else (self.graph, self.chart)
        sizes = self.both.sizes()
        other.setVisible(False)
        now.setVisible(self.machine is not None)
        if other is not now and sizes[0] + sizes[1]:
            self.both.setSizes([sizes[0] + sizes[1]] * 2 + sizes[2:])
        self.chart.show_machine(self.machine if now is self.chart else None)
        self._follow()

    def show_machines(self, module, found, name=""):
        """`found`: of fsm.Machines. `name`: of the one to show first."""
        self.module, self.found = module, found
        self.choice.blockSignals(True)
        self.choice.clear()
        for m in found:
            self.choice.addItem(f"{m.name} (not read)" if isinstance(m, Problem) else f"{m.name}, {len(m.states)} states")
        first = next((i for i, m in enumerate(found) if m.name == name), None)
        if first is None:                         # the largest one
            first = max(range(len(found)), key=lambda i: 0 if isinstance(found[i], Problem) else len(found[i].states),
                        default=-1)
        self.choice.setCurrentIndex(first)
        self.choice.blockSignals(False)
        self.choice.setVisible(len(found) > 1)
        self._choose(first)

    def _choose(self, index):
        m = self.found[index] if 0 <= index < len(self.found) else None
        self.machine = None if isinstance(m, Problem) else m
        self.seen = self._watch = None
        self._items = {}
        self.list.clear()
        self.graph.show_machine(self.machine)
        for w in (self.both, *self.zooms):
            w.setVisible(m is not None)
        if self.module is None:
            self.title.setText(HINT)
        elif m is None:
            self.title.setText(_NONE.format(html.escape(self.module.path)))
        else:
            self.title.setText(f"<b>{html.escape(self.module.path)}.{html.escape(m.name)}</b> "
                               f"({html.escape(self.module.module)})")
        if isinstance(m, Problem):
            item = QTreeWidgetItem(["", "", m.why, f"{Path(m.where[0]).name}:{m.where[1]}"])
            item.setData(0, _DATA, m.where)
            self.list.addTopLevelItem(item)
        elif m is not None:
            self._fill(m)
        self._draw()

    def _fill(self, m):
        order = {s: i for i, s in enumerate(["", *m.states, OTHER])}
        for t in sorted(m.transitions, key=lambda t: order[t.source]):
            source = {"": "any state", OTHER: "other codes"}.get(t.source) or m.state(t.source)
            to = "stays" if t.where is None else m.state(t.to) if t.to else t.text
            item = QTreeWidgetItem([source, to, ("reset: " if t.reset else "") + (t.condition or "always"),
                                    str(t.where[1]) if t.where else ""])
            item.setToolTip(2, html.escape(t.condition))
            item.setData(0, _DATA, t.where or (t.guards[-1].where if t.guards else m.where))
            self._items[t] = item
            self.list.addTopLevelItem(item)
            for g in t.guards:
                child = QTreeWidgetItem(["", "", g.text, str(g.where[1])])
                child.setToolTip(2, html.escape(short(g.full, 1500)))
                child.setData(0, _DATA, g.where)
                item.addChild(child)
        for c in (0, 1, 3):
            self.list.resizeColumnToContents(c)
            self.list.setColumnWidth(c, min(self.list.columnWidth(c) + 6, 170))

    # ---- the recording
    def show_link(self, link, time_text=str):
        """After another recording, or none."""
        self._link, self._watch, self._time_text = link, None, time_text
        self._follow()

    def show_time(self, time):
        self._time = time
        self._follow()

    _time, _time_text = None, str

    def _follow(self):
        if not self.isVisible():
            return
        m = self.machine
        self.now.setVisible(self.module is not None and bool(self.found))
        if m is None or self._link is None or self._time is None:
            self._mark(None)
            self.now.setText("" if m is None else (_CLICK_ASM if self.kinds.checkedId() else _CLICK) + " With a recording, this shows the state at the cursor.")
            if m is None:
                self.now.setText("The state machine could not be read. Click the line for the code that is the reason.")
            return
        if self._watch is None:
            self._watch = m.watch(self._link)
        self._mark(self._watch.at(self._time))
        self.now.setText(self.describe())

    def _mark(self, seen):
        self.seen = seen
        change = seen and seen.change
        reasons = [r for r in (change, seen and seen.stay) if r]
        taken = [t for r in reasons for t in r.taken] if seen else []
        self.graph.mark(seen.bits if seen else None, taken, all(r.sure for r in reasons))
        if self.kinds.checkedId():
            self.chart.mark(self._watch, seen)
        latest = reasons[-1] if reasons else None
        for t, item in self._items.items():
            for c in range(4):
                font = item.font(c)
                font.setBold(t in taken)
                item.setFont(c, font)
            shown = change if change and t in change.taken else latest
            for i, g in enumerate(t.guards):
                item.child(i).setText(1, _MARKS[shown.truth.get(g)] if shown and shown.truth else "")
        if taken and (latest.sure or change and change.sure):
            self.list.scrollToItem(self._items[(change if change and change.sure else latest).taken[0]])

    def describe(self):
        """The state at the cursor in words."""
        m, seen, e, when = self.machine, self.seen, html.escape, self._time_text
        if not seen.bits:
            return e(seen.why)
        name = m.state(seen.bits)
        text = f"<b>{e(name)}</b>" + ("" if seen.legal else ", which is not a state")
        r = seen.change
        if r is None:
            text += ", since the recording starts"
        else:
            text += f" since {when(seen.since)}, from <b>{e(m.state(r.old))}</b>" + self._because(r)
        if r := seen.stay:
            text += f". It stayed at the clock edge at {when(r.time)}" + self._because(r)
        return text + "."

    def _because(self, r):
        if r.sure:
            condition = r.taken[0].condition or ("" if r.taken[0].guards else "always")
            return f": {html.escape(condition)}" if condition else ""
        return f". The reason is uncertain: {html.escape(r.why)}"

    # ---- the mouse
    def _click(self, item):
        where = item.data(0, _DATA)
        if where:
            self.chosen.emit(self.found[self.choice.currentIndex()], tuple(where))

    def _light(self, item):
        item = item.parent() or item
        self._select([t for t, i in self._items.items() if i is item])

    def _pick(self, transition):
        item = self._items[transition]
        self.list.setCurrentItem(item)
        self.list.scrollToItem(item)
        self._click(item)

    def _click_state(self, state):
        found = [t for t in self.machine.transitions if t.source == state]
        if found:
            self.list.setCurrentItem(self._items[found[0]])
            self.list.scrollToItem(self._items[found[0]], QTreeWidget.ScrollHint.PositionAtTop)
        self._select(found, state)

    def _select(self, transitions, state=None):
        self.graph.select(transitions, state)
        self.chart.select(transitions, state)

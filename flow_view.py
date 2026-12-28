"""The tab that draws a flow.Flow: one box for each value, with what its code read at the left."""
import html
import textwrap

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton,
                             QVBoxLayout, QWidget)

from diagram import BoxItem, Diagram
from model import Box, Contents, Net, Pin

MORE = 20                                     # steps for a click on "Further back"
HINT = "Shows how a signal got its value: right-click it in the waves, the diagram or the source, " \
       "and choose “Trace back through time” or “Trace the origin of X”."


class _FlowDiagram(Diagram):
    """Keeps the text readable: what does not fit is reached by scrolling."""
    LEAST = 0.8                               # scale
    focus = None                              # id of the box to show if not all fits

    def fit(self):
        super().fit()
        if self.transform().m11() < self.LEAST:
            self.resetTransform()
            self.scale(self.LEAST, self.LEAST)
            box = next((b for b in self.boxes if b.box.id == self.focus), None)
            if box:
                self.centerOn(box)
        self._look()


class FlowView(QWidget):
    chosen = pyqtSignal(object)               # flow.Step
    waves_wanted = pyqtSignal(object)         # flow.Step

    def __init__(self, colors):
        super().__init__()
        self.flow, self.boxes = None, {}      # box id -> Step
        self.diagram = _FlowDiagram(colors)
        self.diagram.box_clicked.connect(self._click)
        self.diagram.menu_at = self._menu_at
        self.title = QLabel(HINT)
        self.title.setMinimumWidth(1)
        self.more = QPushButton("Further back", toolTip=f"Follow the open ends by {MORE} more steps")
        self.more.clicked.connect(self._more)
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 3, 6, 3)
        bar.addWidget(self.title, 1)
        bar.addWidget(self.more)
        for text, tip, slot in (("−", "Zoom out", lambda: self.diagram.zoom(0.8)),
                                ("+", "Zoom in", lambda: self.diagram.zoom(1.25)),
                                ("Fit", "Show all of it", lambda: Diagram.fit(self.diagram))):
            b = QToolButton(text=text, autoRaise=True, toolTip=tip)
            b.clicked.connect(lambda _, s=slot: s())
            bar.addWidget(b)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(self.diagram)
        self.clear()

    def clear(self):
        self.flow, self.boxes = None, {}
        self.title.setText(HINT)
        self.more.hide()
        self.diagram.show_contents(Contents([], [], {}, ""))

    def show_flow(self, flow, time_text, more):
        """`time_text(time)`: a time as text. `more`: whether something is left to follow."""
        self.flow, self.time_text = flow, time_text
        origins = flow.origins()
        self._draw(more, origins[0] if origins else flow.root)

    def _draw(self, more, focus):
        flow, root = self.flow, self.flow.root
        ids = {s: f"s{i}" for i, s in enumerate(flow.steps.values())}
        self.boxes = {i: s for s, i in ids.items()}
        # Names without the path that all of them share.
        paths = [s.name.split(".") for s in flow.steps.values()]
        same = 0
        while all(len(p) > same + 1 and p[same] == paths[0][same] for p in paths):
            same += 1
        shared = ".".join(paths[0][:same]) + "." if same else ""

        def value(s):
            return f"{s.old}→{s.new}" if s.old else s.new
        nets, boxes = {}, []
        for s, i in ids.items():
            net = nets[i] = Net(i, "", "")
            net.hint = f"{s.name.removeprefix(shared)}={s.new}"
            pins = []
            for x in s.inputs:
                text = f"{x.name.removeprefix(shared)}={x.value or '?'}"
                pins.append(Pin(("if " if x.control else "") + text, "in",
                                nets=[ids[x.step]] if x.step else []))
            for text in filter(None, (s.end, s.note)):
                pins += [Pin(line, "in") for line in textwrap.wrap(text, 31)]
            if not s.followed and not s.end and any(not x.step for x in s.inputs) and s.old:
                pins.append(Pin("…", "in"))
            if s is not root:
                pins.append(Pin("", "out", nets=[i]))
            kind = "origin" if s.origin else "end" if s.end else "reg" if s.clocked else "gate"
            when = f"at {self.time_text(s.since)}" if s.old else "since the start"
            where = s.hits[0].where if s.hits else None
            boxes.append(Box(i, kind, s.name.removeprefix(shared), f"{value(s)}  {when}", pins,
                             where=where, paths=[s.symbol.hierarchicalPath]))
        origins = flow.origins()
        if flow.unknown:
            text = f"X in <b>{html.escape(root.name)}</b> " + (
                "comes from " + ", ".join(f"<b>{html.escape(s.name)}</b> ({html.escape(s.end)})"
                                          for s in origins[:3]) + "…" * (len(origins) > 3)
                if origins else "has no origin that could be found")
        else:
            text = f"<b>{html.escape(root.name)}</b> = {html.escape(value(root))} " \
                   f"at {self.time_text(root.since)}, in {len(flow.steps)} steps"
        self.title.setText(text)
        self.title.setToolTip(text)
        self.more.setVisible(more)
        self.diagram.focus = ids[focus]
        self.diagram.show_contents(Contents(boxes, [], nets))
        self.diagram.select(ids[focus])

    # ---- the mouse
    def _click(self, box):
        self.diagram.select(box.id)
        self.chosen.emit(self.boxes[box.id])

    def _follow(self, step):
        self.flow.follow(step, everything=True)
        self._draw(not self.more.isHidden(), step)

    def _more(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            more = self.flow.grow(MORE)
        finally:
            QApplication.restoreOverrideCursor()
        self._draw(more, self.flow.root)

    def _menu_at(self, pos):
        item = self.diagram._item(pos, BoxItem)
        if item is None:
            return None
        step, menu = self.boxes[item.box.id], QMenu(self)
        if any(x.value and x.step is None for x in step.inputs):
            menu.addAction("Follow all its inputs", lambda: self._follow(step))
        menu.addAction("Show its code", lambda: self._click(item.box))
        menu.addAction("Add to the waves", lambda: self.waves_wanted.emit(step))
        return menu

"""The tab with the longest paths of an estimate: a list, and a drawing of the gates of the chosen one."""
import html

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel, QSplitter,
                             QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from diagram import Diagram
from flow_view import FlowDiagram
from model import Box, Contents, Net, Pin
from paths import BRANCHES

HINT = "Lists the longest paths between registers and ports: right-click a module, choose “Show estimates”, and then " \
       "“Longest paths” there."
_ALL = "One path for each signal that paths end at, the worst of its bits. Some of them may never be used."
_CELLS = "Click a path to see its gates and the code at its end. To rank by delay, choose a cell library with timing."
_CELLS_TIMED = "Click a path to see its gates and the code at its end."
_DELAY = "Combinational delay from the library's tables, without wires, clock-to-output, setup and stronger cells: for " \
         "comparing paths, not a clock speed. Usually higher than after real synthesis, which uses stronger cells and " \
         "faster adders."
_DATA = Qt.ItemDataRole.UserRole


def _time(ns):
    return f"{ns:.3f} ns" if ns >= 1 else f"{ns * 1000:.0f} ps"


class PathView(QWidget):
    chosen = pyqtSignal(object)               # estimate.End: a place on a path
    told = pyqtSignal(str)                    # about a gate

    def __init__(self, colors):
        super().__init__()
        self.estimate, self._new, self.path = None, False, None
        self.title = QLabel(HINT)
        self.title.setMinimumWidth(1)
        self.rank = QComboBox(toolTip="What the longest path is")
        self.rank.addItems(["Most gates first", "Slowest first"])
        self.slew = self._spin(" ps", 1, 10000, "Input slew", "How long a change takes where a path starts")
        self.load = self._spin(" fF", 0.1, 10000, "Output load", "What an output port, a memory or a module without "
                                                                 "source is taken to be as a load")
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 3, 6, 3)
        bar.addWidget(self.title, 1)
        bar.addWidget(self.rank)
        self.buffers = QCheckBox("Buffers", checked=True, toolTip=f"Assume a tree of buffers after a cell that drives more "
                                 f"than {BRANCHES} pins, where that is faster. The netlist has none")
        self.assumed = [self.buffers]
        bar.addWidget(self.buffers)
        for text, spin in (("Input slew", self.slew), ("Output load", self.load)):
            label = QLabel(text)
            self.assumed += [label, spin]
            bar.addWidget(label)
            bar.addWidget(spin)
        self.list = QTreeWidget(uniformRowHeights=True, rootIsDecorated=False)
        self.list.setHeaderLabels(["", "Delay", "Cells", "From", "To", "Notes"])
        self.list.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.list.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.list.currentItemChanged.connect(lambda item, _: self._draw(item and item.data(0, _DATA)))
        self.list.itemClicked.connect(lambda item: self.chosen.emit(item.data(0, _DATA).end))
        self.diagram = FlowDiagram(colors)
        self.diagram.box_clicked.connect(self._click)
        self.diagram.menu_at = lambda pos: None
        zoom = QHBoxLayout()
        zoom.setContentsMargins(6, 0, 6, 0)
        self.shown = QLabel()
        self.shown.setMinimumWidth(1)
        zoom.addWidget(self.shown, 1)
        for text, tip, slot in (("−", "Zoom out", lambda: self.diagram.zoom(0.8)),
                                ("+", "Zoom in", lambda: self.diagram.zoom(1.25)),
                                ("Fit", "Show all of it", lambda: Diagram.fit(self.diagram))):
            b = QToolButton(text=text, autoRaise=True, toolTip=tip)
            b.clicked.connect(lambda _, s=slot: s())
            zoom.addWidget(b)
        right = QWidget()
        column = QVBoxLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(zoom)
        column.addWidget(self.diagram, 1)
        both = QSplitter()
        both.addWidget(self.list)
        both.addWidget(right)
        both.setSizes([500, 700])
        self.about = QLabel(wordWrap=True)
        self.about.setContentsMargins(10, 4, 10, 6)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(both, 1)
        column.addWidget(self.about)
        self.rank.currentIndexChanged.connect(self._fill)
        self.slew.valueChanged.connect(self._fill)
        self.load.valueChanged.connect(self._fill)
        self.buffers.toggled.connect(self._fill)
        self.clear()

    @staticmethod
    def _spin(unit, least, most, name, tip):
        spin = QDoubleSpinBox(suffix=unit, decimals=1, minimum=least, maximum=most, toolTip=tip, keyboardTracking=False)
        spin.setAccessibleName(name)
        return spin

    def clear(self):
        self.estimate = self.path = None
        self._new = False
        self.list.clear()
        self.title.setText(HINT)
        self.about.hide()
        for w in (self.rank, *self.assumed):
            w.hide()
        self._draw(None)

    def show_estimate(self, estimate):
        """Its paths are searched for when the tab is visible."""
        library = estimate.library
        if library and not (self.estimate and self.estimate.library is library):
            slew, load = library.assumptions()
            for spin, value in ((self.slew, slew), (self.load, load)):
                spin.blockSignals(True)
                spin.setValue(value * 1000)
                spin.blockSignals(False)
        self.estimate, self._new = estimate, True
        self._timed = bool(library and library.timed())
        self.rank.model().item(1).setEnabled(self._timed)
        self.rank.setItemData(1, "" if self._timed else "Needs a cell library with timing", Qt.ItemDataRole.ToolTipRole)
        if not self._timed and self.rank.currentIndex():
            self.rank.blockSignals(True)
            self.rank.setCurrentIndex(0)
            self.rank.blockSignals(False)
        self.rank.show()
        if self.isVisible():
            self._fill()

    def showEvent(self, event):
        super().showEvent(event)
        if self._new:
            self._fill()

    def _fill(self, _=None):
        if self.estimate is None:
            return
        self._new = False
        e, by_delay = self.estimate, self.rank.currentIndex() == 1
        for w in self.assumed:
            w.setVisible(by_delay)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = e.paths.by_delay(self.slew.value() / 1000, self.load.value() / 1000,
                                     e.library.buffer if self.buffers.isChecked() else None) if by_delay else \
                e.paths.by_cells()
        finally:
            QApplication.restoreOverrideCursor()
        self.list.clear()
        self.list.setColumnHidden(1, not by_delay)
        self.list.headerItem().setText(2, "Cells" if e.library else "Gates")
        number = 0
        for p in found:
            number += not p.missing
            notes = []
            if p.missing:
                notes.append(f"incomplete: no delay for {p.missing} cell{'s' * (p.missing != 1)}")
            if p.outside:
                most = max((s for s in p.steps if s.outside), key=lambda s: s.fanout)
                notes.append(f"beyond the table for {p.outside} cell{'s' * (p.outside != 1)}"
                             + f", which drives {most.fanout} pins" * (most.fanout > 1 and p.outside == 1))
            if p.others:
                notes.append(f"+{p.others:,} bit{'s' * (p.others != 1)}")
            delay = "" if p.delay is None else f"more than {_time(p.delay)}" if p.missing else _time(p.delay)
            item = QTreeWidgetItem(["" if p.missing else str(number), delay, str(len(p.steps)),
                                    p.start.name if p.start else "?", self._name(p.end), "; ".join(notes)])
            item.setData(0, _DATA, p)
            for c in (0, 1, 2):
                item.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            for c, end in ((3, p.start), (4, p.end)):
                item.setToolTip(c, f"{end.name} ({end.kind})" if end else "")
            item.setToolTip(5, item.text(5))
            self.list.addTopLevelItem(item)
        for c in range(6):
            self.list.resizeColumnToContents(c)
            self.list.setColumnWidth(c, min(self.list.columnWidth(c), 260))
        self.title.setText(f"<b>{len(found)}</b> longest path{'s' * (len(found) != 1)} in "
                           f"<b>{html.escape(e.module.path)}</b> ({html.escape(e.module.module)})")
        notes = [_DELAY if by_delay else _CELLS_TIMED if self._timed else _CELLS, _ALL]
        if e.paths.looped:
            notes.append(f"{e.paths.looped:,} gates are in a loop or after one; paths through these are not listed.")
        self.about.setText(" ".join(notes))
        self.about.show()
        if found:
            self.list.setCurrentItem(self.list.topLevelItem(0))
        else:
            self._draw(None)

    @staticmethod
    def _name(end):
        return end.name + ("" if end.kind in ("register", "port") else f" ({end.kind})")

    # ---- the drawing
    def _draw(self, path):
        self.path, self._places = path, {}
        if path is None:
            self.shown.setText("")
            self.diagram.show_contents(Contents([], [], {}, ""))
            return
        nets, boxes, last = {}, [], None

        def box(kind, name, text, pins, end, place):
            i = f"p{len(boxes)}"
            self._places[i] = place
            boxes.append(Box(i, kind, name, text, pins, where=end.where if end else None))

        def pin_in(name):
            return [Pin(name, "in", nets=[last])] if last else []

        def pin_out(name, hint):
            key = f"n{len(nets)}"
            nets[key] = Net(key, "", hint=hint)
            return key, Pin(name, "out", nets=[key])
        start = path.start
        last, out = pin_out("", "")
        box("reg", start.name if start else "?", start.kind if start else "", [out], start, start)
        for s in path.steps:
            before, name = pin_in(s.pin), s.signal.name if s.signal else ""
            last, out = pin_out(s.out, name)
            if not s.edge:
                text = f"drives {s.fanout}"
            else:
                text = ("no delay known" if s.delay is None else f"+{_time(s.delay)}") + \
                    f", drives {s.fanout}" + " by buffers" * bool(s.buffers)
            box("end" if s.edge and s.delay is None else "origin" if s.outside else "gate",
                s.kind.strip("$_"), text, [*before, out], s.signal, s)
        box("reg", path.end.name, path.end.kind, pin_in(""), path.end, path.end)
        text = f"{len(path.steps)} cells" + (f", {_time(path.delay)}" if path.delay is not None else "")
        self.shown.setText(f"{html.escape(start.name if start else '?')} → {html.escape(path.end.name)}: {text}")
        self.diagram.focus = boxes[0].id
        self.diagram.show_contents(Contents(boxes, [], nets))

    def _click(self, box):
        self.diagram.select(box.id)
        place = self._places[box.id]
        if place is None:
            return
        if not hasattr(place, "gate"):
            self.chosen.emit(place)
            return
        if place.signal:
            self.chosen.emit(place.signal)
        self.told.emit(self.describe(place))

    @staticmethod
    def describe(s):
        text = f"<b>{html.escape(s.kind.strip('$_'))}</b>, {s.pin} to {s.out}"
        if s.signal:
            text += f", which is {html.escape(s.signal.name)}"
        text += f"; drives {s.fanout} pin{'s' * (s.fanout != 1)}"
        if s.edge:
            text += f", {s.load * 1000:.1f} fF; " + (
                "the library has no delay for this" if s.delay is None else
                f"{'rises' if s.edge == 'rise' else 'falls'} after {_time(s.delay)}, {_time(s.total)} in all, in "
                f"{_time(s.slew)}" + f", with {s.buffers} buffer{'s' * (s.buffers != 1)} in a row assumed after it" * bool(s.buffers)
                + "; beyond the table, so this is a guess" * s.outside)
        return text + ("" if s.signal else "; made by Yosys, so it has no line of its own")

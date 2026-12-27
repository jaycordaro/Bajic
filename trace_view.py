"""The list of traces: every signal that was traced, with what drives or reads it below."""
import html
from dataclasses import dataclass, field, replace
from pathlib import Path

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication, QHeaderView, QTreeWidget, QTreeWidgetItem

KEPT = 200                                    # traces
_HIT = Qt.ItemDataRole.UserRole
_TEXT, _KIND, _VALUE, _TIME, _LINE, _SCOPE = range(6)


@dataclass
class Trace:
    title: str               # "Drivers of u_tx.sh (2)"
    signal: object           # Hit for the declaration of the signal, or None
    hits: list
    value: str = ""
    time: str = ""
    note: str = ""           # what to be careful about
    details: list = field(default_factory=list)  # (value, time) of each hit, if they have one


def place(hit):
    return f"{Path(hit.where[0]).name}:{hit.where[1]}"


class TraceView(QTreeWidget):
    chosen = pyqtSignal(object)               # Hit

    def __init__(self, font, colors):
        super().__init__(uniformRowHeights=True)
        self.colors = colors
        self.setHeaderLabels(["Signal, and what drives or reads it", "Kind", "Value", "Time", "Line",
                              "Module"])
        self.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.setColumnWidth(_TEXT, 520)
        self.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.code_font = QFont(font)
        self.code_font.setPointSizeF(self.font().pointSizeF())
        self.currentItemChanged.connect(self._choose)
        self.itemClicked.connect(self._choose)            # again, after moving elsewhere

    def clear(self):
        self.blockSignals(True)
        super().clear()
        self.blockSignals(False)

    def add(self, trace, go=True):
        """Add a Trace at the end, and go to the place found if there is just one and `go`."""
        top = QTreeWidgetItem([trace.title + (f"; {trace.note}" if trace.note else ""), "",
                               trace.value, trace.time, "", ""])
        bold = QFont(self.font())
        bold.setBold(True)
        top.setFont(_TEXT, bold)
        top.setToolTip(_TEXT, html.escape(top.text(_TEXT)))
        if trace.note:
            top.setForeground(_TEXT, self.colors["hot"])
        if trace.signal:
            self._place(top, trace.signal)
        for i, hit in enumerate(trace.hits):
            item = QTreeWidgetItem([hit.text, hit.kind, *(trace.details[i] if trace.details else ())])
            item.setFont(_TEXT, self.code_font)
            item.setToolTip(_TEXT, html.escape(f"{hit.signal}\n{hit.text}"))
            self._place(item, hit)
            top.addChild(item)
        self.blockSignals(True)
        self.addTopLevelItem(top)
        while self.topLevelItemCount() > KEPT:
            self.takeTopLevelItem(0)
        top.setExpanded(True)
        self.setCurrentItem(top)
        self.blockSignals(False)
        for column in range(_KIND, _SCOPE + 1):
            self.resizeColumnToContents(column)
        # Make room for the list now: the source pane scrolls to a line by its current height.
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
        self.scrollToItem(top, QTreeWidget.ScrollHint.PositionAtTop)
        if go and len(trace.hits) == 1:
            self.setCurrentItem(top.child(0))

    def _place(self, item, hit):
        item.setData(0, _HIT, hit)
        item.setText(_LINE, place(hit))
        item.setText(_SCOPE, hit.module.path)

    def follow(self, design):
        """Keep the list for a design that was read again: find the lines where they are now."""
        files = {}

        def moved(hit):
            file, line = hit.where
            if file not in files:
                try:
                    text = Path(file).read_text("utf-8", "replace")
                except OSError:
                    text = ""
                files[file] = [t.strip() for t in text.splitlines()]
            lines, module = files[file], design.find(hit.module.path)
            same = [i for i, t in enumerate(lines, 1) if t == hit.text]
            if module is None or not same:
                return None
            return replace(hit, module=module, where=(file, min(same, key=lambda i: abs(i - line))))

        def update(item):
            old = item.data(0, _HIT)
            if old is not None:
                hit = moved(old)
                if hit:
                    self._place(item, hit)
                else:
                    item.setData(0, _HIT, None)
                    item.setToolTip(_TEXT, "This is no longer in the source")
                    for column in range(self.columnCount()):
                        item.setForeground(column, self.colors["dim"])
            for i in range(item.childCount()):
                update(item.child(i))
        for i in range(self.topLevelItemCount()):
            update(self.topLevelItem(i))

    def _choose(self, item, _=None):
        if item is not None and item.data(0, _HIT) is not None:
            self.chosen.emit(item.data(0, _HIT))

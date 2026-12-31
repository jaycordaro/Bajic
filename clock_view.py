"""The tab with the clocks of the design, and the signals that go from one to another."""
import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSplitter,
                             QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import theme
from clocks import BAD, CHECK, OK, RELATED
from trace_view import place

_DATA = Qt.ItemDataRole.UserRole
_FROM, _TO, _HOW, _LINE, _INSIDE = range(5)
_MARK = {BAD: "✕", CHECK: "!", RELATED: "≈", OK: "✓"}
_HOW_MADE = {"input": "", "register": "divided by a register", "logic": "made by logic",
             "no source": "from an instance without source", "simulation": "made by the testbench",
             "undriven": "nothing drives it"}
_ABOUT = ("Click a line to show the register that samples the signal, or its first column for where the signal "
          "comes from.")


def swatch(color):
    pixels = QPixmap(12, 12)
    pixels.fill(color)
    return QIcon(pixels)


def recolor(tree, swap):
    """Give the rows of a tree new colours; `swap` is from theme.change()."""
    todo = [tree.invisibleRootItem()]
    while todo:
        item = todo.pop()
        for c in range(tree.columnCount()):
            if item.data(c, Qt.ItemDataRole.ForegroundRole) is not None:
                new = swap.get(item.foreground(c).color().rgba())
                if new:
                    item.setForeground(c, new)
            if not item.icon(c).isNull():
                new = swap.get(item.icon(c).pixmap(12, 12).toImage().pixelColor(5, 5).rgba())
                if new:
                    item.setIcon(c, swatch(new))
        todo += [item.child(i) for i in range(item.childCount())]


def split(source, target):
    """(path that holds both, the rest of each)."""
    a, b = source.split("."), target.split(".")
    n = 0
    while n < min(len(a), len(b)) - 1 and a[n] == b[n]:
        n += 1
    return ".".join(a[:n]), ".".join(a[n:]), ".".join(b[n:])


class ClockView(QWidget):
    wanted = Signal()                     # find the clocks
    chosen = Signal(object, bool)         # Crossing, whether to show where it comes from
    clock_chosen = Signal(object)         # Domain

    def __init__(self, colors):
        super().__init__()
        self.colors, self.clocks = colors, None
        self.start = QWidget()
        find = QPushButton("Find clocks and crossings")
        find.clicked.connect(self.wanted)
        row = QHBoxLayout(self.start)
        row.addStretch(1)
        row.addWidget(find)
        row.addStretch(1)

        self.title = QLabel()
        self.title.setMinimumWidth(1)
        self.only = QCheckBox("Only those to look at")
        self.only.toggled.connect(self._fill)
        self.domains = self._tree(["Clock", "Register bits", "Memory bits", "Notes"])
        self.domains.setRootIsDecorated(False)
        self.domains.itemClicked.connect(lambda i: self.clock_chosen.emit(i.data(0, _DATA)))
        self.list = self._tree(["From", "To", "How it crosses", "Line", "Inside"])
        self.list.itemClicked.connect(self._choose)
        self.list.currentItemChanged.connect(self._explain)
        self.about = QLabel(_ABOUT, textFormat=Qt.TextFormat.RichText, wordWrap=True)
        self.about.setContentsMargins(10, 4, 10, 6)
        both = QSplitter()
        both.addWidget(self.domains)
        both.addWidget(self.list)
        both.setStretchFactor(0, 1)
        both.setStretchFactor(1, 3)
        both.setSizes([400, 1000])
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 4, 10, 4)
        bar.addWidget(self.title, 1)
        bar.addWidget(self.only)
        found = QWidget()
        column = QVBoxLayout(found)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(both, 1)
        column.addWidget(self.about)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.start)
        self.pages.addWidget(found)
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.addWidget(self.pages)

    @staticmethod
    def _tree(titles):
        tree = QTreeWidget(uniformRowHeights=True)
        tree.setHeaderLabels(titles)
        tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        tree.setFrameShape(QTreeWidget.Shape.NoFrame)
        return tree

    def clear(self):
        self.clocks = None
        self.domains.clear()
        self.list.clear()
        self.pages.setCurrentIndex(0)

    def show_clocks(self, clocks):
        self.clocks = clocks
        self.domains.clear()
        for d in clocks.domains:
            notes = [_HOW_MADE[d.how]]
            if d.parents:
                notes.append("from " + ", ".join(p.name for p in d.parents))
            if d.gated:
                notes.append("gated for some")
            if len(d.edges) > 1:
                notes.append("both edges")
            elif "falling" in d.edges:
                notes.append("falling edge")
            item = QTreeWidgetItem([d.name, f"{d.bits:,}", f"{d.memory:,}" if d.memory else "",
                                    ", ".join(filter(None, notes))])
            item.setIcon(0, swatch(theme.domain(self.colors, d.number)))
            item.setData(0, _DATA, d)
            for c in (1, 2):
                item.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.domains.addTopLevelItem(item)
        for c in range(4):
            self.domains.resizeColumnToContents(c)
        self._fill()
        self.pages.setCurrentIndex(1)

    def summary(self):
        found = self.clocks.crossings
        look = sum(c.status in (BAD, CHECK) for c in found)
        n = len(self.clocks.domains)
        text = f"{n} clock{'s' * (n != 1)}, "
        between = sum(c.start is not None for c in found)
        text += f"{between:,} crossing{'s' * (between != 1)} between them" if n > 1 else "no crossings"
        if between:
            text += f", {look:,} to look at" if look else ", none to look at"
        return text

    def _fill(self):
        if self.clocks is None:
            return
        text = f"<b>{self.summary()}</b>"
        if self.clocks.skipped:
            text += f"; {self.clocks.skipped:,} more to or from testbench code not listed"
        self.title.setText(text)
        self.list.clear()
        groups = {}
        for c in self.clocks.crossings:
            if not self.only.isChecked() or c.status in (BAD, CHECK):
                groups.setdefault((c.start, c.end), []).append(c)
        bold = QFont(self.font())
        bold.setBold(True)
        for (start, end), found in groups.items():
            look = sum(c.status in (BAD, CHECK) for c in found)
            note = f"{len(found):,}" + (f", {look:,} to look at" if look else "")
            top = QTreeWidgetItem([start.name if start else "Inputs of the design", end.name, note])
            if start:
                top.setIcon(_FROM, swatch(theme.domain(self.colors, start.number)))
            top.setIcon(_TO, swatch(theme.domain(self.colors, end.number)))
            for c in (_FROM, _TO, _HOW):
                top.setFont(c, bold)
            for c in found:
                inside, a, b = split(c.source, c.target)
                how = f"{_MARK[c.status]}  {c.what}"
                if c.count > 1:
                    how += f", {c.count:,} register bits"
                item = QTreeWidgetItem([a, b, how, place(c.hit), inside])
                item.setData(0, _DATA, c)
                item.setToolTip(_FROM, html.escape(c.source))
                item.setToolTip(_TO, html.escape(c.target))
                item.setToolTip(_HOW, html.escape(c.why))
                color = {BAD: "bad", CHECK: "hot", RELATED: "dim", OK: "rtl_edge"}[c.status]
                item.setForeground(_HOW, QColor(self.colors[color]))
                top.addChild(item)
            self.list.addTopLevelItem(top)
            top.setExpanded(bool(look) or len(groups) == 1 or len(found) <= 12)
        for c in range(5):
            self.list.resizeColumnToContents(c)
            self.list.setColumnWidth(c, min(self.list.columnWidth(c) + 10, 420))
        self.about.setText(_ABOUT)

    def _explain(self, item, _=None):
        c = item.data(0, _DATA) if item is not None else None
        self.about.setText(html.escape(c.why) if c is not None and c.why else _ABOUT)

    def _choose(self, item, column):
        c = item.data(0, _DATA)
        if c is not None:
            self.chosen.emit(c, column == _FROM)

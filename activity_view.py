"""The tab that shows how much signals change in a recording: those that never do, the busiest ones, and
registers that are clocked for nothing."""
import html
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QLabel, QMenu, QPushButton, QSplitter,
                             QStackedWidget, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

import theme
from activity import CONSTANT, FOLLOWS, PARTLY, SOURCE
from clock_view import swatch
from trace_view import place

_DATA = Qt.ItemDataRole.UserRole
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
MOST = 500                   # rows in one list, or in one group of it
_GROUPS = {SOURCE: ("Look at these first", "Nothing else that never changes explains them"),
           PARTLY: ("Some bits never change", "Such as the upper bits of a counter that is wider than needed"),
           FOLLOWS: ("Follow from others", "What they are computed from, or what lets them change, stays the same"),
           CONSTANT: ("Constants in the code", "")}
_ABOUT = {
    "stuck": "Signals that never go from 0 to 1 or back in this recording. Another test may still use them.",
    "busy": "Toggles are bits that change. The rate is per bit and clock cycle: 50% is random data, a counter's "
            "lowest bit has 100%.",
    "idle": "Registers that were clocked although their value stayed the same. Where the code writes them under a "
            "condition, synthesis can make a clock gate from it; the others need an enable first."}


@dataclass(frozen=True)
class Step:
    """A step of the scale that colours the diagram."""
    heat: int
    name: str
    below: float             # toggles per bit and clock cycle
    label = "Activity"

    @property
    def number(self):
        return self.heat


STEPS = [Step(0, "nothing changes", 0), Step(1, "below 1% per bit and cycle", 0.01), Step(2, "1 to 5%", 0.05),
         Step(3, "5 to 20%", 0.2), Step(4, "20% or more", float("inf"))]


def step(rate):
    return STEPS[0] if not rate else next(s for s in STEPS[1:] if rate < s.below)


def percent(part):
    if part is None:
        return ""
    if 0 < part < 0.001:
        return "<0.1%"
    return "100%" if part == 1 else f"{min(part, 0.999) if part < 1 else part:.1%}"


def _inside(path, module):
    return path[len(module) + 1:] if path.startswith(module + ".") else path


class ActivityView(QWidget):
    wanted = Signal()                     # read the recording, again if it was read before
    chosen = Signal(object, object, str)  # symbol, tracing.Hit or None, a line about it
    module_chosen = Signal(str)           # path of an instance

    def __init__(self, colors):
        super().__init__()
        self.colors, self.activity, self.module = colors, None, ""
        self.fill_menu = lambda menu, symbol: None           # set by the window
        self.start = QWidget()
        find = QPushButton("Find how much signals change")
        find.clicked.connect(self.wanted)
        row = QHBoxLayout(self.start)
        row.addStretch(1)
        row.addWidget(find)
        row.addStretch(1)

        self.title = QLabel()
        self.title.setMinimumWidth(1)
        self.part = QCheckBox("Between cursors 1 and 2")
        self.part.setToolTip("Look only at the time between Cursor 1 and Cursor 2 of the waves, for "
                             "example to leave out the reset")
        self.again = QPushButton("Update")
        self.again.setToolTip("Read the recording again, for the time chosen now")
        self.again.clicked.connect(self.wanted)
        self.modules = self._tree(["Instance", "Toggles", "Rate", "Clocking used", "Never change"], (1, 2, 3, 4))
        self.modules.headerItem().setToolTip(2, "Toggles per bit and clock cycle")
        self.modules.headerItem().setToolTip(3, "The part of the clock edges that changed a register. A low one "
                                                "in a large module: gate the clock of all of it")
        self.modules.headerItem().setToolTip(4, "Signals that never change, of all its signals")
        self.modules.setRootIsDecorated(False)
        self.modules.itemClicked.connect(self._choose_module)
        self.stuck = self._tree(["Signal", "Value", "Why", "Follow from it", "Inside"], (3,))
        self.stuck.headerItem().setToolTip(3, "Other signals that never change because of this one alone")
        self.busy = self._tree(["Signal", "Bits", "Toggles", "Rate", "Share", "Inside"], (1, 2, 3, 4))
        self.busy.headerItem().setToolTip(4, "Of all toggles in the design, without clocks")
        self.busy.setRootIsDecorated(False)
        self.idle = self._tree(["Register", "Bits", "Clocking used", "Could save", "Written", "Line", "Inside"],
                               (1, 2, 3))
        self.idle.headerItem().setToolTip(2, "The part of its clock edges that changed it")
        self.idle.headerItem().setToolTip(3, "Clock edges that did nothing, times bits, as a part of all register "
                                             "clocking in the design")
        self.idle.setRootIsDecorated(False)
        self.only = QCheckBox("Only those without an enable")
        self.only.toggled.connect(self._fill_idle)
        self.lists = QTabWidget()
        self.lists.setDocumentMode(True)
        for tree in (self.stuck, self.busy, self.idle):
            tree.itemClicked.connect(self._choose)
            tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            tree.customContextMenuRequested.connect(lambda at, t=tree: self._menu(t, at))
            self.lists.addTab(tree, "")
        self.stuck.currentItemChanged.connect(lambda *_: self._explain())
        self.lists.currentChanged.connect(lambda _: self._explain())
        self.about = QLabel(textFormat=Qt.TextFormat.RichText, wordWrap=True)
        self.about.setContentsMargins(10, 4, 10, 6)
        both = QSplitter()
        both.addWidget(self.modules)
        both.addWidget(self.lists)
        both.setStretchFactor(0, 1)
        both.setStretchFactor(1, 2)
        both.setSizes([600, 1000])
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 4, 10, 4)
        bar.addWidget(self.title, 1)
        self.everything = QPushButton("Show all instances")
        self.everything.clicked.connect(lambda: self._only_module(""))
        for w in (self.everything, self.only, self.part, self.again):
            bar.addWidget(w)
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
    def _tree(titles, numbers):
        tree = QTreeWidget(uniformRowHeights=True)
        tree.setHeaderLabels(titles)
        tree.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        tree.setFrameShape(QTreeWidget.Shape.NoFrame)
        tree.numbers = numbers
        return tree

    def clear(self):
        self.activity, self.module = None, ""
        for tree in (self.modules, self.stuck, self.busy, self.idle):
            tree.clear()
        self.pages.setCurrentIndex(0)

    def show_activity(self, activity, time_text):
        if activity is self.activity:
            return
        self.activity, self.module = activity, ""
        self.span = f"{time_text(activity.start)} to {time_text(activity.end)}"
        rows = []
        for p in activity.modules:
            item = self._row(self.modules, [p.path, f"{p.toggles:,}", percent(p.rate), percent(p.used),
                                            f"{p.stuck:,} of {p.signals:,}"], p.path)
            item.setToolTip(0, html.escape(f"{p.path} ({p.module})"))
            if p.rate is not None:
                item.setIcon(0, swatch(theme.mark(self.colors, step(p.rate))))
            rows.append(item)
        self.modules.clear()
        self.modules.addTopLevelItems(rows)
        self._fit(self.modules)
        self._fill()
        self._explain()
        self.pages.setCurrentIndex(1)

    def summary(self):
        a = self.activity
        first = sum(s.kind == SOURCE for s in a.stuck)
        whole = sum(s.kind != PARTLY for s in a.stuck)
        text = f"{whole:,} signal{'s' * (whole != 1)} never change{'s' * (whole == 1)}"
        text += f", {first:,} to look at first" if first else ""
        if a.clocked:
            text += f"; registers used {percent(1 - sum(i.saved for i in a.idle) / a.clocked)} of their clocking"
        return text

    # ---- rows
    def _row(self, tree, texts, data=None):
        item = QTreeWidgetItem(texts)
        item.setData(0, _DATA, data)
        for c in tree.numbers:
            item.setTextAlignment(c, _RIGHT)
        return item

    def _fit(self, tree):
        for c in range(tree.columnCount()):
            tree.resizeColumnToContents(c)
            tree.setColumnWidth(c, min(tree.columnWidth(c) + 10, 420))

    def _mine(self, found):
        return [f for f in found if not self.module or f.item.module == self.module]

    def _more(self, rows, count):
        """Say what is left out of a long list."""
        if count > MOST:
            item = QTreeWidgetItem([f"and {count - MOST:,} more"])
            item.setForeground(0, QColor(self.colors["dim"]))
            rows.append(item)
        return rows

    def _only_module(self, path):
        self.module = path
        if not path:
            self.modules.setCurrentItem(None)
        self._fill()

    def _fill(self):
        a = self.activity
        text = f"<b>{html.escape(self.summary())}</b>; {html.escape(self.span)}"
        if self.module:
            text = f"<b>{html.escape(self.module)}</b>, without the instances in it; {html.escape(self.span)}"
        if a.missing:
            text += f"; {a.missing:,} signal{'s' * (a.missing != 1)} not recorded"
        self.title.setText(text)
        self.everything.setVisible(bool(self.module))
        self._fill_stuck()
        self._fill_busy()
        self._fill_idle()

    def _fill_stuck(self):
        self.stuck.clear()
        bold = QFont(self.font())
        bold.setBold(True)
        stuck = self._mine(self.activity.stuck)
        for kind, (title, why) in _GROUPS.items():
            found = [s for s in stuck if s.kind == kind]
            if not found:
                continue
            top = self._row(self.stuck, [f"{title} ({len(found):,})", "", why, "", ""])
            top.setFont(0, bold)
            top.setForeground(2, QColor(self.colors["dim"]))
            rows = []
            for s in found[:MOST]:
                row = self._row(self.stuck, [_inside(s.name, s.item.module), s.value, s.why,
                                             f"{s.followers:,}" if s.followers else "", s.item.module], s)
                row.setToolTip(0, html.escape(s.name))
                row.setToolTip(2, html.escape(s.why))
                if "X" in s.value.split(",")[0] and not s.value.startswith("X,") or "Z" in s.value:
                    row.setForeground(1, QColor(self.colors["bad"]))
                rows.append(row)
            top.addChildren(self._more(rows, len(found)))
            self.stuck.addTopLevelItem(top)
            top.setExpanded(kind == SOURCE or len(found) <= 12)
        self._fit(self.stuck)
        self.lists.setTabText(0, f"Never change ({sum(s.kind != PARTLY for s in stuck):,})")

    def _fill_busy(self):
        self.busy.clear()
        found = [i for i in self.activity.busy if not self.module or i.module == self.module]
        rows = []
        for i in found[:MOST]:
            row = self._row(self.busy, [_inside(i.path, i.module), f"{i.bits:,}", f"{i.toggles:,}", percent(i.rate),
                                        percent(i.toggles / self.activity.toggles), i.module], i)
            row.setToolTip(0, html.escape(i.path))
            if i.restless:
                row.setForeground(3, QColor(self.colors["hot"]))
                row.setToolTip(3, "It changes more than once in a clock cycle")
            rows.append(row)
        self.busy.addTopLevelItems(self._more(rows, len(found)))
        self._fit(self.busy)
        self.lists.setTabText(1, f"Busiest ({len(found):,})")

    def _fill_idle(self):
        if self.activity is None:
            return
        self.idle.clear()
        found = [i for i in self._mine(self.activity.idle) if not (self.only.isChecked() and i.enabled)]
        rows = []
        for i in found[:MOST]:
            row = self._row(self.idle, [
                _inside(i.name, i.item.module), f"{i.bits:,}", percent(i.used), percent(i.saved / self.activity.clocked),
                "under a condition" if i.enabled else "every cycle", place(i.hit), i.item.module], i)
            row.setToolTip(0, html.escape(i.name))
            rows.append(row)
        self.idle.addTopLevelItems(self._more(rows, len(found)))
        self._fit(self.idle)
        self.lists.setTabText(2, f"Clock gating ({len(found):,})")

    # ---- clicks
    def _explain(self):
        tree = self.lists.currentWidget()
        self.only.setVisible(tree is self.idle)
        item = self.stuck.currentItem() if tree is self.stuck else None
        s = item.data(0, _DATA) if item is not None else None
        name = {self.stuck: "stuck", self.busy: "busy", self.idle: "idle"}[tree]
        self.about.setText(html.escape(s.why if s is not None else _ABOUT[name]))

    def _choose_module(self, item):
        path = item.data(0, _DATA)
        self._only_module(path)
        self.module_chosen.emit(path)

    def _choose(self, item):
        found = item.data(0, _DATA)
        if found is None:
            return
        tree = self.lists.currentWidget()
        if tree is self.stuck:
            self.chosen.emit(found.item.symbol, None, f"{found.name}: {found.value}. {found.why}")
        elif tree is self.busy:
            rate = f", {percent(found.rate)} per bit and clock cycle" if found.rate is not None else ""
            self.chosen.emit(found.symbol, None, f"{found.path}: {found.toggles:,} toggles{rate}")
        else:
            self.chosen.emit(found.item.symbol, found.hit,
                             f"{found.name}: changed by {percent(found.used)} of {found.edges:,} clock edges")

    def _menu(self, tree, at):
        item = tree.itemAt(at)
        found = item.data(0, _DATA) if item is not None else None
        if found is not None:
            menu = QMenu(self)
            self.fill_menu(menu, getattr(found, "item", found).symbol)
            menu.exec(tree.viewport().mapToGlobal(at))

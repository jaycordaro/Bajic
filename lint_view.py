"""The tab with the mistakes that lint.py found, and the colours for them in the diagram."""
import html
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QStackedWidget,
                             QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from lint import BAD, CHECK, NOTE, RULES
from trace_view import place

_DATA = Qt.ItemDataRole.UserRole
_WHAT, _NAME, _LINE, _INSIDE, _BY, _CODE = range(6)
MOST = 500                   # rows for one kind of finding
_ABOUT = "Click a line to show the code, and the signal or the instance in the diagram."


@dataclass(frozen=True)
class Level:
    """How serious something is, for the diagram."""
    number: int
    name: str
    tone: str                # its colour in theme.py
    mark: str
    label = "Lint"


LEVELS = {BAD: Level(0, "wrong", "bad", "✕"), CHECK: Level(1, "to look at", "logic_edge", "!"),
          NOTE: Level(2, "only notes", "value", "·")}


def badge(findings):
    """(text, lines for the tooltip) for a box."""
    if not findings:
        return "", []
    worst = findings[0].status                   # they are sorted
    count = sum(f.status == worst for f in findings)
    lines = [f"{LEVELS[f.status].mark} {f.name + ': ' if f.name else ''}{f.what}" for f in findings[:6]]
    if len(findings) > 6:
        lines.append(f"and {len(findings) - 6:,} more")
    return f"{count:,}", lines


class LintView(QWidget):
    wanted = Signal()                     # look for mistakes
    chosen = Signal(object)               # Finding

    def __init__(self, colors):
        super().__init__()
        self.colors, self.lint = colors, None
        self.verilator = ""                       # what became of it
        self.start = QWidget()
        find = QPushButton("Check the structure")
        find.clicked.connect(self.wanted)
        row = QHBoxLayout(self.start)
        row.addStretch(1)
        row.addWidget(find)
        row.addStretch(1)

        self.title = QLabel()
        self.title.setMinimumWidth(1)
        self.only = QCheckBox("Without notes")
        self.only.setToolTip("Leave out what is never read")
        self.only.toggled.connect(self._fill)
        self.list = QTreeWidget(uniformRowHeights=True)
        self.list.setHeaderLabels(["Finding", "Signal", "Line", "Inside", "Found by", "Code"])
        self.list.header().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.list.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.list.itemClicked.connect(self._choose)
        self.list.currentItemChanged.connect(self._explain)
        self.about = QLabel(_ABOUT, textFormat=Qt.TextFormat.RichText, wordWrap=True)
        self.about.setContentsMargins(10, 4, 10, 6)
        self.about.setOpenExternalLinks(True)
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 4, 10, 4)
        bar.addWidget(self.title, 1)
        bar.addWidget(self.only)
        found = QWidget()
        column = QVBoxLayout(found)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(self.list, 1)
        column.addWidget(self.about)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.start)
        self.pages.addWidget(found)
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.addWidget(self.pages)

    def clear(self):
        self.lint = None
        self.list.clear()
        self.pages.setCurrentIndex(0)

    def show_lint(self, lint, verilator=""):
        """`verilator`: a line about it for the title."""
        self.lint, self.verilator = lint, verilator
        self._fill()
        self.pages.setCurrentIndex(1)

    def summary(self):
        count = {s: sum(f.status == s for f in self.lint.findings) for s in LEVELS}
        if not self.lint.findings:
            return "Nothing found"
        return f"{count[BAD]:,} wrong, {count[CHECK]:,} to look at, {count[NOTE]:,} " \
               f"note{'s' * (count[NOTE] != 1)}"

    def _fill(self):
        if self.lint is None:
            return
        notes = [f"<b>{self.summary()}</b>"]
        if self.lint.broken:
            names = sorted(self.lint.broken)
            shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
            notes.append(html.escape(f"not everything is checked in {shown}, which has errors"))
        if self.lint.skipped:
            notes.append(html.escape("the testbench code in " + ", ".join(self.lint.skipped[:3])
                                     + " is left out"))
        if self.lint.incomplete:
            notes.append("the design is too large to find all loops")
        notes.append(html.escape(self.verilator))
        self.title.setText("; ".join(filter(None, notes)))
        self.list.clear()
        groups = {}
        for f in self.lint.findings:
            if f.status != NOTE or not self.only.isChecked():
                groups.setdefault(f.rule, []).append(f)
        bold = QFont(self.font())
        bold.setBold(True)
        for rule in RULES:
            found = groups.get(rule, [])
            if not found:
                continue
            top = QTreeWidgetItem([f"{rule} ({len(found):,})"])
            top.setFont(_WHAT, bold)
            for f in found[:MOST]:
                level = LEVELS[f.status]
                inside = "".join(f.paths[:1]) + (f" and {len(f.paths) - 1:,} more" if len(f.paths) > 1 else "")
                by = " + ".join(["Bajic"] * f.by_us + ["Verilator " + ", ".join(f.verilator)] * bool(f.verilator))
                name = f.name or (f.boxes[0][len(f.paths[0]) + 1:] if f.boxes else "")
                item = QTreeWidgetItem([f"{level.mark}  {f.what}", name, place(f.hit), inside, by, f.hit.text])
                item.setData(0, _DATA, f)
                item.setForeground(_WHAT, QColor(self.colors[level.tone]))
                item.setToolTip(_WHAT, html.escape(f.why))
                item.setToolTip(_INSIDE, "<br>".join(html.escape(p) for p in f.paths[:30]))
                top.addChild(item)
            if len(found) > MOST:
                top.addChild(QTreeWidgetItem([f"and {len(found) - MOST:,} more"]))
            self.list.addTopLevelItem(top)
            top.setExpanded(found[0].status != NOTE or len(found) <= 12 or len(groups) == 1)
        for c in range(6):
            self.list.resizeColumnToContents(c)
            self.list.setColumnWidth(c, min(self.list.columnWidth(c) + 10, 420))
        self.about.setText(_ABOUT)

    def _explain(self, item, _=None):
        f = item.data(0, _DATA) if item is not None else None
        if f is None:
            self.about.setText(_ABOUT)
            return
        links = ", ".join(f'<a href="https://verilator.org/warn/{c}">{c}</a>' for c in f.verilator if c.isupper())
        self.about.setText(html.escape(f.why) + (f" In Verilator's manual: {links}" if links else ""))

    def _choose(self, item):
        f = item.data(0, _DATA)
        if f is not None:
            self.chosen.emit(f)

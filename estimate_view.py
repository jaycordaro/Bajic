"""The panel below the source with the estimates for a module."""
import html

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QMenu, QToolButton, QTreeWidget,
                             QTreeWidgetItem, QVBoxLayout, QWidget)

_ABOUT = ("Gates are NAND, NOR and NOT. Useful to compare modules or versions; depth leaves out wires "
          "and cell sizes, so it is not a clock speed.")
_ABOUT_CELLS = ("The smallest cell for each function, without buffers for long wires, clock tree or timing "
                "goals, so a real chip needs more. Depth is not a clock speed.")
UTILIZATION = 0.7                             # the part of a placed block that cells usually fill


class EstimateView(QWidget):
    chosen = Signal(object)               # estimate.End
    library_wanted = Signal()
    library_dropped = Signal()
    paths_wanted = Signal()

    def __init__(self):
        super().__init__()
        self.title = QLabel()
        self.title.setMinimumWidth(1)
        close = QToolButton(text="✕", autoRaise=True, toolTip="Close the estimates")
        close.clicked.connect(self.hide)
        self.paths = QToolButton(text="Longest paths", autoRaise=True, toolTip="List the longest paths between registers")
        self.paths.clicked.connect(self.paths_wanted)
        self.library = QToolButton(text="Cell library ▾", autoRaise=True,
                                   toolTip="Estimate the area with the cells of a chip process",
                                   popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        self.library.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        menu = QMenu(self.library)
        menu.addAction("Choose .lib files…", self.library_wanted.emit)
        self.simple = menu.addAction("Use simple gates", self.library_dropped.emit)
        self.library.setMenu(menu)
        self.list = QTreeWidget(rootIsDecorated=False, uniformRowHeights=True)
        self.list.setColumnCount(2)
        self.list.setHeaderHidden(True)
        self.list.setFrameShape(QTreeWidget.Shape.NoFrame)
        self.list.itemExpanded.connect(lambda _: self.list.resizeColumnToContents(0))
        self.list.itemClicked.connect(self._choose)
        self.list.itemActivated.connect(self._choose)
        self.about = QLabel(textFormat=Qt.TextFormat.RichText, wordWrap=True)
        self.about.setContentsMargins(10, 4, 10, 6)
        bar = QHBoxLayout()
        bar.setContentsMargins(10, 4, 6, 4)
        bar.addWidget(self.title, 1)
        bar.addWidget(self.paths)
        bar.addWidget(self.library)
        bar.addWidget(close)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(self.list, 1)
        column.addWidget(self.about)
        self.module = None                    # of the estimates shown
        self.hide()

    def clear(self):
        self.list.clear()
        self.hide()

    def show_estimate(self, e):
        self.module = e.module
        self.list.clear()
        self.list.setRootIsDecorated(bool(e.library))
        self.simple.setEnabled(bool(e.library))
        self.title.setText(f"Estimates for <b>{html.escape(e.module.path)}</b> "
                           f"({html.escape(e.module.module)})")
        self._row("Register bits", f"{e.registers:,}")
        if e.latches:
            self._row("Latch bits", f"{e.latches:,}")
        if e.memory:
            self._row("Memory bits", f"{e.memory:,}, not counted as registers or gates")
        if e.library:
            self._row("Cell area", f"{e.square:,.0f} µm², with registers")
            self._row("Placed area", f"about {e.square / UTILIZATION:,.0f} µm², if cells fill "
                                     f"{UTILIZATION:.0%} of it")
            total = f"{sum(n for _, n, _ in e.cells):,}"
            if e.adders:
                total += f", with {e.adders:,} full adder{'s' * (e.adders != 1)}"
            cells = self._row("Cells", total)
            for name, n, area in e.cells:
                shown = name if name in e.library.cells else f"{name} (not in the library)"
                cells.addChild(QTreeWidgetItem([shown, f"{n:,} × {area / n:,.2f} = {area:,.0f} µm²"]))
        else:
            self._row("Gates", f"{e.gates:,}")
        size = f"about {e.area:,.0f}, with registers"
        if round(e.gated_area) != round(e.area):
            size += f"; {e.gated_area:,.0f} with clock gating"
        self._row("NAND2 equivalents", size)
        if e.depth is None:
            self._row("Depth", "not measured, because the gates form a loop")
        else:
            unit = "cell" if e.library else "gate"
            self._row("Depth", f"{e.depth:,} {unit}{'s' * (e.depth != 1)}")
        for label, end in (("Deepest path from", e.start), ("to", e.end)):
            if end:
                self._row(label, f"{end.name} ({end.kind})", end)
        notes = [f"Cells of {e.library.name}. {_ABOUT_CELLS}" if e.library else _ABOUT]
        if e.replaced:
            notes.append(f"The library has no cell for {e.replaced:,} of them; their area is a guess.")
        if e.missing:
            notes.append(f"Not counted, no source: {', '.join(e.missing)}.")
        if e.note:
            notes.append(e.note[0].upper() + e.note[1:] + ".")
        self.about.setText(html.escape(" ".join(notes)))
        self.list.resizeColumnToContents(0)
        self.show()
        # Make room now: the source pane scrolls to a line by its current height.
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)

    def _row(self, label, text, end=None):
        item = QTreeWidgetItem([label, text])
        if end:
            item.setData(0, Qt.ItemDataRole.UserRole, end)
            item.setForeground(1, self.palette().link())
            item.setToolTip(1, "Show it in the source and the diagram")
        else:
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        self.list.addTopLevelItem(item)
        return item

    def _choose(self, item, _=None):
        end = item.data(0, Qt.ItemDataRole.UserRole)
        if end is not None:
            self.chosen.emit(end)

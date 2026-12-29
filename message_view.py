"""The panel at the bottom: the traces made so far, a log of everything that was done, the waves,
the flow of a value through time, the clocks, and how much signals change."""
import html
import re
from datetime import datetime

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QTabWidget, QToolButton, QWidget

from trace_view import TraceView

LINES = 10000                                 # kept in the console


class Status(QLabel):
    """The label in the status bar. What it says is passed on, without formatting."""
    said = pyqtSignal(str)

    def setText(self, text):
        super().setText(text)
        plain = " ".join(html.unescape(re.sub(r"</?b>", "", text)).split())
        if plain:
            self.said.emit(plain)

    def set_only(self, text):
        """For what is in the log already."""
        super().setText(text)


class MessageView(QTabWidget):
    cleared = pyqtSignal(object)              # the tab that was emptied

    def __init__(self, font, colors, waves, flow, clocks, activity):
        super().__init__()
        self.colors, self._last = colors, None
        self.setDocumentMode(True)
        self.traces = TraceView(font, colors)
        self.console = QPlainTextEdit(readOnly=True)
        self.console.setMaximumBlockCount(LINES)
        self.console.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.console.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        small = QFont(font)
        small.setPointSizeF(self.traces.font().pointSizeF())
        self.console.setFont(small)
        self.addTab(self.traces, "Trace")
        self.addTab(self.console, "Console")
        self.waves = waves
        self.addTab(waves, "Waves")
        self.flow = flow
        self.addTab(flow, "Flow")
        self.clocks = clocks
        self.addTab(clocks, "Clocks")
        self.activity = activity
        self.addTab(activity, "Activity")
        self.setCurrentWidget(self.console)
        corner = QWidget()
        row = QHBoxLayout(corner)
        row.setContentsMargins(0, 0, 6, 0)
        clear = QToolButton(text="Clear", autoRaise=True, toolTip="Empty the tab that is shown")
        clear.clicked.connect(self._clear)
        close = QToolButton(text="✕", autoRaise=True, toolTip="Hide this panel")
        close.clicked.connect(self.hide)
        row.addWidget(clear)
        row.addWidget(close)
        self.setCornerWidget(corner)

    def _clear(self):
        self.currentWidget().clear()
        self._last = None
        self.cleared.emit(self.currentWidget())

    def log(self, text, details=(), error=False):
        """Add a line with the time to the console, and `details` indented below it."""
        if (text, details) == self._last:        # a click can select the same thing twice
            return
        self._last = text, details
        dim = self.colors["dim"].name()
        color = f' style="color:{self.colors["bad"].name()}"' if error else ""

        def shown(s):
            return html.escape(s).replace(" ", "&nbsp;")
        first, *rest = text.splitlines() or [""]
        self.console.appendHtml(f'<span style="color:{dim}">{datetime.now():%H:%M:%S}</span>&nbsp; '
                                f"<span{color}>{shown(first)}</span>")
        for line in [*rest, *details]:
            self.console.appendHtml(f"<span{color}>{'&nbsp;' * 10}{shown(line)}</span>")

    def open(self, tab):
        self.setCurrentWidget(tab)
        self.show()

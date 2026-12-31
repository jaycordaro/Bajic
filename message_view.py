"""The panel at the bottom: the traces made so far, a log of everything that was done, the waves,
the flow of a value through time, the clocks, how much signals change, mistakes in the structure, the longest paths,
and the state machines."""
import html
import re
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QKeySequence, QShortcut, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QMainWindow, QTabWidget, QToolButton,
                             QWidget)

from command_line import Console
from trace_view import TraceView

LINES = 10000                                 # kept in the console


@dataclass
class Entry:
    """What was logged at one time."""
    time: datetime
    text: str
    details: list[str]                        # lines, shown indented
    error: bool = False

    def lines(self):
        first, *rest = self.text.splitlines() or [""]
        return first, [*rest, *self.details]


class Status(QLabel):
    """The label in the status bar. What it says is passed on, without formatting."""
    said = Signal(str)

    def __init__(self):
        super().__init__(textFormat=Qt.TextFormat.RichText)      # or Qt guesses, and may show "&lt;" as it is

    def setText(self, text):
        super().setText(text)
        plain = " ".join(html.unescape(re.sub(r"</?b>", "", text)).split())
        if plain:
            self.said.emit(plain)

    def set_only(self, text):
        """For what is in the log already."""
        super().setText(text)


def _parts(block):
    """The pieces of a block of text that have one format each."""
    out, at = [], block.begin()
    while not at.atEnd():
        out.append(at.fragment())
        at += 1
    return out


class _Window(QMainWindow):
    """Holds a tab that was taken out of the panel."""
    closing = Signal()

    def __init__(self, title, actions):
        super().__init__()
        self.setWindowTitle(title)
        self.resize(1200, 500)
        self.addActions(actions)                 # so that their shortcuts work here too
        QShortcut(QKeySequence.StandardKey.Close, self, self.close)

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closing.emit()


class MessageView(QTabWidget):
    cleared = Signal(object)              # the tab that was emptied
    moved = Signal(object, bool)          # a tab, whether it is in its own window now

    def __init__(self, font, colors, waves, flow, clocks, activity, lint, paths, states):
        super().__init__()
        self.colors, self._last = colors, None
        self.entries = deque()                   # what the console shows
        self._day, self._lines = date.today(), 0
        self.away = {}                           # tab -> its _Window
        self._places = {}                        # tab -> (index, title, geometry of its last window)
        self.window_actions = []                 # set by the window
        self.setDocumentMode(True)
        self.traces = TraceView(font, colors)
        small = QFont(font)
        small.setPointSizeF(self.traces.font().pointSizeF())
        self.console = Console(small, LINES)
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
        self.lint = lint
        self.addTab(lint, "Lint")
        self.paths = paths
        self.addTab(paths, "Paths")
        self.states = states
        self.addTab(states, "States")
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
        if self.currentWidget() is self.console:
            self._empty()
        else:
            self.currentWidget().clear()
        self._last = None
        self.cleared.emit(self.currentWidget())

    def log(self, text, details=(), error=False, again=False):
        """Add a line with the time to the console, and `details` indented below it."""
        if (text, details) == self._last and not again:      # a click can select the same thing twice
            return
        self._last = text, details
        self._append(Entry(datetime.now(), text, list(details), error))

    def bring_back(self, entries, since):
        """Show the log of a session, and below it only what was logged from `since` on."""
        entries = [*entries, *(e for e in self.entries if e.time >= since)]
        self._empty()
        self._last = None
        self.console.log.setUpdatesEnabled(False)
        for entry in entries:
            self._append(entry)
        self.console.log.setUpdatesEnabled(True)

    def _empty(self):
        self.console.log.clear()
        self.entries.clear()
        self._day, self._lines = date.today(), 0

    def _append(self, entry):
        first, rest = entry.lines()
        self.entries.append(entry)
        self._lines += 1 + len(rest)
        while self._lines > LINES and len(self.entries) > 1:
            self._lines -= 1 + len(self.entries.popleft().lines()[1])
        dim = self.colors["dim"].name()
        color = f' style="color:{self.colors["bad"].name()}"' if entry.error else ""

        def shown(s):
            return html.escape(s).replace(" ", "&nbsp;")
        if entry.time.date() != self._day:       # the times have no date
            self._day = entry.time.date()
            self.console.log.appendHtml(f'<span style="color:{dim}">{self._day}</span>')
        self.console.log.appendHtml(f'<span style="color:{dim}">{entry.time:%H:%M:%S}</span>&nbsp; '
                                f"<span{color}>{shown(first)}</span>")
        for line in rest:
            self.console.log.appendHtml(f"<span{color}>{'&nbsp;' * 10}{shown(line)}</span>")

    def recolor(self, swap):
        """Give the lines in the console new colours; `swap` is from theme.change()."""
        cursor = QTextCursor(self.console.document())
        cursor.beginEditBlock()
        block = self.console.document().begin()
        while block.isValid():
            for part in _parts(block):
                new = swap.get(part.charFormat().foreground().color().rgba()) \
                    if part.charFormat().hasProperty(QTextFormat.Property.ForegroundBrush) else None
                if new:
                    cursor.setPosition(part.position())
                    cursor.setPosition(part.position() + part.length(), QTextCursor.MoveMode.KeepAnchor)
                    change = QTextCharFormat()
                    change.setForeground(new)
                    cursor.mergeCharFormat(change)
            block = block.next()
        cursor.endEditBlock()

    # ---- tabs in their own window
    def detach(self, tab, geometry=None):
        """Give a tab its own window, where its last one was or as `geometry` says. Closing that puts the
        tab back."""
        if tab in self.away:
            return
        index = self.indexOf(tab)
        title = self.tabText(index)
        geometry = geometry or (self._places[tab][2] if tab in self._places else None)
        self._places[tab] = index, title, geometry
        window = self.away[tab] = _Window(f"{title} – Bajic", self.window_actions)
        window.closing.connect(lambda: self.attach(tab))
        self.removeTab(index)
        window.setCentralWidget(tab)
        tab.show()
        if geometry:
            window.restoreGeometry(geometry)
        window.show()
        self.moved.emit(tab, True)

    def attach(self, tab):
        """Put a tab back where it was, and show it."""
        window = self.away.pop(tab, None)
        if window is None:
            return
        index, title, _ = self._places[tab]
        self._places[tab] = index, title, window.saveGeometry()
        window.takeCentralWidget()
        self.insertTab(index, tab, title)
        self.open(tab)
        window.hide()
        window.deleteLater()
        self.moved.emit(tab, False)

    def attach_all(self):
        for tab in list(self.away):
            self.attach(tab)

    def named(self, title):
        """The tab in the panel with this title, or None."""
        return next((self.widget(i) for i in range(self.count()) if self.tabText(i) == title), None)

    def tell(self, text):
        """Show a message in the windows, too: the main window may be behind them."""
        for window in self.away.values():
            window.statusBar().showMessage(text)

    def open(self, tab):
        if tab in self.away:
            window = self.away[tab]
            window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
            window.show()
            window.raise_()
            return
        self.setCurrentWidget(tab)
        self.show()

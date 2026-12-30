"""The console: the log, and below it the line that commands are typed in."""
import os

from PyQt6.QtCore import QEvent, QStringListModel, Qt, pyqtSignal
from PyQt6.QtWidgets import QCompleter, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

KEPT = 500                                    # lines that Up brings back; they are not saved


class CommandLine(QLineEdit):
    """Enter sends the line, Up and Down go through the earlier ones, and Tab completes a word."""
    entered = pyqtSignal(str)

    def __init__(self):
        super().__init__(placeholderText="help lists the commands; Tab completes, Up brings back earlier ones")
        self.setFrame(False)
        self.complete = lambda text: (len(text), [])     # (where the word starts, what could stand there)
        self.history, self._at, self._draft = [], 0, ""  # _at: position in the history; its end is the draft
        self._start, self._typed = 0, ("", 0)    # of the word to complete; the line and where one typed
        self.offers = QCompleter(QStringListModel(self), self)
        self.offers.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.offers.setWidget(self)              # and not setCompleter: only Tab opens it
        self.offers.activated[str].connect(self._take)
        self.offers.popup().installEventFilter(self)
        self.returnPressed.connect(self._enter)
        self.textEdited.connect(self._edited)

    def _enter(self):
        line = self.text().strip()
        self.offers.popup().hide()
        if not line:
            return
        if self.history[-1:] != [line]:
            self.history = [*self.history, line][-KEPT:]
        self._at, self._draft = len(self.history), ""
        self.clear()
        self.entered.emit(line)

    def _recall(self, step):
        at = self._at + step
        if 0 <= at <= len(self.history):
            if self._at == len(self.history):
                self._draft = self.text()
            self._at = at
            self.setText(self.history[at] if at < len(self.history) else self._draft)

    # ---- completing
    def _edited(self):
        self._at = len(self.history)             # what was brought back is a new line now
        if self.offers.popup().isVisible():
            self._offer()

    def _tab(self):
        """Add what all possible words have in common; if that is nothing, offer them."""
        text = self.text()[:self.cursorPosition()]
        self._typed = self.text(), len(text)
        start, words = self.complete(text)
        common = os.path.commonprefix(words)
        if len(common) > len(text) - start:
            self._start = start
            self._take(common)
        elif len(words) > 1:
            self._offer()

    def _offer(self):
        self._typed = self.text(), self.cursorPosition()
        self._start, words = self.complete(self.text()[:self.cursorPosition()])
        popup = self.offers.popup()
        if not words:
            popup.hide()
            return
        self.offers.model().setStringList(words)
        place = self.cursorRect()
        place.setWidth(min(max(map(popup.fontMetrics().horizontalAdvance, words)) + 40, 700))
        self.offers.complete(place)
        popup.setCurrentIndex(self.offers.completionModel().index(0, 0))

    def _take(self, word):
        text, end = self._typed                  # QCompleter puts its word in place of the whole line
        self.setText(text[:self._start] + word + text[end:].lstrip(" " * word.endswith(" ")))
        self.setCursorPosition(self._start + len(word))

    def eventFilter(self, watched, event):
        """Enter and Tab take the word that is marked in the list; what one types goes into the line."""
        popup = self.offers.popup()
        if watched is popup and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Tab, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                word = popup.currentIndex().data()
                popup.hide()
                if word:
                    self._take(word)
                return True
            if event.text().isprintable() and event.text() or key == Qt.Key.Key_Backspace:
                self.keyPressEvent(event)
                return True
        return super().eventFilter(watched, event)

    def event(self, event):
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Tab \
                and not event.modifiers():       # else it goes to the next widget
            self._tab()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if step and not self.offers.popup().isVisible():
            self._recall(step)
        else:
            super().keyPressEvent(event)


class Console(QWidget):
    """The tab. `log` is the text, which can be selected but not changed; `line` is what one types in."""

    def __init__(self, font, lines):
        super().__init__()
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(lines)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self.line = CommandLine()
        self.mark = QLabel(">")
        self.mark.setBuddy(self.line)
        for w in (self.log, self.line, self.mark, self.line.offers.popup()):
            w.setFont(font)
        row = QHBoxLayout()
        row.setContentsMargins(6, 3, 6, 3)
        row.setSpacing(6)
        row.addWidget(self.mark)
        row.addWidget(self.line, 1)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self.log, 1)
        column.addLayout(row)
        self.setFocusProxy(self.line)

    def toPlainText(self):
        return self.log.toPlainText()

    def document(self):
        return self.log.document()

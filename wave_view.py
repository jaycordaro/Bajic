"""The panel at the bottom: recorded signals over time, with cursors."""
import html
import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QFontMetricsF, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QAbstractScrollArea, QCheckBox, QHBoxLayout, QLabel, QMenu, QPushButton,
                             QToolButton, QVBoxLayout, QWidget)

import waves
from clock_view import swatch

ROW, CURVE, RULER = 22, 72, 24
STRIP = 20                                    # below the ruler, for the times between cursors
CURSORS = 3
RADIXES = [("Natural (names, else hex)", ""), ("Hexadecimal", waves.HEX),
           ("Unsigned decimal", waves.UNSIGNED), ("Signed decimal", waves.SIGNED),
           ("Binary", waves.BINARY)]


@dataclass
class Row:
    path: str
    signal: object = None    # waves.Signal; None if the file does not have it
    base: str = ""           # path of the symbol it belongs to: an array, an interface or itself
    radix: str = ""
    curve: bool = False

    @property
    def height(self):
        return CURVE if self.curve else ROW


class WaveCanvas(QAbstractScrollArea):
    cursor_moved = pyqtSignal()               # or another one was selected, placed or removed
    said = pyqtSignal(str)
    chosen = pyqtSignal(object)               # Row, double-clicked
    driver_wanted = pyqtSignal(object)        # Row
    flow_wanted = pyqtSignal(object, bool)    # Row, and whether to look for the origin of an X

    def __init__(self, colors):
        super().__init__()
        self.colors = colors
        self.dump, self.rows, self.current = None, [], None
        self.start, self.per = 0.0, 1.0       # time at the left edge, and time per pixel
        self.cursors = [None] * CURSORS       # their times; None if not placed
        self.active = 0                       # the one that clicks and keys move
        self.names, self.values = 200, 110    # widths of the two columns
        self._drag = None
        self._fitted = True
        self.small = QFont()
        self.small.setPixelSize(11)
        self.metrics = QFontMetricsF(self.small)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.horizontalScrollBar().valueChanged.connect(self._scrolled)
        self.verticalScrollBar().valueChanged.connect(lambda _: self.viewport().update())

    @property
    def cursor(self):
        """The time of the selected cursor; its values are shown everywhere."""
        return self.cursors[self.active]

    @property
    def top(self):
        """Where the signals begin."""
        return RULER + STRIP * (len(self.placed()) > 1)

    def placed(self):
        """[(time, number)] of the cursors, from left to right."""
        return sorted((t, n) for n, t in enumerate(self.cursors) if t is not None)

    # ---- what is shown
    def show_dump(self, dump):
        """Show another file; the rows are set by the owner."""
        same = self.dump is not None and dump is not None and self.cursor is not None \
            and all(dump.start <= t <= dump.end for t, _ in self.placed()) \
            and dump.scale == self.dump.scale
        self.dump = dump
        if not same:
            self.cursors = [dump.start if dump else None] + [None] * (CURSORS - 1)
            self.active = 0
            self.fit()
        self._layout()

    def changed(self):
        if self.current not in self.rows:
            self.current = None
        self._layout()

    def _left(self):
        return self.names + self.values

    def _width(self):
        return max(self.viewport().width() - self._left(), 1)

    def _x(self, time):
        return self._left() + (time - self.start) / self.per

    def _time(self, x):
        return self.start + (x - self._left()) * self.per

    def _span(self):
        return max(self.dump.end - self.dump.start, 1) if self.dump else 1

    def fit(self):
        self._fitted = True
        if self.dump:
            self.start, self.per = float(self.dump.start), self._span() / self._width() * 1.02
        self._layout()

    def zoom(self, factor, x=None):
        """Show `factor` times more detail; the time at `x` (or the cursor) stays where it is."""
        if not self.dump:
            return
        if x is None:
            x = self._x(self.cursor)
            if not self._left() <= x <= self.viewport().width():
                x = self._left() + self._width() / 2
        kept = self._time(x)
        most = self._span() / self._width() * 1.02
        self.per = min(max(self.per / factor, min(0.02, most)), most)
        self._fitted = self.per == most
        self.start = kept - (x - self._left()) * self.per
        self._layout()

    def _layout(self):
        """Set the scroll bars after a change of the view or the rows."""
        self._limit()
        bar, view = self.verticalScrollBar(), self.viewport().height() - self.top
        bar.setPageStep(max(view, 1))
        bar.setSingleStep(ROW)
        bar.setRange(0, max(0, round(sum(r.height for r in self.rows)) - view))
        bar = self.horizontalScrollBar()
        # In pixels, unless that is more than a scroll bar can count.
        self._unit = max(self.per, self._span() / 1e9)
        bar.blockSignals(True)
        bar.setPageStep(max(int(self._width() * self.per / self._unit), 1))
        bar.setSingleStep(max(int(30 * self.per / self._unit), 1))
        room = max(self._span() * 1.02 - self._width() * self.per, 0) if self.dump else 0
        bar.setRange(0, int(room / self._unit))
        bar.setValue(int((self.start - (self.dump.start if self.dump else 0)) / self._unit))
        bar.blockSignals(False)
        self.viewport().update()

    def _limit(self):
        if self.dump:
            last = self.dump.start + self._span() * 1.02 - self._width() * self.per
            self.start = max(min(self.start, last), float(self.dump.start))

    def _scrolled(self, value):
        if self.dump:
            self.start = self.dump.start + value * self._unit
            self._limit()
            self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._fitted:
            self.fit()
        else:
            self._layout()

    # ---- for a saved session
    def state(self):
        """What session.py keeps about the waves, except whether values are shown."""
        return {"signals": [{"path": r.path, "base": r.base, "radix": r.radix, "curve": r.curve}
                            for r in self.rows],
                "selected": self.current.path if self.current else "",
                "cursors": list(self.cursors), "active": self.active,
                "unit": list(self.dump.scale) if self.dump else [],
                "view": None if self._fitted or not self.dump else
                {"start": float(self.start), "per": float(self.per)},
                "columns": [round(self.names), round(self.values)]}

    def restore(self, state):
        """Go back to a state(), after the rows were set and the recording shown.

        Returns the numbers of the cursors that had to move, because the recording is shorter."""
        self.current = next((r for r in self.rows if r.path == state["selected"]), None)
        if len(state["columns"]) == 2:
            self.names, self.values = (min(max(n, 40), 1000) for n in state["columns"])
        moved = []
        if self.dump:
            scale = Fraction(1)                  # the recording can have another time unit now
            if len(state["unit"]) == 2 and state["unit"][0] > 0 and abs(state["unit"][1]) < 100:
                (n, power), (now, now_power) = state["unit"], self.dump.scale
                scale = Fraction(n, now) * Fraction(10) ** (power - now_power)
            times = [None if t is None else round(t * scale) for t in state["cursors"][:CURSORS]]
            times += [None] * (CURSORS - len(times))
            self.cursors = [None if t is None else min(max(t, self.dump.start), self.dump.end) for t in times]
            moved = [n for n, t in enumerate(times) if t != self.cursors[n]]
            if not self.placed():
                self.cursors[0] = self.dump.start
            self.active = state["active"]
            if not 0 <= self.active < CURSORS or self.cursors[self.active] is None:
                self.active = self.placed()[0][1]
            view = state["view"]
            per = float(view["per"] * scale) if view else 0
            most = self._span() / self._width() * 1.02
            self._fitted = not 0 < per < most
            if self._fitted:
                self.fit()
            else:
                self.start, self.per = float(view["start"] * scale), max(per, min(0.02, most))
        self._layout()
        return moved

    # ---- cursor
    def set_cursor(self, time, reveal=False):
        time = min(max(round(time), self.dump.start), self.dump.end)
        if reveal and not self._left() <= self._x(time) <= self.viewport().width() - 10:
            self.start = time - self._width() * self.per / 2
            self._layout()
        self.viewport().update()
        if time != self.cursor:
            self.cursors[self.active] = time
            self.cursor_moved.emit()

    def select_cursor(self, n):
        """Make a cursor the one that moves. A new one starts where the selected one is."""
        if self.dump is None:
            return
        if self.cursors[n] is None:
            self.cursors[n] = self.cursor
        self.active = n
        self._layout()                           # the strip may have come
        self.set_cursor(self.cursor, reveal=True)
        self.cursor_moved.emit()

    def remove_cursor(self, n):
        """Take a cursor away, unless it is the only one."""
        if self.cursors[n] is None or len(self.placed()) == 1:
            return
        gone, self.cursors[n] = self.cursors[n], None
        if n == self.active:                     # the closest one is next
            self.active = min(self.placed(), key=lambda c: abs(c[0] - gone))[1]
        self._layout()
        self.cursor_moved.emit()

    def step(self, forward):
        """Move the cursor to the next or previous change of the selected signal."""
        row = self.current
        if self.dump is None:
            return
        if row is None or row.signal is None:
            self.said.emit("Click a signal in the waves first: the cursor goes to its changes")
            return
        wave = row.signal.wave
        # Some values are recorded again although they stay the same.
        if forward:
            i = wave.index(self.cursor)
            old, i = wave.bits(i) if i >= 0 else None, wave.next(i)
            while i is not None and wave.bits(i) == old:
                i = wave.next(i)
        else:
            i = wave.index_before(self.cursor)
            while i >= 0 and (before := wave.prev(i)) >= 0 and wave.bits(before) == wave.bits(i):
                i = before
        if i is None or i < 0:
            self.said.emit(f"{row.path} does not change {'after' if forward else 'before'} the cursor")
        else:
            self.set_cursor(wave.time(i), reveal=True)

    def _snap(self, x, row):
        """The time at x, or that of a change of the row close to it."""
        time = self._time(x)
        if row and row.signal and (near := row.signal.wave.near(time)) is not None \
                and abs(self._x(near) - x) <= 6:
            return near
        return round(time)

    # ---- mouse and keys
    def _row_at(self, y):
        y += self.verticalScrollBar().value() - self.top
        for row in self.rows:
            if 0 <= y < row.height:
                return row
            y -= row.height
        return None

    def mousePressEvent(self, event):
        x, y = event.position().x(), event.position().y()
        if event.button() != Qt.MouseButton.LeftButton:
            return
        for name, edge in (("names", self.names), ("values", self._left())):
            if abs(x - edge) <= 3:
                self._drag = name
                return
        n = self._flag_at(event.position())
        if n is not None:
            self._drag = "cursor"
            self.select_cursor(n)
            return
        row = self._row_at(y) if y >= self.top else None
        if row:
            self.current = row
            self.viewport().update()
        if x < self._left():
            self._drag = "row" if row else None
        elif self.dump:
            time = self._snap(x, row)
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and None in self.cursors:
                self.select_cursor(self.cursors.index(None))
            self._drag = "cursor"
            self.set_cursor(time)

    def mouseMoveEvent(self, event):
        x, y = event.position().x(), event.position().y()
        if self._drag == "cursor":
            x = min(max(x, self._left()), self.viewport().width())
            self.set_cursor(self._snap(x, self._row_at(y) if y >= self.top else None))
        elif self._drag == "names":
            self.names = min(max(x, 60), self.viewport().width() - self.values - 100)
            self._layout()
        elif self._drag == "values":
            self.values = min(max(x - self.names, 40), self.viewport().width() - self.names - 100)
            self._layout()
        elif self._drag == "row":
            over = self._row_at(y) if y >= self.top else None
            if over and over is not self.current:
                at = self.rows.index(over)
                self.rows.remove(self.current)
                self.rows.insert(at, self.current)
                self.viewport().update()
        else:
            edge = min(abs(x - self.names), abs(x - self._left())) <= 3
            self.viewport().setCursor(Qt.CursorShape.SplitHCursor if edge
                                      else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        row = self._row_at(event.position().y())
        if row and event.position().x() < self._left() and event.position().y() >= self.top:
            self.chosen.emit(row)
        else:
            self.mousePressEvent(event)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:     # Cmd on a Mac
            self.zoom(1.0015 ** event.angleDelta().y(), event.position().x())
            return
        by = event.pixelDelta() if not event.pixelDelta().isNull() else event.angleDelta() / 2
        across, down = by.x(), by.y()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and not across:
            across, down = down, 0
        if abs(across) > abs(down):
            if self.dump:
                self._fitted = False
                self.start -= across * self.per
                self._layout()
        else:
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - down)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.NativeGesture \
                and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
            self.zoom(1 + event.value(), event.position().x())
            return True
        if event.type() == QEvent.Type.ToolTip:
            row = self._row_at(event.pos().y()) if event.pos().y() >= self.top else None
            inside = row and event.pos().x() < self._left()
            self.viewport().setToolTip(html.escape(self._tip(row)) if inside else "")
        return super().viewportEvent(event)

    def _tip(self, row):
        if row.signal is None:
            return f"{row.path} is not in the file"
        return f"{row.path} = {self.value(row)}"

    def event(self, event):
        # Backspace removes a row here; elsewhere it goes back to the previous diagram.
        if event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Backspace \
                and self.current:
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.step(key == Qt.Key.Key_Right)
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and self.rows:
            at = self.rows.index(self.current) if self.current else -1
            at = min(max(at + (1 if key == Qt.Key.Key_Down else -1), 0), len(self.rows) - 1)
            self.current = self.rows[at]
            top = sum(r.height for r in self.rows[:at])
            bar = self.verticalScrollBar()
            view = self.viewport().height() - self.top
            bar.setValue(min(max(bar.value(), top + self.current.height - view), top))
            self.viewport().update()
        elif key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and self.current:
            self.remove(self.current)
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom(2)
        elif key == Qt.Key.Key_Minus:
            self.zoom(0.5)
        elif key == Qt.Key.Key_D and self.current and self.current.signal:
            self.driver_wanted.emit(self.current)
        elif key in (Qt.Key.Key_T, Qt.Key.Key_X) and self.current and self.current.signal:
            self.flow_wanted.emit(self.current, key == Qt.Key.Key_X)
        elif key == Qt.Key.Key_F:
            self.fit()
        elif Qt.Key.Key_1 <= key < Qt.Key.Key_1 + CURSORS:
            self.select_cursor(key - Qt.Key.Key_1)
        else:
            super().keyPressEvent(event)

    def remove(self, row):
        at = self.rows.index(row)
        self.rows.remove(row)
        self.current = self.rows[min(at, len(self.rows) - 1)] if self.rows else None
        self._layout()

    def contextMenuEvent(self, event):
        n = self._flag_at(QPointF(event.pos()))
        if n is not None:
            menu = QMenu(self)
            menu.addAction(f"Remove Cursor {n + 1}", lambda: self.remove_cursor(n)).setEnabled(
                len(self.placed()) > 1)
            menu.exec(event.globalPos())
            return
        row = self._row_at(event.pos().y()) if event.pos().y() >= self.top else None
        if row:
            self.current = row
            self.viewport().update()
            self.menu_for(row).exec(event.globalPos())

    def menu_for(self, row):
        menu = QMenu(self)
        menu.addAction("Show in the diagram and source", lambda: self.chosen.emit(row))
        if row.signal:
            wave = row.signal.wave
            menu.addAction("Trace active driver (D)", lambda: self.driver_wanted.emit(row))
            menu.addAction("Trace back through time (T)", lambda: self.flow_wanted.emit(row, False))
            if not wave.real:
                menu.addAction("Trace the origin of X (X)", lambda: self.flow_wanted.emit(row, True))
            if not wave.real and wave.width > 1:
                menu.addSeparator()
                for text, radix in RADIXES:
                    a = menu.addAction(text, lambda r=radix: self.set_radix(row, r))
                    a.setCheckable(True)
                    a.setChecked(row.radix == radix)
            if wave.real or wave.width > 1:
                menu.addSeparator()
                a = menu.addAction("Draw as a curve", lambda: self.set_curve(row, not row.curve))
                a.setCheckable(True)
                a.setChecked(row.curve)
        menu.addSeparator()
        menu.addAction("Remove", lambda: self.remove(row))
        return menu

    def set_radix(self, row, radix):
        row.radix = row.signal.radix = radix
        self.viewport().update()

    def set_curve(self, row, on):
        row.curve = on
        self._layout()

    def value(self, row):
        return row.signal.text(self.cursor) if row.signal and self.cursor is not None else ""

    def _unknown(self, row):
        wave = row.signal.wave
        i = wave.index(self.cursor)
        return i >= 0 and not wave.real and "x" in wave.bits(i)

    # ---- painting
    def paintEvent(self, _):
        p = QPainter(self.viewport())
        c, w, h = self.colors, self.viewport().width(), self.viewport().height()
        left = self._left()
        p.fillRect(0, 0, w, h, c["editor"])
        p.setFont(self.small)
        ticks = self._ticks(p, w, h) if self.dump else []
        y = self.top - self.verticalScrollBar().value()
        p.setClipRect(QRectF(0, self.top, w, h - self.top))
        for row in self.rows:
            if y + row.height > self.top and y < h:
                self._paint_row(p, row, y, w)
            y += row.height
        p.setClipping(False)
        p.fillRect(QRectF(0, 0, w, RULER), c["canvas"])
        p.setPen(c["dim"])
        for x, text in ticks:
            p.drawLine(QPointF(x, RULER - 5), QPointF(x, RULER))
            p.drawText(QPointF(x + 3, RULER - 8), text)
        p.setPen(QPen(c["port"], 1))
        p.drawLine(QPointF(0, RULER), QPointF(w, RULER))
        if self.top > RULER:
            p.fillRect(QRectF(0, RULER + 1, w, STRIP), c["canvas"])
            p.drawLine(QPointF(0, self.top), QPointF(w, self.top))
        p.drawLine(QPointF(self.names, 0), QPointF(self.names, h))
        p.drawLine(QPointF(left, 0), QPointF(left, h))
        if self.dump:
            self._paint_cursors(p, w, h)
        if not self.rows:
            p.setPen(c["dim"])
            p.drawText(QRectF(0, self.top, w, h - self.top), Qt.AlignmentFlag.AlignCenter,
                       "Right-click a wire, a box or a name in the source and choose "
                       "“Add to the waves”" if self.dump else
                       "Open the VCD or FST file of a simulation to see its signals here")

    def _flags(self):
        """[(number, QRectF)] of the labels at the top of the cursors, side by side at the same time."""
        flags, free = [], -math.inf
        for time, n in self.placed():
            x = self._x(time)
            if self._left() <= x <= self.viewport().width():
                x = max(x, free)
                flags.append((n, QRectF(x, 2, 13, 14)))
                free = x + 14
        return flags

    def _flag_at(self, pos):
        return next((n for n, rect in self._flags() if rect.contains(pos)), None) if self.dump else None

    def _paint_cursors(self, p, w, h):
        c, left, center = self.colors, self._left(), Qt.AlignmentFlag.AlignCenter
        placed = self.placed()
        for time, n in sorted(placed, key=lambda t: t[1] == self.active):       # the selected one on top
            x, on = self._x(time), n == self.active
            if left <= x <= w:
                p.setPen(QPen(c[f"cursor{n + 1}"], 2,
                              Qt.PenStyle.SolidLine if on else Qt.PenStyle.DashLine))
                p.drawLine(QPointF(x, 2), QPointF(x, h))
        for n, rect in self._flags():
            color = c[f"cursor{n + 1}"]
            p.setPen(QPen(color, 1))
            p.setBrush(color if n == self.active else c["canvas"])
            p.drawRect(rect)
            p.setPen(c["canvas"] if n == self.active else color)
            p.drawText(rect, center, str(n + 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        free = left + 2                          # where the next box can begin
        y, middle = RULER + 2, RULER + STRIP / 2 + 0.5
        for (start, _), (end, _) in zip(placed, placed[1:]):
            a, b = max(self._x(start), left), min(self._x(end), w)
            if start == end or a > w or b < left:
                continue
            text = self.dump.time_text(end - start)
            wide = self.metrics.horizontalAdvance(text) + 12
            x = max(min((a + b - wide) / 2, w - wide - 2), free)
            p.setPen(QPen(c["dim"], 1))
            for tip, edge, there in ((a, x, start), (b, x + wide, end)):
                if abs(edge - tip) < 8 or not a <= edge <= b:
                    continue                     # no room for an arrow
                p.drawLine(QPointF(tip, middle), QPointF(edge, middle))
                if left <= self._x(there) <= w:  # not at the edge of the window
                    back = 5 if edge > tip else -5
                    p.drawLine(QPointF(tip, middle), QPointF(tip + back, middle - 3))
                    p.drawLine(QPointF(tip, middle), QPointF(tip + back, middle + 3))
            box = QRectF(x, y, wide, STRIP - 4)
            p.setBrush(c["editor"])
            p.drawRect(box)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(c["text"])
            p.drawText(box, center, text)
            free = x + wide + 3

    def _ticks(self, p, w, h):
        """Draw the vertical lines; returns (x, text) for the ruler."""
        widest = self.metrics.horizontalAdvance(self.dump.time_text(round(self._time(w)))) + 40
        least = max(widest * self.per, 1)
        step = 10 ** math.ceil(math.log10(least))
        for part in (5, 2):
            if step / part >= least and step % part == 0:
                step //= part
                break
        ticks, time = [], math.ceil(self.start / step) * step
        p.setPen(QPen(self.colors["port"], 1))
        while (x := self._x(time)) < w:
            p.drawLine(QPointF(x, self.top), QPointF(x, h))
            ticks.append((x, self.dump.time_text(time)))
            time += step
        return ticks

    def _paint_row(self, p, row, y, w):
        c, height = self.colors, row.height
        middle = Qt.AlignmentFlag.AlignVCenter
        if row is self.current:
            p.fillRect(QRectF(0, y, self._left(), height), c["band"])
        p.setPen(c["text"] if row.signal else c["dim"])
        # The end of a path tells more than its start.
        p.drawText(QRectF(8, y, self.names - 14, height), middle | Qt.AlignmentFlag.AlignRight,
                   self.metrics.elidedText(row.path, Qt.TextElideMode.ElideLeft, self.names - 14))
        text = self.value(row) if row.signal else "not in the file"
        p.setPen(c["dim" if row.signal is None else "bad" if self._unknown(row) else "text"])
        p.drawText(QRectF(self.names + 7, y, self.values - 12, height), middle,
                   self.metrics.elidedText(text, Qt.TextElideMode.ElideRight, self.values - 12))
        if row.signal is None:
            return
        p.save()
        p.setClipRect(QRectF(self._left(), max(y, self.top), w - self._left(), height),
                      Qt.ClipOperation.IntersectClip)
        self._paint_wave(p, row, y, w)
        p.restore()

    def _pieces(self, wave, w):
        """(x1, x2, first value, last value): one value each, or many that are too close to draw."""
        for start, end, i, last in wave.stretches(self.start, self.dump.end, self.per):
            x, stop = max(self._x(start), self._left() - 2), min(self._x(end), w + 2)
            if x >= w:
                return
            if last is not None:
                yield x, stop, i, last
                continue
            while i is not None and x < min(stop, w):
                after = wave.next(i)
                to = min(self._x(wave.time(after)), stop) if after is not None else stop
                if to - x >= 3:
                    yield x, to, i, i
                    i, x = after, to
                else:                            # skip ahead to what is 3 pixels further on
                    last = max(wave.index(min(self._time(x + 3), end)), i)
                    yield x, min(x + 3, stop), i, last
                    if last == i:
                        i, x = after, max(to, x)
                    else:
                        i, x = last, x + 3

    def _paint_wave(self, p, row, y, w):
        if row.curve:
            self._paint_curve(p, row, y, w)
            return
        c, wave, signal = self.colors, row.signal.wave, row.signal
        top, bottom, middle = y + 4, y + ROW - 4, y + ROW / 2
        level = None                             # y of the line before, to join it
        for x1, x2, first, last in self._pieces(wave, w):
            if first != last:
                p.fillRect(QRectF(x1, top, x2 - x1, bottom - top), c["wave"])
                level = None
                continue
            bits = wave.bits(first)
            unknown = not wave.real and "x" in bits
            floating = not wave.real and not bits.strip("z")
            p.setPen(QPen(c["bad" if unknown else "dim" if floating else "wave"], 1.3))
            if wave.width == 1 and not wave.real:
                if unknown:
                    p.fillRect(QRectF(x1, top, x2 - x1, bottom - top), c["bad_fill"])
                    p.drawRect(QRectF(x1, top, x2 - x1, bottom - top))
                    level = None
                    continue
                at = middle if floating else top if bits == "1" else bottom
                if level is not None and level != at:
                    p.drawLine(QPointF(x1, level), QPointF(x1, at))
                p.drawLine(QPointF(x1, at), QPointF(x2, at))
                level = at
                continue
            if floating:
                p.drawLine(QPointF(x1, middle), QPointF(x2, middle))
                continue
            slope = min(2.5, (x2 - x1) / 2)
            if unknown:
                p.setBrush(c["bad_fill"])
            p.drawPolygon(QPolygonF([QPointF(x1, middle), QPointF(x1 + slope, top),
                                     QPointF(x2 - slope, top), QPointF(x2, middle),
                                     QPointF(x2 - slope, bottom), QPointF(x1 + slope, bottom)]))
            p.setBrush(Qt.BrushStyle.NoBrush)
            from_, to = max(x1, self._left()) + 5, min(x2, w) - 4
            if to - from_ > 8:
                p.setPen(c["text"])
                p.drawText(QRectF(from_, y, to - from_, ROW), Qt.AlignmentFlag.AlignVCenter,
                           self.metrics.elidedText(signal.value(first), Qt.TextElideMode.ElideRight,
                                                   to - from_))

    def _paint_curve(self, p, row, y, w):
        pieces = []
        for x1, x2, first, last in self._pieces(row.signal.wave, w):
            known = [n for n in row.signal.numbers(first, last) if n is not None]
            pieces.append((x1, x2, min(known), max(known), known[0], known[-1]) if known
                          else (x1, x2) + (None,) * 4)
        lows = [a[2] for a in pieces if a[2] is not None]
        if not lows:
            return
        low, high = min(lows), max(a[3] for a in pieces if a[3] is not None)
        top, bottom = y + 6, y + CURVE - 6

        def at(value):
            return bottom - (value - low) / (high - low) * (bottom - top) if high != low \
                else (top + bottom) / 2
        p.setPen(QPen(self.colors["wave"], 1.3))
        level = None
        for x1, x2, least, most, first, last in pieces:
            if least is None:
                p.fillRect(QRectF(x1, top, x2 - x1, bottom - top), self.colors["bad_fill"])
                level = None
                continue
            if level is not None:
                p.drawLine(QPointF(x1, level), QPointF(x1, at(first)))
            if least == most:
                p.drawLine(QPointF(x1, at(first)), QPointF(x2, at(first)))
            else:
                p.fillRect(QRectF(x1, at(most), x2 - x1, max(at(least) - at(most), 1.3)),
                           self.colors["wave"])
            level = at(last)
        p.setPen(self.colors["dim"])
        for value, place in ((high, Qt.AlignmentFlag.AlignTop), (low, Qt.AlignmentFlag.AlignBottom)):
            p.drawText(QRectF(self._left() + 5, y + 1, 200, CURVE - 2), place, f"{value:.12g}")


class WaveView(QWidget):
    open_wanted = pyqtSignal()
    reload_wanted = pyqtSignal()
    scope_wanted = pyqtSignal()
    close_wanted = pyqtSignal()
    window_wanted = pyqtSignal()              # its own window, or back into the panel
    moved = pyqtSignal()                      # the cursor, or whether values are to be shown

    def __init__(self, colors):
        super().__init__()
        self.canvas = WaveCanvas(colors)
        self.canvas.cursor_moved.connect(self._moved)
        self.file = QToolButton(text="Waves ", autoRaise=True)
        self.file.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.file)
        menu.addAction("Open a recording…", self.open_wanted.emit)
        self._with_dump = [menu.addAction("Read the file again", self.reload_wanted.emit),
                           menu.addAction("Place of the design in the file…",
                                          self.scope_wanted.emit),
                           menu.addAction("Remove all signals", self.clear),
                           menu.addAction("Close the file", self.close_wanted.emit)]
        self.file.setMenu(menu)
        self.note = QLabel()
        self.note.setMinimumWidth(1)
        self.time = QLabel()
        self.annotate = QCheckBox("Values in diagram and source", checked=True)
        self.annotate.setToolTip("Show the values at the cursor beside the wires and the code")
        self.annotate.toggled.connect(lambda _: self.moved.emit())
        bar = QHBoxLayout()
        bar.setContentsMargins(6, 3, 6, 3)
        self.open = QPushButton("Open a VCD or FST file…")      # in place of the menu, without a file
        self.open.clicked.connect(lambda: self.open_wanted.emit())
        bar.addWidget(self.open)
        bar.addWidget(self.file)
        bar.addWidget(self.note, 1)
        self.cursor_buttons = []
        for n in range(CURSORS):
            b = QToolButton(autoRaise=True, checkable=True)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.clicked.connect(lambda _, n=n: self._cursor_button(n))
            self.cursor_buttons.append(b)
            bar.addWidget(b)
        self.recolor()
        self.drop = QToolButton(text="Remove", autoRaise=True)
        self.drop.clicked.connect(lambda: self.canvas.remove_cursor(self.canvas.active))
        bar.addWidget(self.drop)
        bar.addSpacing(10)
        bar.addWidget(self.time)
        bar.addSpacing(6)
        self.jogs = []
        for text, tip, slot in (
                ("⇤", "Move the cursor to the previous change of the selected signal (left arrow)",
                 lambda: self.canvas.step(False)),
                ("⇥", "Move the cursor to the next change of the selected signal (right arrow)",
                 lambda: self.canvas.step(True)),
                ("−", "Zoom out", lambda: self.canvas.zoom(0.5)),
                ("+", "Zoom in at the cursor", lambda: self.canvas.zoom(2)),
                ("Fit", "Show the whole simulation (F)", self.canvas.fit)):
            b = QToolButton(text=text, autoRaise=True, toolTip=tip)
            b.clicked.connect(lambda _, s=slot: s())
            if text in "⇤⇥":
                large = QFont(b.font())
                large.setPointSizeF(large.pointSizeF() * 1.35)
                b.setFont(large)
                self.jogs.append(b)
            bar.addWidget(b)
            if text == "⇥":
                bar.addSpacing(10)
        bar.addSpacing(10)
        bar.addWidget(self.annotate)
        bar.addSpacing(10)
        self.place = QToolButton(autoRaise=True)
        self.place.clicked.connect(self.window_wanted)
        bar.addWidget(self.place)
        self.show_place(False)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(bar)
        column.addWidget(self.canvas)
        self.show_dump(None)

    @property
    def rows(self):
        return self.canvas.rows

    @property
    def cursor(self):
        return self.canvas.cursor

    def show_place(self, away):
        """Say on the button what it does: `away` if this is in its own window."""
        self.place.setText("Put back" if away else "Detach")
        self.place.setToolTip("Put the waves back into the panel at the bottom" if away else
                              "Open the waves in their own window")

    def show_dump(self, dump, note=""):
        self.open.setVisible(dump is None)
        self.file.setVisible(dump is not None)
        self.file.setText(f"{Path(dump.path).name} " if dump else "")
        self.file.setToolTip(dump.path if dump else "")
        self.note.setText(note)
        self.note.setToolTip(note)
        for a in self._with_dump:
            a.setEnabled(dump is not None)
        self.canvas.show_dump(dump)
        self._moved()

    def add(self, rows):
        """Add rows that are not there yet, and select the first of them."""
        there = {r.path: r for r in self.rows}
        for r in rows:
            if r.path not in there:
                self.rows.append(r)
                there[r.path] = r
        if rows:
            self.canvas.current = there[rows[0].path]
        self.canvas.changed()
        bar = self.canvas.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear(self):
        self.rows.clear()
        self.canvas.changed()

    def state(self):
        return {**self.canvas.state(), "values": self.annotate.isChecked()}

    def restore(self, state):
        """See WaveCanvas."""
        self.annotate.setChecked(state["values"])
        moved = self.canvas.restore(state)
        self._moved()
        return moved

    def recolor(self):
        """After a change of the colours."""
        for n, b in enumerate(self.cursor_buttons):
            b.setIcon(swatch(self.canvas.colors[f"cursor{n + 1}"]))
        self.canvas.viewport().update()

    def _cursor_button(self, n):
        self.canvas.select_cursor(n)
        self._moved()                            # the button must look selected again
        self.canvas.setFocus()                   # for the arrow keys

    def _moved(self):
        c = self.canvas
        text = ""
        if c.dump and c.cursor is not None:
            text = f"<b>{c.dump.time_text(c.cursor)}</b>"
        self.time.setText(text)
        for n, b in enumerate(self.cursor_buttons):
            time = c.cursors[n]
            b.setEnabled(c.dump is not None)
            b.setChecked(c.dump is not None and n == c.active)
            bold = QFont(b.font())               # in some styles a checked button looks like the others
            bold.setBold(b.isChecked())
            b.setFont(bold)
            b.setText(f"Cursor {n + 1}" if time is not None or c.dump is None else f"+ Cursor {n + 1}")
            b.setToolTip(f"Place Cursor {n + 1} ({n + 1}). It starts at the selected cursor; click in the waves "
                         "to move it" if time is None else
                         f"Cursor {n + 1} is at {c.dump.time_text(time)}. Select it to move it ({n + 1})")
        self.drop.setEnabled(len(c.placed()) > 1)
        self.drop.setToolTip(f"Remove Cursor {c.active + 1}, the selected one")
        for b in self.jogs:
            b.setEnabled(c.dump is not None)
        self.moved.emit()

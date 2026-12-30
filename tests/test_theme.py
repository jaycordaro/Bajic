from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QGraphicsTextItem, QTreeWidget

import bajic
import theme

DATA = Path(__file__).parent / "data"
LIGHT, DARK = ({k: QColor(v) for k, v in c.items()} for c in (theme._LIGHT, theme._DARK))


def palette(dark):
    p = QPalette(QColor("#22252b" if dark else "#efefef"))
    p.setColor(QPalette.ColorRole.Link, QColor("#8ab8ff" if dark else "#0000ee"))
    return p


@pytest.fixture
def window(app):
    before = app.palette()
    app.setPalette(palette(False))
    w = bajic.Window()
    w.resize(1400, 900)
    w.show()
    yield w
    w.close()
    app.setPalette(before)


def used(window):
    """Every colour that is stored in a row, an icon, a line of the console or a style."""
    out = set()
    for tree in window.findChildren(QTreeWidget):
        todo = [tree.invisibleRootItem()]
        while todo:
            item = todo.pop()
            todo += [item.child(i) for i in range(item.childCount())]
            for c in range(tree.columnCount()):
                if item.data(c, Qt.ItemDataRole.ForegroundRole) is not None:
                    out.add(item.foreground(c).color().name())
                if not item.icon(c).isNull():
                    out.add(item.icon(c).pixmap(12, 12).toImage().pixelColor(5, 5).name())
    for b in window.waves.cursor_buttons:
        out.add(b.icon().pixmap(12, 12).toImage().pixelColor(5, 5).name())
    block = window.messages.console.document().begin()
    while block.isValid():
        out |= {f.format.foreground().color().name() for f in block.textFormats()
                if f.format.foreground().style() != Qt.BrushStyle.NoBrush}
        block = block.next()
    for d in (window.diagram, window.flow_view.diagram):
        out.add(d.backgroundBrush().color().name())
        out |= {i.defaultTextColor().name() for i in d.scene().items() if isinstance(i, QGraphicsTextItem)}
    editor = window.source.editor
    out |= {f.foreground().color().name() for f in window.source.highlighter.formats.values()}
    for mark, name in zip(editor.extraSelections(), ("background", "foreground")):
        out.add(getattr(mark.format, name)().color().name())
    return out


def test_every_colour_changes_and_comes_back(window, app):
    window.open([str(DATA / "busy.sv")])
    window.open_waves(str(DATA / "busy.vcd"))
    window.domains_action.setChecked(True)
    window.activity_action.setChecked(True)
    window.messages.log("Something is wrong", error=True)
    window.source.show_file(str(DATA / "busy.sv"), 5, "busy")
    word = window.source.words(5)
    if word:
        window.source.mark_word(word[0])
    light = used(window)
    names = {c.name() for c in LIGHT.values()}
    assert light <= names and len(light) > 8
    colors, legend = window.colors, window.diagram.legend.text()
    assert LIGHT["value"].name() in legend

    app.setPalette(palette(True))
    app.processEvents()
    assert window.colors is colors and colors == DARK
    dark = used(window)
    assert dark <= {c.name() for c in DARK.values()} and not dark & (light - {c.name() for c in DARK.values()})
    assert DARK["value"].name() in window.diagram.legend.text()
    assert DARK["editor"].name() in window.source.editor.styleSheet()
    assert window.activity_action.isChecked() and window.diagram.legend.isVisible()

    app.setPalette(palette(False))
    app.processEvents()
    assert used(window) == light and window.diagram.legend.text() == legend


def test_no_two_stored_colours_get_mixed_up():
    kept = [k for k in LIGHT if k.startswith(("domain", "heat", "cursor"))]
    kept += ["dim", "bad", "hot", "rtl_edge", "unresolved_edge"]
    for old, new in ((LIGHT, DARK), (DARK, LIGHT)):
        there = dict(old)
        swap = theme.change(there, palette(new is DARK))
        assert there == new
        assert all(swap[old[k].rgba()] == new[k] for k in kept)
        assert theme.change(there, palette(new is DARK)) == {}


def test_menu_is_remembered(window, monkeypatch):
    asked = []

    class Hints:
        def setColorScheme(self, scheme):
            asked.append(scheme)
    monkeypatch.setattr(theme.QGuiApplication, "styleHints", lambda: Hints())
    assert [n for n, a in window.appearance.items() if a.isChecked()] == ["System"]
    window.appearance["Dark"].trigger()
    assert asked == [Qt.ColorScheme.Dark] and theme.chosen() == "Dark"
    other = bajic.Window()
    assert [n for n, a in other.appearance.items() if a.isChecked()] == ["Dark"]
    window.appearance["System"].trigger()
    assert asked[-1] == Qt.ColorScheme.Unknown
    theme.settings().setValue("appearance", "Pink")          # not one of ours
    assert theme.chosen() == "System"


def test_gear(window, monkeypatch, app):
    chosen = []
    monkeypatch.setattr(theme, "apply", lambda: chosen.append(theme.chosen()))
    texts = [a.text() for a in window.gear.menu().actions() if not a.isSeparator()]
    assert texts == ["Appearance", "Same as the system", "Light", "Dark",
                     "Connected programs", "Let programs connect", "Let them change the session",
                     "Copy the port and the session key", "Copy the path of the file with the key",
                     "Return to defaults"]
    app.processEvents()
    split, whole = (s for s, _ in window.splitters)
    before = split.sizes(), whole.sizes()
    window.appearance["Dark"].trigger()
    window.waves.place.click()
    window.nav.hide()
    window.messages.hide()
    split.setSizes([100, 400, 900])
    window.defaults_action.trigger()
    app.processEvents()
    assert chosen == ["Dark", "System"] and window.appearance["System"].isChecked()
    assert window.nav.isVisible() and window.messages.isVisible() and not window.messages.away
    assert all(abs(a - b) <= 2 for now, old in zip((split.sizes(), whole.sizes()), before)
               for a, b in zip(now, old))
    window.resize(700, 600)                              # the gear stays when the toolbar gets too long
    app.processEvents()
    assert window.gear.isVisible()
    assert window.rect().contains(window.gear.mapTo(window, window.gear.rect().bottomRight()))

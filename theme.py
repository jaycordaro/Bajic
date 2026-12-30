"""Colours for light and dark mode, and the choice between them."""
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

SCHEMES = {"System": Qt.ColorScheme.Unknown, "Light": Qt.ColorScheme.Light, "Dark": Qt.ColorScheme.Dark}

_LIGHT = dict(
    canvas="#f7f8fa", text="#1d2330", dim="#667085", port="#e6e9ef",
    wire="#7b879b", clock="#c3cad6", hot="#d9480f",
    hier="#dbe9ff", hier_edge="#3b6fc4", rtl="#dff3e4", rtl_edge="#2f8a50",
    logic="#fff4d6", logic_edge="#b98900", unresolved="#f1f1f1", unresolved_edge="#9aa0aa",
    keyword="#8b2fb0", number="#b45309", string="#17803d", comment="#7a8494",
    directive="#0f6e84", editor="#ffffff", band="#fff1c9",
    wave="#2f8a50", bad="#c92a2a", bad_fill="#fbe3e3", value="#1f5fbf")
_DARK = dict(
    canvas="#16181d", text="#e6e9ef", dim="#98a2b3", port="#2a2f3a",
    wire="#8592a8", clock="#4b5465", hot="#ff9248",
    hier="#1d3252", hier_edge="#6d9eeb", rtl="#1b3a27", rtl_edge="#5dbb7d",
    logic="#3d3415", logic_edge="#d9ac2b", unresolved="#26282d", unresolved_edge="#7d838d",
    keyword="#d19af0", number="#f0b072", string="#86d39c", comment="#7f8a9b",
    directive="#6cc7dc", editor="#1b1d23", band="#40381c",
    wave="#5dbb7d", bad="#ff7b72", bad_fill="#4a2326", value="#8ab8ff")


for _c in (_LIGHT, _DARK):        # the parts of a schematic
    _c.update(reg=_c["rtl"], reg_edge=_c["rtl_edge"], gate=_c["logic"], gate_edge=_c["logic_edge"],
              end=_c["unresolved"], end_edge=_c["unresolved_edge"],       # and of a flow
              origin=_c["bad_fill"], origin_edge=_c["bad"])

# Clocks: the one with the most registers first. Not orange or red, which mean something else here.
_LIGHT.update({f"domain{i}": c for i, c in enumerate(
    ("#2f6fdb", "#c2388f", "#0f8f86", "#7a4fd0", "#a87900", "#3f8f2f", "#8a5a3c", "#4a6078"))})
_DARK.update({f"domain{i}": c for i, c in enumerate(
    ("#6d9eeb", "#ee7fc0", "#45c4b8", "#b394f5", "#dcb440", "#86cf70", "#c79a7c", "#9db3cc"))})
# The cursors in the waves.
_LIGHT.update(cursor1=_LIGHT["hot"], cursor2="#857500", cursor3="#a61e6b")
_DARK.update(cursor1=_DARK["hot"], cursor2="#d9cb4e", cursor3="#ff8cc6")
DOMAINS = 8

# How much a part of the design changes, from nothing to a lot.
_LIGHT.update({f"heat{i}": c for i, c in enumerate(("#dcdfe5", "#e8e0fc", "#cfbdf8", "#b094f0", "#9068e4"))})
_DARK.update({f"heat{i}": c for i, c in enumerate(("#363a43", "#2e2352", "#45327c", "#6145ab", "#8260d6"))})
_LIGHT.update({f"heatwire{i}": c for i, c in enumerate(("#c3cad6", "#b7a0ee", "#9d7de6", "#7f56d9", "#5b2fc0"))})
_DARK.update({f"heatwire{i}": c for i, c in enumerate(("#4b5465", "#6650a8", "#8265cf", "#a184ee", "#c9b5ff"))})


def domain(colors, number):
    """The colour of a clock; those after the first few share one."""
    return colors[f"domain{number}" if number < DOMAINS else "unresolved_edge"]


def mark(colors, shown, line=False):
    """The colour of a clocks.Domain, a step of activity_view.STEPS or a level of lint_view.LEVELS.

    `line`: strong enough for a wire."""
    if hasattr(shown, "tone"):
        return colors[shown.tone]
    return colors[f"heat{'wire' * line}{shown.heat}"] if hasattr(shown, "heat") else domain(colors, shown.number)


def fill(colors, shown):
    """The same for the inside of a box."""
    color = mark(colors, shown)
    return color if hasattr(shown, "heat") else tint(colors, color)


def tint(colors, color, part=0.24):
    """A fill that goes with a colour."""
    back = colors["canvas"]
    return QColor(*(round(b + (c - b) * part) for b, c in zip(back.getRgb()[:3], color.getRgb()[:3])))


def settings():
    return QSettings("Bajic", "Bajic")


def chosen():
    """The name of the scheme that was chosen last."""
    name = settings().value("appearance", "System")
    return name if name in SCHEMES else "System"


def choose(name):
    """Use a scheme from now on. Windows hear of it as a change of their palette."""
    settings().setValue("appearance", name)
    apply()


def apply():
    QGuiApplication.styleHints().setColorScheme(SCHEMES[chosen()])


def change(colors, palette):
    """Update `colors` in place, for all who have them. Returns {old: new} by QColor.rgba(), if they changed."""
    new = for_palette(palette)
    if new == colors:
        return {}
    swap = {colors[k].rgba(): new[k] for k in colors}
    colors.update(new)
    return swap


def for_palette(palette):
    dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
    return {k: QColor(v) for k, v in (_DARK if dark else _LIGHT).items()}

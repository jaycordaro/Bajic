"""Colours for light and dark mode, chosen from the system palette."""
from PyQt6.QtGui import QColor, QPalette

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
DOMAINS = 8


def domain(colors, number):
    """The colour of a clock; those after the first few share one."""
    return colors[f"domain{number}" if number < DOMAINS else "unresolved_edge"]


def tint(colors, color, part=0.24):
    """A fill that goes with a colour."""
    back = colors["canvas"]
    return QColor(*(round(b + (c - b) * part) for b, c in zip(back.getRgb()[:3], color.getRgb()[:3])))


def colors(palette):
    dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
    return {k: QColor(v) for k, v in (_DARK if dark else _LIGHT).items()}

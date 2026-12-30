"""Render the illustrated guides with real Bajic widgets and bundled recordings."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_SCALE_FACTOR"] = "1"

from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import asm_link
import bajic
import theme
from diagram import Diagram


def settle():
    for _ in range(5):
        QApplication.processEvents()


def snap(widget, name):
    settle()
    path = preview / (name + ".png")
    if not widget.isVisible() or not widget.grab().save(str(path)):
        raise RuntimeError(f"Cannot capture {name}")
    print(name, flush=True)


def window(example, signals=()):
    w = bajic.Window()
    w.resize(1350, 765)
    w.show()
    path = f"tests/data/{example}" if example != "soc" else "examples/soc"
    if not w.open([path + ".sv" if example != "soc" else path]):
        raise RuntimeError(path)
    if signals:
        if not w.open_waves(path + ".vcd"):
            raise RuntimeError(path + ".vcd")
        w.waves.clear()
        for signal in signals:
            w.command(f"waves add {example}.{signal}")
    settle()
    return w


def layout(w, height):
    w.splitters[1][0].setSizes([height, 720 - height])
    settle()
    w.diagram.fit()


def focus(w, path, when, zoom):
    w.command("show " + path)
    w.command("cursor " + when)
    w.splitters[0][0].setSizes([195, 585, 560])
    layout(w, 460)
    canvas = w.waves.canvas
    canvas.fit()
    canvas.zoom(zoom, canvas._left())
    canvas.current = next(row for row in canvas.rows if row.path == path)
    return canvas


def symbol(w, path):
    instance, name = path.rsplit(".", 1)
    return w.design.find(instance).symbol.body.lookupName(name)


def registers():
    w = window("mix", ["clk", "d", "u.q", "v.q"])
    canvas = focus(w, "mix.v.q", "25ns", 32)
    w.trace_active("mix.v.q", symbol(w, "mix.v.q"))
    snap(w, "mix")
    canvas.select_cursor(1)
    w.command("cursor 15ns")
    canvas.select_cursor(0)
    snap(w.waves, "cursors")
    path = str(preview / "registers.bajic")
    if not w.sessions.save_to(path):
        raise RuntimeError(path)
    w.sessions.note.setText("Compare u.q at 15 ns with v.q at 25 ns")
    if not w.sessions.save_to(path):
        raise RuntimeError(path)
    restored = bajic.Window()
    restored.resize(w.size())
    restored.show()
    if not restored.sessions.open(path):
        raise RuntimeError(f"Could not restore {path}")
    layout(restored, 450)
    snap(restored, "session")
    restored.hide()
    w.hide()


def pipeline():
    w = window("pipe", ["clk", "a", "b", "a1", "b1", "y", "q"])
    focus(w, "pipe.q", "60ns", 1.8)
    w.source.show_file(w.source.file, 43, "pipe", w.design.tops[0])
    layout(w, 420)
    snap(w, "pipeline")
    layout(w, 280)
    for path, unknown in [("pipe.q", False), ("pipe.fight", True)]:
        if unknown:
            w.command("cursor 120ns")
        w.trace_back(path, symbol(w, path), unknown)
        settle()
        w.flow_view.diagram.fit()
        snap(w.flow_view, "conflict" if unknown else "flow")
    w.hide()


def interrupt():
    w = window("soc")
    layout(w, 560)
    snap(w.diagram, "hierarchy")
    path = "soc_top.u_cpu.u_fetch.irq"
    w.command("show " + path)
    w.nav.box.setText("u_fetch.irq")
    w.nav.search()
    layout(w, 535)
    snap(w.splitters[0][0], "search")
    w.nav.box.clear()
    w.source.show_file(w.source.file, 28, "fetch", w.design.find("soc_top.u_cpu.u_fetch"))
    w.click_word(next(word for word in w.source.words(28) if word.text == "irq"))
    layout(w, 510)
    snap(w.splitters[0][0], "source")
    w.trace(path, [symbol(w, path)], "drivers")
    layout(w, 550)
    snap(w, "irq")
    w.trace("soc_top.u_uart.rxd", [symbol(w, "soc_top.u_uart.rxd")], "drivers")
    snap(w.traces, "trace")
    w.hide()


def select(view, column, match):
    groups = [view.list.topLevelItem(i) for i in range(view.list.topLevelItemCount())]
    row = next(group.child(j) for group in groups for j in range(group.childCount())
               if match in group.child(j).text(column))
    view.list.setCurrentItem(row)
    view.list.itemClicked.emit(row, column)


def analysis():
    w = window("cdc")
    w.domains_action.setChecked(True)
    select(w.clock_view, 1, "bare")
    layout(w, 335)
    snap(w.clock_view, "crossing")
    w.hide()
    w = window("lint")
    w.checker.start = lambda design: False  # built-in checks only
    w.lint_action.setChecked(True)
    select(w.lint_view, 0, "loop through")
    layout(w, 335)
    snap(w.lint_view, "loop")
    w.hide()
    w = window("busy", ["clk"])
    w.activity_action.setChecked(True)
    layout(w, 335)
    for index, name in enumerate(["stuck", "busy", "gating"]):
        w.activity_view.lists.setCurrentIndex(index)
        snap(w.activity_view, name)
    w.hide()


def states():
    w = bajic.Window()
    w.resize(1240, 850)
    w.show()
    if not w.open(["docs/countdown.sv"]):
        raise RuntimeError("Cannot open countdown example")
    w.show_states(w.design.find("demo.u_counter"))
    layout(w, 230)
    view = w.state_view
    if view.machine is None:
        raise RuntimeError("Countdown state machine missing")
    snap(view, "states")
    view.kinds.button(1).click()
    settle()
    view.chart.fit()
    snap(view, "asm")
    w.hide()


def compiled(w):
    deadline = time.monotonic() + 90
    while w.compiler.running:
        if time.monotonic() > deadline:
            raise TimeoutError("Yosys did not finish")
        QTest.qWait(30)
    settle()
    if w._told:
        raise RuntimeError(w._told)


def hardware():
    w = window("soc")
    w._told = []  # Collect Yosys errors instead of opening dialogs.
    layout(w, 575)
    uart = w.design.find("soc_top.u_uart.u_baud")
    w.show_schematic(uart)
    compiled(w)
    if not w.schematic:
        raise RuntimeError("Check Yosys installation")
    w.diagram.fit()
    snap(w.splitters[0][0], "schematic")
    tx = w.design.find("soc_top.u_uart.u_tx")
    w.show_schematic(tx, "busy", [tx.path + ".busy"])
    compiled(w)
    w.diagram.fit()
    snap(w.splitters[0][0], "cone")
    w.splitters[0][0].setSizes([170, 350, 820])
    w.show_estimate(uart)
    compiled(w)
    w.estimate_view.parentWidget().setSizes([340, 240])
    snap(w.estimate_view, "estimate")
    w.messages.open(w.path_view)
    layout(w, 300)
    w.path_view.list.parentWidget().setSizes([290, 1050])
    settle()
    Diagram.fit(w.path_view.diagram)  # Match the Paths tab's Fit button.
    w.path_view.diagram.zoom(0.98)  # Keep the whole path visible when the scrollbar disappears.
    snap(w.path_view, "paths")
    layout(w, 575)
    w.use_library(["tests/cells.lib"])
    compiled(w)
    snap(w.estimate_view, "library")
    w.hide()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/images")
    parser.add_argument("--yosys", action="store_true", help="also render hardware views")
    parser.add_argument("--asm", action="store_true", help="also render the asm2rtl chart")
    args = parser.parse_args()
    output = args.output.resolve()
    os.chdir(ROOT)
    app = QApplication([])
    global preview
    with TemporaryDirectory() as folder:
        preview = Path(folder)
        theme.settings = lambda: QSettings(str(preview / "settings.ini"), QSettings.Format.IniFormat)
        theme.choose("Light")
        registers()
        pipeline()
        interrupt()
        analysis()
        states()
        if args.yosys:
            hardware()
        if args.asm:
            folder = asm_link.find()
            if not folder:
                raise RuntimeError("Set ASM2RTL to the asm2rtl checkout")
            python, _ = asm_link.command(folder, {})
            subprocess.run([python, str(ROOT / "tools/asm_chart.py"), str(folder),
                            str(ROOT / "docs/countdown.sv"), str(preview / "chart.png")],
                           check=True, timeout=45)
        output.mkdir(parents=True, exist_ok=True)
        for image in preview.glob("*.png"):
            shutil.copyfile(image, output / image.name)
        app.quit()


if __name__ == "__main__":
    import cli
    main()
    cli.leave(0)

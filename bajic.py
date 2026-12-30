#!/usr/bin/env python3
"""Bajic: browse a SystemVerilog codebase as block diagrams.

    python bajic.py [folder, .sv/.v files or .f file lists] [-D NAME[=VALUE]] [-I DIR]
                        [--lib FILE.lib] [--waves FILE.vcd or .fst]
    python bajic.py SESSION.bajic [--waves FILE.vcd or .fst]

With --command "..." it answers in the terminal instead of opening a window; see cli.py.
"""
import html
import os
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

import cli

if __name__ == "__main__":
    cli.run_commands()                           # before Qt, which a server may not have

from PySide6.QtCore import QEvent, QProcess, Qt, Signal, Slot
from PySide6.QtGui import QAction, QActionGroup, QFont, QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QInputDialog,
                             QLabel, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressDialog,
                             QPushButton, QSizePolicy, QSplitter, QToolBar, QToolButton,
                             QTreeWidget, QVBoxLayout, QWidget)

import active
import asm_link
import command_text
import commands
import estimate
import flow
import fsm
import liberty
import model
import queries
import search
import session
import theme
import tracing
import verilator_link
import waves
import yosys_link
from diagram import Diagram
from activity import Activity, Cancelled
from activity_view import ActivityView, step
from clock_view import ClockView, recolor
from clocks import Clocks
from flow_view import FlowView
from lint import Lint
from lint_view import LEVELS, LintView, badge
from estimate_view import EstimateView
from nav_view import NavView
from path_view import PathView
from state_view import StateView
from message_view import MessageView, Status
from netlist import Netlist
from remote_view import Remote
from session_view import Sessions
from source_index import SourceIndex
from source_view import SourceView
from trace_view import Trace, place
from wave_view import Row, WaveView


@dataclass
class Schematic:
    """What the diagram shows instead of a module's block diagram."""
    module: model.Module
    netlist: Netlist
    note: str = ""
    around: str = ""                 # the signal, if only the logic around it is shown
    keys: list = field(default_factory=list)     # its nets
    boxes: list = field(default_factory=list)    # the memory, if it is one


class Window(QMainWindow):
    unreadable = Signal(str)         # why a recording cannot be read any further; from any thread

    def __init__(self, defines=(), incdirs=()):
        super().__init__()
        self.defines, self.incdirs = defines, incdirs
        self._given = defines, incdirs   # on the command line; a session has its own
        self.paths, self.design = [], None
        self.here = None                 # Module being shown; None is the list of top modules
        self.schematic = None            # Schematic of that module, if that is what is shown
        self.history = []                # (here, schematic)
        self.netlists = {}               # module path -> (Netlist, note)
        self.estimates = {}              # module path -> Estimate
        self.library = None              # liberty.Library for estimates; None is simple gates
        self.library_paths = []          # its files
        self._estimating = None          # the module for which Yosys is making one
        self._then = None                # what to show when Yosys is ready
        self.dump = self.link = None     # waves.Dump, and the waves.Link of the design to it
        self.scopes = {}                # path of a top module -> path in the dump, if chosen
        self._noted = {}                 # (file, module path, line) -> [(name, waves.Signal)]
        self._shown = None               # what the last line about the diagram in the log said
        self._since = 0                  # when Yosys was started
        self.report = ""
        self.colors = theme.for_palette(self.palette())

        self.diagram = Diagram(self.colors)
        self.source = SourceView(self.colors)
        self.crumbs = QLabel()
        self.crumbs.setContentsMargins(10, 6, 10, 6)
        self.crumbs.linkActivated.connect(self._crumb_clicked)
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.sessions = Sessions(self)
        column.addWidget(self.crumbs)
        column.addWidget(self.sessions.bar)
        column.addWidget(self.diagram, 1)
        split = QSplitter()
        self.nav = NavView(self.colors)
        self.nav.place_chosen.connect(self.open_place)
        self.nav.entry_chosen.connect(self.open_entry)
        self.nav.source_wanted.connect(self._show_module)
        self.nav.schematic_wanted.connect(self.show_schematic)
        self.nav.estimate_wanted.connect(self.show_estimate)
        self.nav.states_wanted.connect(self.show_states)
        split.addWidget(self.nav)
        split.addWidget(left)
        self.source.word_clicked.connect(self.click_word)
        self.source.fill_menu = self._word_menu
        self.waves = WaveView(self.colors)
        self.waves.open_wanted.connect(self.choose_waves)
        self.waves.reload_wanted.connect(lambda: self.open_waves(self.dump.path))
        self.waves.scope_wanted.connect(self.choose_scope)
        self.waves.close_wanted.connect(self.close_waves)
        self.waves.canvas.chosen.connect(self.show_row)
        self.waves.canvas.said.connect(lambda text: self.info.setText(html.escape(text)))
        self.waves.canvas.driver_wanted.connect(self._row_driver)
        self.waves.canvas.flow_wanted.connect(self._row_flow)
        self.waves.moved.connect(self._show_values)
        self.flow_view = FlowView(self.colors)
        self.flow_view.chosen.connect(self.show_step)
        self.flow_view.waves_wanted.connect(lambda step: self._add_waves([step.symbol]))
        self.found_clocks = None                 # clocks.Clocks of the design, once wanted
        self.clock_view = ClockView(self.colors)
        self.clock_view.wanted.connect(self._want_clocks)
        self.clock_view.chosen.connect(self.show_crossing)
        self.clock_view.clock_chosen.connect(self.show_clock)
        self.activity = None                     # activity.Activity of the recording, once wanted
        self.activity_view = ActivityView(self.colors)
        self.activity_view.wanted.connect(self._want_activity)
        self.activity_view.chosen.connect(self.show_signal)
        self.activity_view.module_chosen.connect(self._show_part)
        self.activity_view.fill_menu = self._activity_menu
        self.lint = None                         # lint.Lint of the design, once wanted
        self.lint_view = LintView(self.colors)
        self.lint_view.wanted.connect(self._want_lint)
        self.lint_view.chosen.connect(self.show_finding)
        self.path_view = PathView(self.colors)
        self.path_view.chosen.connect(self.show_end)
        self.path_view.told.connect(lambda text: self.info.setText(text))
        self.state_view = StateView(self.colors)
        self.state_view.wanted.connect(self._want_states)
        self.state_view.chosen.connect(self.show_state_code)
        self.state_view.waves_wanted.connect(lambda m: self._add_waves([m.symbol]))
        self.waves.moved.connect(lambda: self.state_view.show_time(self.waves.cursor))
        self.checker = verilator_link.Checker(self)
        self.checker.done.connect(self._checked)
        self._checker_note = ""                  # what became of Verilator
        self.messages = MessageView(self.source.editor.font(), self.colors, self.waves,
                                    self.flow_view, self.clock_view, self.activity_view, self.lint_view, self.path_view,
                                    self.state_view)
        self.messages.cleared.connect(self._cleared)
        self.messages.console.line.entered.connect(self.command)
        self.messages.console.line.complete = lambda text: commands.complete(self.context(), text)
        self._context = self._base = None        # queries.Context, once a command needs it, and its folder
        self._serial = 0                         # another one for each change of design or recording
        self._told = None                        # what would be in message boxes, while a command runs
        self.loading = 0                         # files that are being read, while the window reacts
        self.waves.window_wanted.connect(self._move_waves)
        self.messages.moved.connect(self._tab_moved)
        self.traces = self.messages.traces
        self.traces.chosen.connect(self.show_hit)
        self.estimate_view = EstimateView()
        self.estimate_view.chosen.connect(self.show_end)
        self.estimate_view.paths_wanted.connect(lambda: self.messages.open(self.path_view))
        self.estimate_view.library_wanted.connect(self.choose_library)
        self.estimate_view.library_dropped.connect(lambda: self.use_library([]))
        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self.source)
        right.addWidget(self.estimate_view)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        split.addWidget(right)
        for i, stretch in enumerate((0, 3, 2)):
            split.setStretchFactor(i, stretch)
        self.source.editor.note = self._note
        self.diagram.value_size = self._value_size
        self.diagram.waves_menu = self._waves_menu
        whole = QSplitter(Qt.Orientation.Vertical)
        whole.addWidget(split)
        whole.addWidget(self.messages)
        whole.setStretchFactor(0, 1)
        whole.setCollapsible(1, False)           # so that dragging does not lose it
        self.splitters = [(split, [260, 740, 460]), (whole, [560, 250])]
        for splitter, sizes in self.splitters:
            splitter.setSizes(sizes)
        self.setCentralWidget(whole)

        self.diagram.box_clicked.connect(self.click)
        self.diagram.source_wanted.connect(self.show_source)
        self.diagram.use_wanted.connect(self.show_use)
        self.diagram.asm_wanted.connect(self.show_asm)
        self.diagram.trace_wanted.connect(self.trace)
        self.diagram.schematic_wanted.connect(lambda box: self.show_schematic(box.target))
        self.diagram.estimate_wanted.connect(lambda box: self.show_estimate(box.target))
        self.diagram.states_wanted.connect(lambda box: self.show_states(box.target))
        self.diagram.logic_wanted.connect(self._net_logic)
        self.diagram.plain_wanted.connect(self.show_plain)
        self.compiler = yosys_link.Compiler(self)
        self.compiler.done.connect(self._compiled)
        self.compiler.failed.connect(self._not_compiled)
        self.diagram.can_show_asm = lambda: asm_link.find() is not None
        self._build_toolbar()
        self.info = Status()
        self.info.setMinimumWidth(1)
        self.info.said.connect(self.messages.log)
        self.info.said.connect(self.messages.tell)
        self.statusBar().addWidget(self.info, 1)
        self.remote = Remote(self)
        self._build_menu()
        self._closed = False
        self.unreadable.connect(self._tell_unreadable, Qt.ConnectionType.QueuedConnection)
        self.diagram.message.connect(self.info.setText)
        self.stop = QPushButton("Stop Yosys", flat=True)
        self.stop.clicked.connect(self._stop_yosys)
        self.stop.hide()
        self.statusBar().addPermanentWidget(self.stop)
        self.problems = QPushButton(flat=True)
        self.problems.clicked.connect(self._show_problems)
        self.problems.hide()
        self.statusBar().addPermanentWidget(self.problems)

        self.setWindowTitle("Bajic")
        self.crumbs.setText("Open a folder that contains SystemVerilog files")
        self.resize(1460, 860)
        self.diagram.setFocus()                  # not the search box, so that Backspace goes back
        self.link_color = self.palette().link().color()

    def _build_toolbar(self):
        bar = QToolBar(movable=False)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.addToolBar(bar)

        def action(text, slot, *keys, tip=""):
            a = QAction(text, self)
            a.triggered.connect(lambda: slot())
            a.setShortcuts([QKeySequence(k) for k in keys])
            a.setToolTip(tip + (f" ({a.shortcut().toString(QKeySequence.SequenceFormat.NativeText)})"
                                if keys else ""))
            bar.addAction(a)
            return a

        folder = action("Open folder", self.open_folder, QKeySequence.StandardKey.Open,
               tip="Read every .sv and .v file below a folder")
        files = action("Open files", self.open_files, "Ctrl+Shift+O",
                       tip="Read chosen source files or a .f file list")
        self.reload_action = action("Reload", self.reload, "Ctrl+R", tip="Read the files again")
        bar.addSeparator()
        self.back_action = action("Back", self.back, "Ctrl+[", "Backspace",
                                  tip="Previous diagram")
        self.up_action = action("Up", self.up, "Ctrl+Up", tip="Enclosing module")
        bar.addSeparator()
        self.nav_action = action("Hierarchy", lambda: self.nav.setVisible(self.nav.isHidden()),
                                 "Ctrl+B", tip="Show or hide the hierarchy and search")
        action("Find", self.nav.focus_search, "Ctrl+P", "Ctrl+Shift+F",
               tip="Find a module, instance or signal")
        action("Waves", self.toggle_waves, "Ctrl+Shift+W",
               tip="Show or hide the signals recorded by a simulation")
        action("Console", lambda: self._toggle(self.messages.console), "Ctrl+Shift+M",
               tip="Show or hide the console at the bottom")
        self.domains_action = action("Clock domains", lambda: None, "Ctrl+Shift+K",
                                     tip="Colour registers by their clock, and list the signals that go "
                                         "from one clock to another")
        self.domains_action.setCheckable(True)
        self.domains_action.toggled.connect(self.show_domains)
        self.activity_action = action("Activity", lambda: None, "Ctrl+Shift+A",
                                      tip="Colour the diagram by how much signals change in the recording, and "
                                          "list those that never do and registers clocked for nothing")
        self.activity_action.setCheckable(True)
        self.activity_action.toggled.connect(self.show_activity)
        self.lint_action = action("Lint", lambda: None, "Ctrl+Shift+L",
                                  tip="Look for mistakes in the structure, such as signals that nothing drives, "
                                      "latches and loops, and mark them in the diagram")
        self.lint_action.setCheckable(True)
        self.lint_action.toggled.connect(self.show_lint)
        bar.addSeparator()
        action("Fit", self.diagram.fit, "Ctrl+0", tip="Fit the diagram in the window")
        action("Zoom in", lambda: self.diagram.zoom(1.25), "Ctrl+=", "Ctrl++", tip="Zoom in")
        action("Zoom out", lambda: self.diagram.zoom(0.8), "Ctrl+-", tip="Zoom out")
        bar.addSeparator()
        self.clocks = QCheckBox("Clocks and resets", checked=True)
        self.clocks.setToolTip("Draw nets whose name looks like a clock or a reset")
        self.arrays = QCheckBox("Expand arrays")
        self.arrays.setToolTip("Draw every instance of a generate loop or instance array")
        self.symbols = QCheckBox("Gate symbols", checked=True)
        self.symbols.setToolTip("Draw the cells of a schematic as gates, muxes and adders")
        for box in (self.clocks, self.arrays, self.symbols):
            box.toggled.connect(lambda _: self.draw())
            bar.addWidget(box)
        menu = self.menuBar().addMenu("File")
        menu.addActions([folder, files])
        menu.addSeparator()
        self.sessions.fill(menu)
        self._update_actions()
        self.messages.window_actions = [*bar.actions(), *self.sessions.actions]

    def _build_menu(self):
        """The gear at the right end of the toolbar. Appearance is in the menu bar, too."""
        menu = self.settings_menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction("Appearance").setEnabled(False)       # a heading
        view = self.menuBar().addMenu("View").addMenu("Appearance")
        group = QActionGroup(self)               # one of them is checked
        self.appearance = {}
        for name in theme.SCHEMES:
            a = self.appearance[name] = menu.addAction("Same as the system" if name == "System" else name)
            a.setCheckable(True)
            a.setChecked(name == theme.chosen())
            a.triggered.connect(lambda _, n=name: theme.choose(n))
            group.addAction(a)
            view.addAction(a)
        menu.addSeparator()
        self.remote.fill(menu)
        menu.addSeparator()
        self.defaults_action = menu.addAction("Return to defaults", self.return_to_defaults)
        self.defaults_action.setToolTip("Look the same as the system, put the waves back into the panel, and give "
                                        "the parts of the window their first sizes")
        gear = self.gear = QToolButton(text="⚙\ufe0e", autoRaise=True, toolTip="Settings")
        large = QFont(gear.font())
        large.setPointSizeF(large.pointSizeF() * 1.5)
        gear.setFont(large)
        gear.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        gear.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        gear.setMenu(menu)
        bar = QToolBar(movable=False)            # its own, so that it stays in a narrow window
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        space = QWidget()                        # keeps the gear at the right end
        space.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(space)
        bar.addWidget(gear)
        self.addToolBar(bar)
        bar.setMinimumWidth(bar.sizeHint().width())

    def return_to_defaults(self):
        self.appearance["System"].setChecked(True)
        theme.choose("System")
        self.messages.attach_all()
        self.nav.show()
        self.messages.show()
        for splitter, sizes in self.splitters:
            splitter.setSizes(sizes)

    def _move_waves(self):
        """Into their own window, or back."""
        away = self.waves in self.messages.away
        (self.messages.attach if away else self.messages.detach)(self.waves)
        self.waves.canvas.setFocus()             # for the arrow keys

    def _tab_moved(self, tab, away):
        if tab is self.waves:
            self.waves.show_place(away)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "link_color"):
            self._recolor()

    def _recolor(self):
        """The system or the user changed between light and dark."""
        old, self.link_color = self.link_color, self.palette().link().color()
        swap = theme.change(self.colors, self.palette())
        if not swap:
            return
        swap.setdefault(old.rgba(), self.link_color)
        for tree in self.findChildren(QTreeWidget):
            recolor(tree, swap)
        for view in (self.diagram, self.flow_view.diagram, self.path_view.diagram, self.state_view.graph,
                     self.state_view.chart, self.source, self.waves):
            view.recolor()
        self.messages.recolor(swap)
        self._color_domains()                    # for the legend
        text = self.crumbs.text()                # its links keep their colour otherwise
        self.crumbs.setText("")
        self.crumbs.setText(text)

    # ---- loading
    def open_folder(self):
        if not self.sessions.may_leave():
            return
        start = str(Path(self.paths[0]).parent) if self.paths else ""
        folder = QFileDialog.getExistingDirectory(self, "Open RTL folder", start)
        if folder:
            self.open([folder])

    def open_files(self):
        if not self.sessions.may_leave():
            return
        files, _ = QFileDialog.getOpenFileNames(self, "Open RTL files", "",
                                                "SystemVerilog (*.sv *.v *.f)")
        if files:
            self.open(files)

    def open(self, paths):
        design = self.load(paths, *self._given)
        if design is None:
            return False
        # With one top module, start inside it.
        only = design.tops[0] if len(design.tops) == 1 else None
        self.sessions.leave()
        self.take(design, paths, *self._given, only if only and only.has_submodules() else None)
        return True

    def take(self, design, paths, defines, incdirs, here):
        """Show a design that was just read, beginning with the module `here`."""
        if self.design:
            self.remote.stop("another design was opened")
        self.paths, self.defines, self.incdirs = paths, defines, incdirs
        self.here, self.history, self.schematic = here, [], None
        self.source.clear()
        self.traces.clear()              # its rows refer to the old design
        self.messages.log("Open " + " ".join(str(p) for p in paths))
        self._use(design)

    def reload(self):
        """Returns whether that was done; if not, everything stays as it is."""
        design = self.load(self.paths, self.defines, self.incdirs)
        if design is None:
            return False
        # Stay in the same place, or in the closest enclosing module that still exists.
        shown, self.schematic = self.schematic, None
        path, here = self.here.path if self.here else "", None
        while path and here is None:
            here = design.find(path)
            path = path.rpartition(".")[0]
        self.here = here
        self.history = [(m and design.find(m.path), None) for m, s in self.history if s is None]
        self.source.clear()
        self.traces.follow(design)
        self.messages.log("Reload")
        if self.dump:
            try:                                 # it may come from a new simulation
                changed = waves.stamp(self.dump.path) != self.dump.stamp
            except OSError:                      # gone: keep what was read
                changed = False
            if changed:
                self.dump = self.load_waves(self.dump.path) or self.dump
        self._use(design)
        if shown and here and here.path == shown.module.path:
            if not here.has_submodules():        # its block diagram says nothing
                self.here = self._parent(here)
                self.draw()
            paths = [p for k in shown.keys for p in shown.netlist.nets[k].paths]
            paths += [p for b in shown.boxes for p in b.paths]
            self.show_schematic(here, shown.around if paths else "", paths, remember=False)
        return True

    def load(self, paths, defines, incdirs):
        """The Design in some files; None after a message if they cannot be used."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return model.load(paths, defines, incdirs)
        except (model.LoadError, OSError, RuntimeError) as e:
            error = str(e)
        finally:
            QApplication.restoreOverrideCursor()
        self.tell(QMessageBox.warning, "Could not open the design", error)
        return None

    def _use(self, design):
        states = self.state_view.module and self.state_view.module.path, self.state_view.machine
        self.design, self.tracer = design, tracing.Tracer(design)
        self.index = SourceIndex(design)
        self._stop_yosys()
        self.netlists, self.estimates = {}, {}
        self.nav.show_design(design)
        self.estimate_view.clear()
        self.path_view.clear()
        self.state_view.clear()
        self.found_clocks = None
        self.clock_view.clear()
        if self.domains_action.isChecked():
            self._find_clocks()
        self.lint = None
        self.checker.cancel()
        self.lint_view.clear()
        if self.lint_action.isChecked():
            self._find_mistakes()
        self._link()
        if states[0] and (module := design.find(states[0])):
            self._find_states(module, states[1].name if states[1] else "")
        count, self.report = design.problems()
        self.problems.setText(f"{count} problem{'s' * (count != 1)} in the source")
        self.problems.setVisible(count > 0)
        self.sessions.show_title()
        self.draw()
        self.info.setText(f"Read {len(design.files)} files")
        if count:
            self.messages.log(self.problems.text(), error=True)

    def _show_problems(self):
        dialog = QDialog(self, windowTitle="Problems reported by slang")
        dialog.resize(900, 500)
        text = QPlainTextEdit(self.report, readOnly=True)
        text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        text.setFont(self.source.editor.font())
        QVBoxLayout(dialog).addWidget(text)
        dialog.exec()

    # ---- moving around
    def click(self, box):
        if box.kind == "hier":
            self.go(box.target)
        elif box.kind == "unresolved":
            self.show_use(box)
        elif box.kind in ("reg", "gate"):
            self.diagram.select(box.id)
            if box.where:
                self.show_use(box)
            else:
                self.info.setText("Made by Yosys when it simplified the logic; no line in the source")
        else:
            self.show_source(box)

    def go(self, module, schematic=None):
        self.history.append((self.here, self.schematic))
        self.here, self.schematic = module, schematic
        self.draw()

    def back(self):
        if self.history:
            self.here, self.schematic = self.history.pop()
            self.draw()

    def up(self):
        if self.here:
            self.go(self._parent(self.here))

    def _parent(self, module):
        return self._parent_of(module.path)

    def _parent_of(self, path):
        while "." in path:                   # generate blocks are path steps but not modules
            path = path.rpartition(".")[0]
            found = self.design.find(path)
            if found:
                return found
        return None

    def show_source(self, box):
        file, line, _ = box.target.source()
        self.source.show_file(file, line, html.escape(box.module), box.target)
        self.diagram.select(box.id)
        self.nav.select(box.target.path)

    def show_use(self, box):
        note = {"unresolved": "no source found for ", "reg": "", "gate": ""}.get(
            box.kind, "instance of ")
        self.source.show_file(*box.where, html.escape(note + box.module), self.here)
        self.diagram.select(box.id)

    def trace(self, name, symbols, direction):
        """List what drives or reads a signal; go there at once if it is a single place."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            result = self.tracer.trace(symbols, direction)
        finally:
            QApplication.restoreOverrideCursor()
        count = len(result.hits)
        if count:
            title = f"{direction.capitalize()} of {name} ({'first ' * result.truncated}{count})"
        else:
            title = f"{'Nothing drives' if direction == tracing.DRIVERS else 'Nothing reads'} {name}"
        self._show_trace(Trace(title, self._declared(symbols), result.hits))

    def _declared(self, symbols):
        """A Hit for the declaration of a signal, or None."""
        symbol = tracing._real(symbols[0]) if symbols else None
        module = self._parent_of(symbol.hierarchicalPath) if symbol is not None else None
        if module is None:
            return None
        file, line = where = self.design.locate(symbol.location)
        return tracing.Hit(module, "declaration", symbol.hierarchicalPath, where,
                           self.tracer._line(where))

    def _show_trace(self, trace, stay=False, open_tab=True):
        """Add a trace to the list and the log; a single place found is shown at once.

        `stay`: do not go to the Trace tab from the waves, if there is nothing to choose there."""
        when = f"{trace.value} at {trace.time}" if trace.time else trace.value
        text = "; ".join(filter(None, [trace.title, when, trace.note]))
        found = [f"{place(h)}  {h.kind}  {h.text}  ({h.module.path})" for h in trace.hits[:20]]
        for i, (value, time) in enumerate(trace.details[:20]):
            found[i] = f"{time}  {value}  {found[i]}"
        if len(trace.hits) > 20:
            found.append(f"and {len(trace.hits) - 20} more, in the Trace tab")
        self.messages.log(text, found)
        self.info.set_only(html.escape(text))
        if open_tab and not (stay and self.waves.isVisible() and len(trace.hits) == 1 and not trace.note):
            self.messages.open(self.traces)
        self.traces.add(trace, go=open_tab)

    def show_hit(self, hit):
        """Show one place found by a trace: its line, and the diagram it belongs to."""
        module = hit.module
        self._reveal(module, [hit.signal], hit.box)
        self.source.show_file(*hit.where, html.escape(module.module), module)
        self.info.setText(f"{html.escape(hit.kind)} in {html.escape(module.path)}")

    def _reveal(self, module, signals, box=None):
        """Open the diagram that shows a module's signals and highlight them there.

        `box`: path of an instance in the module to select. Returns whether a signal is drawn."""
        if self.schematic and self.here.path == module.path:
            return self.diagram.reveal(signals, box)
        if box:
            here = module
        elif module.symbol.isInterface or not module.has_submodules():
            here, box = self._parent(module), module.path
        else:
            here = module
        if self.schematic or (here and here.path) != (self.here and self.here.path):
            self.go(here)
        if box:
            self.nav.select(box)
        return self.diagram.reveal(signals, box)

    # ---- from the hierarchy and the search
    def _show_module(self, module):
        file, line, _ = module.source()
        self.source.show_file(file, line, html.escape(module.module), module)

    def open_place(self, place):
        """Open an instance, or show the box of one that has nothing to open."""
        module = place.module(self.design)
        if module is None:                       # no source: show where it is used
            self._reveal(self._parent_of(place.path), [], place.path)
            self.source.show_file(*self.design.locate(place.symbol.location),
                                  html.escape(f"no source found for {place.symbol.definitionName}"),
                                  self.here)
            return
        if module.symbol.isInterface:            # a wire
            self._reveal(self._parent(module), [module.path])
        elif not module.has_submodules():
            self._reveal(module, [])
        elif self.schematic or self.here is None or self.here.path != module.path:
            self.go(module)
        self.nav.select(module.path if not module.symbol.isInterface else self.here.path)
        self._show_module(module)
        self.info.setText(html.escape(module.path))

    def open_entry(self, entry):
        """Open what a search found, in the instance nearest to the one shown."""
        if not entry.places:
            file, line, _ = self.design.extent(entry.definition)
            self.source.show_file(file, line, html.escape(entry.name))
            self.info.setText(f"{html.escape(entry.name)} is not used in the design")
            return
        place = entry.places[0]
        if entry.kind != search.SIGNAL:
            self.open_place(place)
            return
        module = place.module(self.design)
        symbols = self.index.signals(module, entry.name)
        drawn = self._reveal(module, [f"{place.path}.{entry.name}"])
        for s in symbols[:1]:
            self.source.show_file(*self.design.locate(s.location), html.escape(entry.module), module)
        self.info.setText(f"<b>{html.escape(entry.name)}</b>: signal in {html.escape(module.path)}"
                          + ("" if drawn else ", not drawn as a wire in this diagram"))

    # ---- from the source to the diagram
    def _name(self, word):
        """What a Word in the source stands for, or None."""
        if self.design is None or self.source.file is None:
            return None
        module = self.index.module_at(self.source.file, word.line, self.source.module)
        if module is None:
            return None
        return self.index.name_at(module, self.source.file, word.line, word.column, word.text,
                                  word.member)

    def click_word(self, word, to_declaration=False):
        """Highlight the signal or instance in the diagram, or go to its declaration."""
        name = self._name(word)
        if name is None:
            return
        if to_declaration:
            self.show_declaration(name)
            return
        self.source.mark_word(word)
        self.source.module = name.module
        where = f"in {html.escape(name.module.path)}"
        text = f"<b>{html.escape(name.text)}</b>"
        if name.box and not name.symbols:
            self._reveal(name.module, [], name.box)
            self.info.setText(f"{text}: instance {where}")
        elif name.symbols:
            # A variable of a block can have the path of a module signal, but is not that signal.
            paths = [s.hierarchicalPath for s in name.symbols
                     if not s.parentScope.isProceduralContext]
            drawn = self._reveal(name.module, paths, name.box)
            if not drawn and not name.box and self.here and self.here.path == name.module.path:
                self.diagram.select(model.LOGIC)
            self.info.setText(f"{text}: signal {where}" + (
                "" if drawn else ", not drawn as a wire in this diagram"))
        else:
            value = getattr(name.declared, "value", None)
            self.info.setText(f"{text}: constant {html.escape(str(value))} {where}")

    def show_declaration(self, name):
        file, line = self.design.locate(name.declared.location)
        self.source.show_file(file, line, "declaration of " + html.escape(name.declared.name),
                              name.module)

    def _word_menu(self, menu, word):
        name = self._name(word)
        if name is None:
            return
        if name.declared is not None:
            menu.addAction(f"Go to declaration of {word.text}", lambda: self.show_declaration(name))
        if name.symbols:
            full = f"{name.module.name}.{name.text}"
            for direction in (tracing.DRIVERS, tracing.LOADS):
                menu.addAction(f"Trace {direction} of {name.text}",
                               lambda d=direction: self.trace(full, name.symbols, d))
            paths = [s.hierarchicalPath for s in name.symbols
                     if not s.parentScope.isProceduralContext]
            if paths and not name.module.symbol.isInterface:
                menu.addAction(f"Show the logic around {name.text}",
                               lambda: self.show_schematic(name.module, name.text, paths))
            if paths:
                self._waves_menu(menu, name.text, name.symbols)

    # ---- schematics
    def show_schematic(self, module, around="", paths=(), remember=True):
        """Show what a module becomes when Yosys compiles it.

        `around`: only the logic around this signal, which has the hierarchical `paths`.
        `remember`: whether Back returns to what is shown now."""
        self._then = around, list(paths), remember
        if module.path in self.netlists:
            self._open_schematic(module, *self._then)
            return
        self._start_yosys(module, yosys_link.SCHEMATIC)

    def _start_yosys(self, module, script, files=None):
        self._estimating = module if script != yosys_link.SCHEMATIC else None
        self.info.setText(f"Compiling {html.escape(module.module)} with Yosys. "
                          "The first time after installing it can take longer")
        self.stop.show()
        self._since = time.monotonic()
        self.compiler.start(module, script, files)

    def _stop_yosys(self):
        self.compiler.cancel()
        self._estimating = None
        self.stop.hide()
        self.info.setText("")

    def _compiled(self, module, data, note):
        self.stop.hide()
        self.info.setText("")
        self.messages.log(f"Yosys compiled {module.module} in {time.monotonic() - self._since:.1f} s")
        locate = self.compiler.locate
        if self._estimating:
            self._estimating = None
            try:
                found = self._estimate(module, data, locate)
            except (OSError, ValueError) as e:
                self._no_estimate(module, f"Cannot read what Yosys wrote: {e}")
                return
            found.note = note
            self.estimates[module.path] = found
            self._open_estimate(found)
            return
        self.netlists[module.path] = Netlist(
            data, module, lambda name: self.index.signals(module, name), locate), note
        self._open_schematic(module, *self._then)

    def _not_compiled(self, module, why):
        self.stop.hide()
        self.info.setText("")
        if self._estimating:
            self._estimating = None
            self._no_estimate(module, why)
        else:
            self.tell(QMessageBox.information, f"No schematic of {module.module}", why)

    def _no_estimate(self, module, why):
        self.tell(QMessageBox.information, f"No estimates for {module.module}", why)

    def _open_schematic(self, module, around, paths, remember):
        netlist, note = self.netlists[module.path]
        page = Schematic(module, netlist, note)
        if around:
            page.around = around
            page.keys, page.boxes = netlist.find(paths)
            if not page.keys and not page.boxes:
                self.tell(QMessageBox.information, f"No logic around {around}",
                           f"{around} is not in the schematic of {module.module}. It is constant, "
                           "or nothing uses it, so Yosys removed it.")
                return
        self._show_page(page, remember)

    def _show_page(self, page, remember=True):
        if self.source.module is None or self.source.module.path != page.module.path:
            file, line, _ = page.module.source()
            self.source.show_file(file, line, html.escape(page.module.module), page.module)
        if remember:
            self.go(page.module, page)
        else:
            self.here, self.schematic = page.module, page
            self.draw()

    def _net_logic(self, net):
        """Show the logic around a net of the diagram."""
        now = self.schematic
        if now:
            self._show_page(Schematic(now.module, now.netlist, now.note, net.name or "a wire",
                                      [net.key]))
        else:
            self.show_schematic(self.here, net.name, [s.hierarchicalPath for s in net.symbols])

    # ---- estimates
    def show_estimate(self, module):
        """List how large and how deep a module is, with everything below it."""
        if module.path in self.estimates:
            self._open_estimate(self.estimates[module.path])
        else:
            self._make_estimate(module)

    def _make_estimate(self, module):
        if self.library is None:
            self._start_yosys(module, yosys_link.GATES)
        else:
            self._start_yosys(module, yosys_link.ADDERS if self.library.adder else yosys_link.CELLS,
                              self.library.files())

    def _estimate(self, module, data, locate):
        """The Estimate from what Yosys wrote; with a library, the smallest of its results."""
        if self.library is None:
            return estimate.read(data, module, self.index, locate)
        registers = self.compiler.output("registers.json")
        results = [data] + ([self.compiler.output("adders.json")] if self.library.adder else [])
        return min((estimate.read(d, module, self.index, locate, self.library, registers)
                    for d in results), key=lambda e: e.square)

    def choose_library(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose the cell library", "",
                                                "Liberty files (*.lib);;All files (*)")
        if paths:
            self.use_library(paths)

    def use_library(self, paths):
        """Estimate with the cells of these .lib files, or with simple gates if there are none."""
        library, error = None, ""
        if paths:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                library = liberty.load(paths)
            except ValueError as e:
                error = str(e)
            finally:
                QApplication.restoreOverrideCursor()
        if error:
            self.tell(QMessageBox.warning, "Cannot use the cell library", error)
            return
        again = self._estimating
        if again is None and not self.estimate_view.isHidden():
            again = self.estimate_view.module
        self.library, self.library_paths, self.estimates = library, paths, {}
        self.path_view.clear()
        if again:
            self._make_estimate(again)

    def _open_estimate(self, found):
        self.estimate_view.show_estimate(found)
        self.path_view.show_estimate(found)

    def show_end(self, end):
        """Show where the deepest path starts or ends: its line, and the diagram it belongs to."""
        if end.module is not None:
            self._reveal(end.module, [s.hierarchicalPath for s in end.symbols], end.box)
        if end.where:
            title = end.module.module if end.module is not None else end.name
            self.source.show_file(*end.where, html.escape(title), end.module)
        self.info.setText(f"<b>{html.escape(end.name)}</b>: {html.escape(end.kind)}")

    # ---- state machines
    def show_states(self, module):
        """Draw the state machines of a module."""
        self._find_states(module)
        self.messages.open(self.state_view)
        found = self.state_view.found
        self.info.setText(f"{len(found) or 'No'} state machine{'s' * (len(found) != 1)} in "
                          f"<b>{html.escape(module.path)}</b>")

    def _find_states(self, module, name=""):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = [] if module.symbol.isInterface else fsm.Machines(self.tracer, module).found
        finally:
            QApplication.restoreOverrideCursor()
        self.state_view.show_machines(module, found, name)

    def _want_states(self):
        """For the tab, if it is opened by itself."""
        if self.design is not None and self.here is not None:
            self._find_states(self.here)

    def show_state_code(self, machine, where):
        self._reveal(machine.module, [f"{machine.module.path}.{machine.name}"])
        self.source.show_file(*where, html.escape(machine.module.module), machine.module)

    # ---- waves
    def toggle_waves(self):
        if self.dump is None:
            self.choose_waves()
        else:
            self._toggle(self.waves)

    def _toggle(self, tab):
        """Show a tab of the panel at the bottom, or hide the panel if that is what it shows."""
        if tab in self.messages.away:
            self.messages.open(tab)
            tab.window().activateWindow()
        elif tab.isVisible():
            self.messages.hide()
        else:
            self.messages.open(tab)
            if tab is self.messages.console:
                tab.setFocus()                   # to type a command

    def choose_waves(self):
        start = str(Path(self.dump.path).parent) if self.dump else ""
        path, _ = QFileDialog.getOpenFileName(self, "Open what a simulation recorded", start,
                                              "Recordings (*.vcd *.fst);;All files (*)")
        if path:
            self.open_waves(path)

    def open_waves(self, path):
        dump = self.load_waves(path)
        if dump is None:
            return False
        if self.dump is None or Path(path) != Path(self.dump.path):
            self.scopes = {}
        self.dump = dump
        again = self.sessions.found_recording()
        if again:
            self.scopes, self.waves.rows[:], restore = again
        self._link()
        if again:
            restore()
        self.messages.log("; ".join(filter(None, [f"Open waves {path}", self._waves_note()])))
        self.messages.open(self.waves)
        if self.design and not self.waves.rows:         # something to begin with
            module = self.here or next(
                (t for t in self.design.tops if self.link.scopes[t.path]), None)
            if module:
                self._add_waves(self._ports(module), quiet=True)
        self.draw()                              # with room for the values
        return True

    def load_waves(self, path):
        """The Dump in a file; None if it cannot be used, or the user did not want to wait."""
        dialog = QProgressDialog(f"Reading {Path(path).name}", "Cancel", 0, 100, self)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(500)

        def progress(part):
            dialog.setValue(min(int(part * 100), 99))
            return not dialog.wasCanceled()
        self.loading += 1
        try:
            dump = waves.load(path, progress)
            if dump:                             # an FST file is read further while it is shown
                dump.on_problem = lambda text: self.unreadable.emit(f"{Path(path).name}: {text}")
            return dump
        except ValueError as e:
            error = str(e)
        finally:
            self.loading -= 1
            dialog.close()
            dialog.deleteLater()
        self.tell(QMessageBox.warning, "Cannot show the waves", error)
        return None

    @Slot(str)
    def _tell_unreadable(self, text):
        if not self._closed:                     # it may arrive after that
            self.tell(QMessageBox.warning, "Cannot show all waves", text)

    def close_waves(self):
        self.dump = None
        self.waves.rows.clear()
        self._link()
        self.draw()

    def _link(self):
        """Connect the design and the dump, after a change of either."""
        self._noted = {}
        self._context = self._base = None
        self._serial += 1
        self.flow_view.clear()                   # it refers to the old ones
        self.activity = None
        self.activity_view.clear()
        self.link = waves.Link(self.dump, self.design, self.scopes) \
            if self.dump and self.design else None
        for row in self.waves.rows:
            row.signal = None
            module = self._parent_of(row.base) if self.link else None
            for s in self.index.signals(module, row.base[len(module.path) + 1:]) if module else []:
                row.signal = next((x for x in self.link.signals(s) if x.path == row.path), None)
                if row.signal:
                    row.signal.radix = row.radix
        self.finder = active.Finder(self.tracer, self.link) if self.link else None
        self.state_view.show_link(self.link, self.dump.time_text if self.dump else str)
        self.waves.show_dump(self.dump, self._waves_note())
        if self.link is None:
            self.activity_action.setChecked(False)
        elif self.activity_action.isChecked() and not self._find_activity():
            self.activity_action.setChecked(False)
        self._update_actions()

    def _waves_note(self):
        if self.link is None:
            return ""
        lost = [top for top, scope in self.link.scopes.items() if scope is None]
        if lost and len(lost) == len(self.link.scopes):
            return f"{lost[0]} was not found in this file. Its menu can set the place"
        text = ", ".join(f"{top} is {s.path}" for top, s in self.link.scopes.items()
                         if s and s.path != top)
        try:
            newest = max(Path(f).stat().st_mtime_ns for f in self.design.files)
        except OSError:
            newest = 0
        if newest > self.dump.stamp[0]:
            text += "; " * bool(text) + "the source is newer than this file"
        return text

    def choose_scope(self):
        """Ask which scope of the dump is the design."""
        top = self.here
        while top and self._parent(top):
            top = self._parent(top)
        top = top or self.design.tops[0]
        paths = [s.path for s in self.dump.root.walk() if s.name]
        now = self.link.scopes[top.path]
        path, ok = QInputDialog.getItem(self, "Place of the design",
                                        f"{top.path} is this scope of the file:", paths,
                                        paths.index(now.path) if now else 0, False)
        if ok:
            self.scopes[top.path] = path
            self._link()
            self.draw()

    # ---- commands in the console
    def context(self):
        """What the commands work on: the design and the recording that are open now."""
        if self._context is None:
            self._context = queries.Context(
                **self.context_parts()[1], window=self, link=self.link, tracer=self.tracer if self.design else None,
                finder=self.nav.finder)
        return self._context

    def context_parts(self):
        """(serial, arguments for another queries.Context of the same): one for another thread shares only
        the design and the recording."""
        if self._base is None:
            base = os.getcwd()
            if self.design:                      # files are named from here, or from where they all are
                folders = {os.path.dirname(f) for f in self.design.files}
                if not all(Path(f).is_relative_to(os.path.realpath(base)) for f in folders):
                    try:
                        base = os.path.commonpath(folders)
                    except ValueError:           # on several drives
                        pass
            self._base = base
        return self._serial, {"design": self.design, "dump": self.dump if self.link else None,
                              "chosen": dict(self.scopes), "base": self._base, "serial": self._serial}

    def command(self, line):
        """Run a line that was typed in the console, and log it with its result."""
        log = self.messages.log
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            name, params = commands.parse(line)
            context, command = self.context(), commands.COMMANDS[name]
            if "at" not in params and context.dump and any(p.name == "at" and p.option for p in command.params):
                params["at"] = context.time_text(self.waves.cursor)
                line = commands.write(name, params)      # so that it means the same later on
            log(f"> {line}", again=True)
            line = ""
            self.messages.console.log.repaint()          # some take a while
            log(*self._answer(command_text.show(name, self.perform(name, params))), again=True)
        except commands.CommandError as e:
            if line:
                log(f"> {line}", again=True)
            log(e.message, e.more.get("candidates", ()), error=True, again=True)
        finally:
            QApplication.restoreOverrideCursor()

    def perform(self, name, params):
        """The result of a command, or CommandError. No message box comes up."""
        self.info.blockSignals(True)             # what it says would come twice in the log
        self._told = []
        try:
            return commands.run(self.context(), name, params)
        finally:
            self._told = None
            self.info.blockSignals(False)

    def _done(self, done, code, otherwise):
        """What was told while a command did something: notes if it was done, else CommandError."""
        if not done:
            raise commands.CommandError(code, "\n".join(self._told) or otherwise)
        return list(self._told)

    @staticmethod
    def _answer(text):
        first, *rest = text.split("\n")
        return first, rest

    def reveal(self, entry):
        self.open_entry(entry)

    def move_cursor(self, time):
        self.waves.canvas.set_cursor(time, reveal=True)
        return self.waves.cursor

    def add_waves(self, symbol, signals):
        """The paths that were not in the waves yet."""
        there = {r.path for r in self.waves.rows}
        self.waves.add([Row(s.path, s, symbol.hierarchicalPath) for s in signals])
        return [s.path for s in signals if s.path not in there]

    def shown_waves(self):
        """(paths, times of the cursors, number of the active one)"""
        canvas = self.waves.canvas
        return [r.path for r in self.waves.rows], list(canvas.cursors), canvas.active

    def remove_waves(self, paths):
        """The paths that were in the waves."""
        rows = [r for r in self.waves.rows if r.path in paths]
        for r in rows:
            self.waves.canvas.remove(r)
        return [r.path for r in rows]

    def open_recording(self, path):
        return self._done(self.open_waves(path), "LOAD_FAILED", "The recording was not opened.")

    def read_again(self):
        return self._done(self.reload(), "LOAD_FAILED", "The source was not read.")

    def save_session(self, path):
        """The file it is in now. Only its own file is replaced."""
        own = self.sessions.path
        path = path or own
        if path is None:
            raise commands.CommandError("INVALID_ARGUMENT", "This session has no file yet. Name one.")
        if os.path.lexists(path) and not (own and os.path.exists(own) and os.path.samefile(path, own)):
            raise commands.CommandError("INVALID_ARGUMENT", f"{Path(path).name} is there already.")
        self._done(self.sessions.save_to(path), "SAVE_FAILED", "The session was not saved.")
        return self.sessions.path

    def _ports(self, module):
        """The symbols behind the ports of a module."""
        found = []
        for p in module.symbol.body.portList:
            if p.kind == model.K.InterfacePort:
                found.append((p.connection or (None, None))[0])
            elif p.kind == model.K.Port:
                found.append(p.internalSymbol)
        return [s for s in found if s is not None]

    def _waves_menu(self, menu, name, symbols, box=None):
        if self.link:
            if box is None and len(symbols) == 1 and self.link.signal(tracing._real(symbols[0])):
                menu.addAction(f"Trace active driver of {name}",
                               lambda: self.trace_active(name.replace("&&", "&"), symbols[0]))
                menu.addAction(f"Trace {name} back through time",
                               lambda: self.trace_back(name.replace("&&", "&"), symbols[0]))
                if self.link.signal(tracing._real(symbols[0])).wave.unknown_near(0) is not None:
                    menu.addAction(f"Trace the origin of X in {name}",
                                   lambda: self.trace_back(name.replace("&&", "&"), symbols[0], True))
            menu.addAction(f"Add {name} to the waves",
                           lambda: self._add_waves(self._ports(box.target) if box else symbols))

    def _add_waves(self, symbols, quiet=False):
        rows = [Row(x.path, x, s.hierarchicalPath) for s in symbols for x in self.link.signals(s)]
        if rows:
            self.messages.open(self.waves)
            self.waves.add(rows)
        elif not quiet:
            self.info.setText(f"Not recorded in {html.escape(Path(self.dump.path).name)}")

    def show_row(self, row):
        """Show a signal of the waves in the diagram, and its declaration."""
        module = self._parent_of(row.base)
        if module is None:
            self.info.setText(f"{html.escape(row.path)} is not in the design")
            return
        drawn = self._reveal(module, [row.path, row.base])
        for s in self.index.signals(module, row.base[len(module.path) + 1:])[:1]:
            self.source.show_file(*self.design.locate(s.location), html.escape(module.module), module)
        self.info.setText(f"<b>{html.escape(row.path)}</b>"
                          + ("" if drawn else ": not drawn as a wire in this diagram"))

    def _row_symbol(self, row):
        """The slang symbol of a signal in the waves; None for an element of an array."""
        module = self._parent_of(row.base)
        names = [row.path] if module else []
        for s in (x for p in names for x in self.index.signals(module, p[len(module.path) + 1:])):
            if self.link.signal(s) is row.signal:
                return s
        return None

    def _row_driver(self, row):
        symbol = self._row_symbol(row)
        if symbol is None:
            self.info.setText("The driver of one element of an array cannot be found")
        else:
            self.trace_active(row.path, symbol)

    def trace_active(self, name, symbol):
        """Go to the code that gave a signal its value at the cursor, and to the time it did."""
        symbol = tracing._real(symbol)
        answer = self.finder.find(symbol, self.waves.cursor)
        if answer is None:
            self.info.setText(f"{html.escape(name)} has no value yet at the cursor")
            return
        signal = self.link.signal(symbol)
        trace = Trace(f"{'Active' if answer.sure else 'Possible'} driver{'s' * (len(answer.hits) != 1)} "
                      f"of {name}", self._declared([symbol]), answer.hits)
        if answer.old:
            trace.value = f"{signal.shown(answer.old)}→{signal.shown(answer.new)}"
            trace.time = self.dump.time_text(answer.time)
        else:
            trace.value = f"{signal.shown(answer.new)} since the start"
        if not answer.sure and answer.missing:
            resized = [p for p in answer.missing if p in self.finder.resized]
            trace.note = "recorded with another width, as if parameters differ: " if resized \
                else "not recorded: "
            trace.note += ", ".join((resized or answer.missing)[:3]) \
                + "…" * (len(resized or answer.missing) > 3)
        elif answer.differs:
            trace.note = "this code gives another value, so the source may not be what was simulated"
        self._show_trace(trace, stay=answer.sure)
        self.waves.canvas.set_cursor(answer.time, reveal=True)

    def _row_flow(self, row, unknown):
        symbol = self._row_symbol(row)
        if symbol is None:
            self.info.setText("One element of an array cannot be traced through time")
        else:
            self.trace_back(row.path, symbol, unknown)

    def trace_back(self, name, symbol, unknown=False):
        """Show how a signal got its value at the cursor, back through registers and logic.

        `unknown`: follow only what is X, to where it comes from."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = flow.Flow(self.finder, symbol, self.waves.cursor, unknown)
            more = found.root is not None and found.grow()
        finally:
            QApplication.restoreOverrideCursor()
        shown = html.escape(name)
        if found.root is None:
            self.info.setText(f"{shown} is never X in this recording" if unknown else
                              f"{shown} has no value yet at the cursor")
            return
        root, origins = found.root, found.origins()
        steps = [(s, h) for s in (origins if unknown and origins else found.steps.values())
                 for h in s.hits[:1]]
        title = f"{'Origin of X in' if unknown else 'Flow of'} {name} " \
                f"({len(origins) if unknown else len(found.steps)}{'+' * more})"
        first = origins[0] if origins else None
        trace = Trace(title, self._declared([symbol]), [h for _, h in steps],
                      f"{root.old}→{root.new}" if root.old else root.new,
                      self.dump.time_text(root.since),
                      f"{first.name} {first.end}" if first else
                      "no origin found: see the ends of the flow" if unknown else "",
                      [(f"{s.old}→{s.new}" if s.old else s.new, self.dump.time_text(s.time))
                       for s, _ in steps])
        self._show_trace(trace, open_tab=False)
        self.messages.open(self.flow_view)
        self.flow_view.show_flow(found, self.dump.time_text, more)
        if first:
            self.show_step(first)

    def show_step(self, step):
        """Show one value of a flow: its code, and the values at the time it ran."""
        self.waves.canvas.set_cursor(step.time, reveal=True)
        if step.hits:
            self.show_hit(step.hits[0])
        elif declared := self._declared([step.symbol]):
            self.show_hit(declared)
        text = f"<b>{html.escape(step.name)}</b>: {html.escape(step.old + '→' if step.old else '')}" \
               f"{html.escape(step.new)} at {self.dump.time_text(step.since)}"
        self.info.setText("; ".join(filter(None, [text, html.escape(step.end), html.escape(step.note)])))

    def _net_signal(self, net):
        """The waves.Signal of a net that stands for exactly one whole signal, or None."""
        if self.link is None or len(net.symbols) != 1:
            return None
        symbol = net.symbols[0]
        if self.schematic and f"{self.here.path}.{net.name}" != symbol.hierarchicalPath:
            return None                          # some bits of it
        return self.link.signal(symbol)

    def _value_size(self, net):
        signal = self._net_signal(net)
        return 2 * signal.longest() + 1 if signal else 0

    def _show_values(self):
        """Write the values at the cursor into the diagram and the source."""
        on = self.link is not None and self.waves.annotate.isChecked()

        def value(net):
            signal = self._net_signal(net) if on else None
            return signal.text(self.waves.cursor) if signal else ""
        self.diagram.show_values(value)
        self.source.editor.viewport().update()

    def _note(self, line):
        """The values of the signals in a line of the source."""
        if self.link is None or not self.waves.annotate.isChecked() or self.source.module is None:
            return ""
        key = self.source.file, self.source.module.path, line
        if key not in self._noted:
            found = {}
            for word in self.source.words(line):
                name = self._name(word)
                if name is None or len(name.symbols) != 1 or name.declared is None \
                        or name.declared.kind == model.K.Field \
                        or name.symbols[0].parentScope.isProceduralContext:
                    continue
                signal = self.link.signal(name.symbols[0])
                if signal:
                    found.setdefault(word.text, signal)
            self._noted[key] = list(found.items())
        return "  ".join(f"{text}={value}" for text, signal in self._noted[key]
                         if (value := signal.text(self.waves.cursor)))

    def report_error(self, kind, error, trace):
        """Show an error in this program in the console, instead of stopping."""
        if issubclass(kind, KeyboardInterrupt):  # Ctrl+C in the terminal
            self.remote.remove_file()
            os._exit(130)
        sys.__excepthook__(kind, error, trace)
        self.messages.log("Error in the viewer:\n" + "".join(
            traceback.format_exception(kind, error, trace)).rstrip(), error=True)
        self.messages.open(self.messages.console)

    def tell(self, show, title, text):
        """A message box, which the log keeps. While a command runs, its answer says it instead."""
        if self._told is not None:
            self._told.append(f"{title}: {text}")
            return
        self.messages.log(f"{title}: {text}", error=True)
        show(self, title, text)

    def closeEvent(self, event):
        if not self.sessions.may_leave():
            event.ignore()
            return
        self._closed = True
        self.remote.stop()
        self.compiler.cancel()
        self.checker.cancel()
        self.messages.attach_all()               # a window left open would keep Bajic running
        super().closeEvent(event)

    def show_asm(self, box):
        """Open the module as a chart in asm2rtl, after checking that it can be converted."""
        folder, module = asm_link.find(), box.module
        try:
            wanted = asm_link.request(box.target)
        except OSError as e:
            self.tell(QMessageBox.warning, "Cannot view as ASM + datapath", str(e))
            return
        check = QProcess(self)

        def finished(code, status):
            check.deleteLater()
            self.info.setText("")
            if code == 0 and status == QProcess.ExitStatus.NormalExit:
                # Detached: the chart stays open, with any edits, when this program quits.
                QProcess.startDetached(*asm_link.command(folder, wanted))
                self.info.setText(f"Opening {html.escape(module)} in asm2rtl")
            else:
                why = bytes(check.readAllStandardError()).decode(errors="replace").strip()
                self.tell(QMessageBox.information, "Cannot view as ASM + datapath",
                           why or "asm2rtl stopped without a message")

        def failed(error):
            if error == QProcess.ProcessError.FailedToStart:
                check.deleteLater()
                self.info.setText("")
                self.tell(QMessageBox.warning, "Cannot start asm2rtl", check.errorString())

        check.finished.connect(finished)
        check.errorOccurred.connect(failed)
        self.info.setText(f"Converting {html.escape(module)}")
        check.start(*asm_link.command(folder, wanted, check=True))

    # ---- drawing
    # ---- clocks
    def show_domains(self, on):
        if on:                                   # one colouring at a time
            self.activity_action.setChecked(False)
            self.lint_action.setChecked(False)
        if on and self.design is not None:
            self._find_clocks()
            self.messages.open(self.clock_view)
        self._color_domains()

    def show_plain(self):
        """The usual colours of the diagram again."""
        self.domains_action.setChecked(False)
        self.lint_action.setChecked(False)
        self.activity_action.setChecked(False)

    def _cleared(self, tab):
        """An emptied tab does not go on colouring the diagram."""
        if tab is self.clock_view:
            self.domains_action.setChecked(False)
        elif tab is self.activity_view:
            self.activity_action.setChecked(False)
        elif tab is self.lint_view:
            self.lint_action.setChecked(False)

    def _want_clocks(self):
        """From the button in the tab, which is also there after the tab was emptied."""
        if self.domains_action.isChecked():
            self.show_domains(True)
        self.domains_action.setChecked(self.design is not None)

    def _read_clocks(self):
        if self.found_clocks is None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.found_clocks = Clocks(self.design)
            finally:
                QApplication.restoreOverrideCursor()
        return self.found_clocks

    def _find_clocks(self):
        self._read_clocks()
        self.clock_view.show_clocks(self.found_clocks)
        self.info.setText(self.clock_view.summary())

    def _color_domains(self):
        if self.activity_action.isChecked() and self.activity:
            self._color_activity()
            return
        if self.lint_action.isChecked() and self.lint:
            self._color_mistakes()
            return
        found = self.found_clocks if self.domains_action.isChecked() else None
        if found is None:
            self.diagram.show_domains()
            return

        def of_box(box):
            if box.kind == "logic":
                there = [found.own.get(box.target.path, {})]
            elif box.kind in ("reg", "gate"):
                there = [found.of_signals(box.paths)] if box.kind == "reg" else []
            else:
                there = [found.of_module(p) for p in box.paths]
            return sorted({d for t in there for d in t}, key=lambda d: d.number)

        def of_net(net):
            paths = net.paths or [s.hierarchicalPath for s in net.symbols]
            domains = {found.wires[p] for p in paths if p in found.wires}
            return domains.pop() if len(domains) == 1 and next(iter(domains)) in found.domains else None
        self.diagram.show_domains(of_box, of_net)

    def show_crossing(self, crossing, source):
        """Show the register that samples a signal of another clock, or where the signal is from."""
        if source and crossing.source_hit is None:           # an input of the design
            hit = self._declared([crossing.symbol])
        else:
            hit = crossing.source_hit if source else crossing.hit
        self.show_hit(hit)
        clock = crossing.start if source else crossing.end
        self.info.set_only(html.escape(
            f"{crossing.source if source else crossing.target}"
            + (f", clock {clock.name}" if clock else "") + f"; {crossing.what}"))

    def show_clock(self, domain):
        hit = self._declared([domain.symbol])
        if hit:
            self.show_hit(hit)

    # ---- activity
    def show_activity(self, on):
        if on:
            if not self.link or not (self.activity or self._find_activity()):
                self.activity_action.setChecked(False)
                return
            self.domains_action.setChecked(False)
            self.lint_action.setChecked(False)
            self.activity_view.show_activity(self.activity, self.dump.time_text)
            self.messages.open(self.activity_view)
            self.info.setText(self.activity_view.summary())
        self._color_domains()

    def _want_activity(self):
        """From the buttons in the tab: read the recording, again if another part of it is wanted."""
        if self.link is None:
            self.choose_waves()
            if self.link is None:
                return
        if self._find_activity():
            if self.activity_action.isChecked():
                self.show_activity(True)
            self.activity_action.setChecked(True)

    def _find_activity(self):
        """Read how much each signal changes. Returns whether that is known now."""
        start = end = None
        if self.activity_view.part.isChecked():
            times = self.waves.canvas.cursors[:2]
            if None in times or times[0] == times[1]:
                self.info.setText("Place Cursor 1 and Cursor 2 in the waves first: "
                                  "the time between them counts")
                return False
            start, end = sorted(times)
        dialog = QProgressDialog("Reading how much signals change", "Cancel", 0, 100, self)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(500)

        def progress(part):
            dialog.setValue(min(int(part * 100), 99))
            return not dialog.wasCanceled()
        try:
            self.activity = Activity(self.link, self._read_clocks(), start, end, progress)
        except Cancelled:
            return False
        finally:
            dialog.close()
            dialog.deleteLater()
        self.activity_view.show_activity(self.activity, self.dump.time_text)
        return True

    def _color_activity(self):
        found = self.activity

        def of_box(box):
            if box.kind == "logic":
                rate = found.of_code(box.target.path)
            elif box.kind == "reg":
                rate = found.of_signals(box.paths)
            elif box.kind in ("hier", "rtl"):
                rates = [r for p in box.paths if (r := found.of_module(p)) is not None]
                rate = max(rates, default=None)
            else:
                rate = None
            return None if rate is None else [step(rate)]

        def of_net(net):
            rate = found.of_signals(net.paths or [s.hierarchicalPath for s in net.symbols])
            return None if rate is None else step(rate)
        self.diagram.show_domains(of_box, of_net)

    def show_signal(self, symbol, hit, text):
        """Show a signal of the Activity tab: the code in `hit`, or its declaration."""
        hit = hit or self._declared([symbol])
        if hit:
            self.show_hit(hit)
            self.info.set_only(html.escape(text))

    def _show_part(self, path):
        module = self.design.find(path)
        if module:
            self._reveal(module, [], None if module.has_submodules() else path)
            self._show_module(module)

    def _activity_menu(self, menu, symbol):
        name = symbol.hierarchicalPath
        self._waves_menu(menu, name.replace("&", "&&"), [symbol])
        for direction in (tracing.DRIVERS, tracing.LOADS):
            menu.addAction(f"Trace {direction} of {name}".replace("&", "&&"),
                           lambda d=direction: self.trace(name, [symbol], d))

    # ---- lint
    def show_lint(self, on):
        if on:
            self.domains_action.setChecked(False)
            self.activity_action.setChecked(False)
            if self.design is not None:
                self._find_mistakes()
                self.messages.open(self.lint_view)
        self._color_domains()

    def _want_lint(self):
        """From the button in the tab, which is also there after the tab was emptied."""
        if self.lint_action.isChecked():
            self.show_lint(True)
        self.lint_action.setChecked(self.design is not None)

    def _find_mistakes(self):
        if self.lint is None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                self.lint = Lint(self.design, self.tracer)
            finally:
                QApplication.restoreOverrideCursor()
            self._checker_note = "Verilator is running…" if self.checker.start(self.design) else \
                "Verilator is not installed, so only Bajic's own checks were made"
        self.lint_view.show_lint(self.lint, self._checker_note)
        self.info.setText(self.lint_view.summary())

    def _checked(self, design, reports, problem):
        """Verilator is ready: add its warnings to the list and the diagram."""
        if design is not self.design or self.lint is None:
            return
        self.lint.add_reports(reports)
        n = self.lint.verilator
        self._checker_note = f"with {n:,} warning{'s' * (n != 1)} of Verilator"
        errors = sum(r.error for r in reports)
        if problem:
            self._checker_note = f"Verilator did not finish: {problem}"
        elif errors:
            self._checker_note += f", which stopped early because of {errors:,} error{'s' * (errors != 1)}"
        self.messages.log(f"Lint: {self._checker_note}", error=bool(problem))
        if self.lint_view.lint is None:          # emptied in the meantime
            return
        self.lint_view.show_lint(self.lint, self._checker_note)
        self.info.setText(self.lint_view.summary())
        self._color_domains()

    def _color_mistakes(self):
        def of_box(box):
            if box.kind == "logic":
                return self.lint.of_code(box.target.path)
            return self.lint.of_boxes(box.paths) if box.kind in ("hier", "rtl") else []

        def of_net(net):
            status = self.lint.of_signals(net.paths or [s.hierarchicalPath for s in net.symbols])
            return LEVELS.get(status)
        self.diagram.show_domains(lambda box: [LEVELS[f.status] for f in of_box(box)[:1]], of_net,
                                  lambda box: badge(of_box(box)))

    def show_finding(self, finding):
        """Show the code of a finding, in the instance that is open if it is one of those."""
        here = self.here.path if self.here else None
        module = self.design.find(here) if here in finding.paths else finding.hit.module
        if module is None:                       # a package, for example
            self.source.show_file(*finding.hit.where, "")
            self.info.setText(html.escape(finding.what))
            return
        signals = [s for s in finding.signals if s.startswith(module.path + ".")] or finding.signals
        box = next((b for b in finding.boxes if b.startswith(module.path + ".")), None)
        self._reveal(module, signals, box)
        self.source.show_file(*finding.hit.where, html.escape(module.module), module)
        about = f"{finding.name}: {finding.what}" if finding.name else finding.what
        self.info.setText(html.escape(f"{about}, in {module.path}"))

    def draw(self):
        if self.design is None:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        text, page = "", self.schematic
        try:
            if page:
                complete = True
                if page.around:
                    contents, complete = page.netlist.around(page.keys, page.boxes)
                else:
                    contents = page.netlist.contents()
                count = len(contents.boxes)
                text = f"{count} cell{'s' * (count != 1)}" if complete else \
                    f"Only the nearest {count} cells"
                text = "; ".join(filter(None, [text if count else "", html.escape(page.note)]))
            elif self.here:
                contents = self.here.contents(self.arrays.isChecked())
            else:
                contents = model.tops_contents(self.design)
            self.diagram.symbols = self.symbols.isChecked()
            self.diagram.show_contents(contents, self.clocks.isChecked())
            self._color_domains()
            self._show_values()
        finally:
            QApplication.restoreOverrideCursor()
        shown = self.here.path if self.here else "the top modules"
        if page:
            shown += f", {'logic around ' + page.around if page.around else 'schematic'}"
        if shown != self._shown:
            self._shown = shown
            self.messages.log(f"Show {shown}")
        self.info.setText(text)
        if page and page.keys:
            self.diagram.light_nets(page.keys)
        self.nav.select(self.here.path if self.here else "")
        self._update_crumbs()
        self._update_actions()

    def _update_crumbs(self):
        steps = [("", "Top modules")]
        here, trail = self.here, []
        while here:
            trail.append(here)
            here = self._parent(here)
        for m in reversed(trail):
            shown = m.path[len(steps[-1][0]) + 1:] if steps[-1][0] else m.path
            steps.append((m.path, f"{shown} ({m.module})"))
        if self.schematic:
            steps.append(("#schematic", "schematic"))
            if self.schematic.around:
                steps.append(("", f"logic around {self.schematic.around}"))
        links = [f'<a href="{html.escape(p) or "/"}">{html.escape(t)}</a>' for p, t in steps[:-1]]
        self.crumbs.setText(" &nbsp;›&nbsp; ".join(links + [f"<b>{html.escape(steps[-1][1])}</b>"]))

    def _crumb_clicked(self, path):
        if path == "#schematic":
            now = self.schematic
            self.go(now.module, Schematic(now.module, now.netlist, now.note))
        else:
            self.go(None if path == "/" else self.design.find(path))

    def _update_actions(self):
        self.reload_action.setEnabled(self.design is not None)
        self.sessions.update_actions()
        self.domains_action.setEnabled(self.design is not None)
        self.lint_action.setEnabled(self.design is not None)
        self.activity_action.setEnabled(self.link is not None)
        self.back_action.setEnabled(bool(self.history))
        self.up_action.setEnabled(self.here is not None)


def main():
    cli.run_commands()                           # which leaves, if there are any
    args = cli.arguments()
    saved = args.saved
    app = QApplication(sys.argv[:1])
    theme.apply()
    window = Window(args.defines, args.incdirs)
    sys.excepthook = window.report_error
    window.show()
    if saved:
        window.sessions.open(args.paths[0], args.waves)
    if args.library:
        window.use_library(args.library)
    if args.paths and not saved:
        window.open(args.paths)
    if args.waves and not saved:
        window.open_waves(args.waves)
    window.remote.name = args.name or ""
    if args.listen is not None:
        if why := window.remote.start(args.listen, args.edit):
            print(f"bajic: {why}", file=sys.stderr, flush=True)
        else:
            file = window.remote.file
            print(f"Programs can connect to 127.0.0.1:{window.remote.server.port}. The session key is "
                  + (f"in {file}" if file else "in the settings menu"), flush=True)
    code = app.exec()
    cli.leave(code)


if __name__ == "__main__":
    main()

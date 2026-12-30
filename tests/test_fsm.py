"""State machines: reading them from the code, and following them in a recording."""
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

import active
import bajic
import fsm
import model
import tracing
import waves

RTL = """
module ctrl(input logic clk, rst_n, go, stop, hold, output logic busy);
  typedef enum logic [2:0] {IDLE, LOAD, RUN, DONE} state_t;
  state_t state;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) state <= IDLE;                        // RESET
    else begin
      case (state)
        IDLE: if (go) state <= LOAD;                  // GO
        LOAD: state <= RUN;                           // LOADED
        RUN: if (hold) state <= RUN;                  // HOLD
          else if (stop) state <= DONE;               // STOP
        DONE: state <= IDLE;                          // AGAIN
        default: state <= IDLE;                       // ILLEGAL
      endcase
      if (stop && state == LOAD) state <= DONE;       // ABORT
    end
  assign busy = state != IDLE;
endmodule
"""

SIGNALS = {"clk": 1, "rst_n": 1, "go": 1, "stop": 1, "hold": 1, "busy": 1, "state": 3}
# The clock rises at 5, 15, 25, ...
CHANGES = {0: dict(clk=0, rst_n=0, go=0, stop=0, hold=0, busy=0, state=0), 2: dict(rst_n=1), 12: dict(go=1),
           25: dict(state=1, busy=1), 35: dict(state=2), 37: dict(hold=1, go=0), 52: dict(hold=0, stop=1),
           55: dict(state=3), 65: dict(state=0, busy=0), 72: dict(state=6), 75: dict(state=0), 82: dict(go=1, stop=0),
           85: dict(state=1), 92: dict(stop=1), 95: dict(state=3), 97: dict(rst_n=0, state=0)}
CHANGES[15] = dict(state=1, busy=1)
CHANGES[25] = dict(state=2)
del CHANGES[35]


def vcd(without=()):
    out = ["$timescale 1ns $end", "$scope module ctrl $end"]
    out += [f"$var wire {w} {n} {n} [{w - 1}:0] $end" for n, w in SIGNALS.items() if n not in without]
    out += ["$upscope $end", "$enddefinitions $end"]
    for time in sorted({*CHANGES, *range(5, 105, 5)}):
        values = dict(CHANGES.get(time, {}))
        if time % 5 == 0 and time:
            values["clk"] = time // 5 % 2
        out += [f"#{time}", *(f"b{v:b} {n}" for n, v in values.items() if n not in without)]
    return "\n".join(out) + "\n"


def line_of(mark, text=RTL):
    return next(i for i, t in enumerate(text.split("\n"), 1) if f"// {mark}" in t)


def read(tmp_path, text, name=None):
    (tmp_path / "t.sv").write_text(text)
    design = model.load([tmp_path / "t.sv"])
    return fsm.Machines(tracing.Tracer(design), design.tops[0]).found


def shown(m):
    """{(from, to, condition, line)} of a machine."""
    return {({"": "any"}.get(t.source) or (t.source if t.source == fsm.OTHER else m.state(t.source)),
             m.state(t.to) if t.to else t.text, t.condition, t.where and t.where[1]) for t in m.transitions}


@pytest.fixture
def ctrl(tmp_path):
    m, = read(tmp_path, RTL)
    return m


def watch(m, tmp_path, without=()):
    (tmp_path / "t.vcd").write_text(vcd(without))
    return m.watch(waves.Link(waves.load(tmp_path / "t.vcd"), m.module.design))


# ---- the code

def test_one_process(ctrl):
    assert [ctrl.state(s) for s in ctrl.states] == ["IDLE", "LOAD", "RUN", "DONE"] and ctrl.state(ctrl.reset) == "IDLE"
    assert shown(ctrl) == {
        ("any", "IDLE", "!rst_n", line_of("RESET")),
        ("IDLE", "LOAD", "go", line_of("GO")), ("IDLE", "IDLE", "!go", None),
        ("LOAD", "DONE", "stop && state == LOAD", line_of("ABORT")),     # the later assignment wins
        ("LOAD", "RUN", "!(stop && state == LOAD)", line_of("LOADED")),
        ("RUN", "RUN", "hold", line_of("HOLD")), ("RUN", "DONE", "!hold and stop", line_of("STOP")),
        ("RUN", "RUN", "!hold and !stop", None),
        ("DONE", "IDLE", "", line_of("AGAIN")), ("other", "IDLE", "", line_of("ILLEGAL"))}
    assert [t.condition for t in ctrl.transitions if t.reset] == ["!rst_n"]


TWO = """
module two(input logic clk, rst, a, b, input logic [1:0] k, output logic q);
  localparam S0 = 0, S1 = 1, S2 = 2;
  reg [1:0] cs, ns;
  wire start = cs == S0 && a;
  always @(posedge clk) if (rst) cs <= S0; else cs <= ns;
  always @* begin
    ns = cs;
    case (cs)
      S0: if (start) ns = S1;
      S1: case (k) 0: ns = S0; 1, 2: ns = S2; default: ; endcase
      S2: ns = b ? S0 : S1;                           // CHOICE
      default: ns = 2'bxx;
    endcase
  end
  assign q = cs[0];
endmodule
"""


def test_two_processes(tmp_path):
    m, = read(tmp_path, TWO)
    assert m.name == "cs" and [m.state(s) for s in m.states] == ["S0", "S1", "S2"]
    found = {(a, b, c) for a, b, c, _ in shown(m)}
    assert found >= {("any", "S0", "rst"), ("S0", "S1", "start"), ("S0", "S0", "!start"), ("S1", "S0", "k == 0"),
                     ("S1", "S2", "k == 1 or 2"), ("S1", "S1", "k is not 0 or 1 or 2"), ("S2", "S0", "b"), ("S2", "S1", "!b")}
    assert not any(a in ("S1", "S2") and "start" in c for a, _, c in found)      # the wire follows from the state


def test_other_ways_to_write_it(tmp_path):
    m, = read(tmp_path, """
module hot(input logic clk, rst_n, go, input logic [3:0] req, output logic [2:0] state);
  localparam A = 0, B = 1, C = 2;
  logic [2:0] next;
  always_comb begin
    next = '0;
    case (1'b1)
      state[A]: if (go) next[B] = 1; else next[A] = 1;
      state[B]: next[C] = 1;
      state[C]: next[A] = 1;
    endcase
  end
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) state <= 3'b001; else state <= next;
endmodule""")
    assert m.states == ["001", "010", "100"] and {(a, b, c) for a, b, c, _ in shown(m) if a not in ("any", "other")} == {
        ("1", "2", "go"), ("1", "1", "!go"), ("2", "4", ""), ("4", "1", "")}
    m, = read(tmp_path, """
module loop(input logic clk, rst, input logic [3:0] req);
  enum logic {WAIT, WORK} st;
  logic [1:0] n;
  always_ff @(posedge clk)
    if (rst) {st, n} <= '0;
    else case (st)
      WAIT: for (int i = 0; i < 4; i++) if (req[i]) begin st <= WORK; n <= i; end
      WORK: if (&n) st <= WAIT; else n <= n + 1;
    endcase
endmodule""")
    assert {(a, b) for a, b, *_ in shown(m)} >= {("any", "WAIT"), ("WAIT", "WORK"), ("WAIT", "WAIT"), ("WORK", "WAIT")}
    assert next(c for a, b, c, _ in shown(m) if (a, b) == ("WAIT", "WORK")).startswith("in the loop at line 8")


def test_the_next_state_of_an_enum(tmp_path):
    m, = read(tmp_path, """
module fun(input logic clk, rst);
  enum logic {A, B} st;
  always_ff @(posedge clk) if (rst) st <= A; else st <= st.next();
endmodule""")
    assert {(a, b) for a, b, *_ in shown(m)} == {("any", "A"), ("A", "B"), ("B", "A")}


def test_what_is_no_state_machine(tmp_path):
    found = read(tmp_path, """
module none(input logic clk, rst, input logic [1:0] sel, d, output logic [1:0] q);
  typedef enum logic [1:0] {A, B, C} e;
  e now, late;
  logic [3:0] count;
  always_ff @(posedge clk) begin
    late <= now;
    count <= count + 1;
    case (count) 3: q <= d; 5: q <= 0; default: ; endcase
  end
  always_comb case (sel) 0: now = A; 1: now = B; default: now = C; endcase
endmodule""")
    assert found == []


@pytest.mark.parametrize("code, why", [
    ("always_ff @(posedge clk) if (rst) st <= A; else if (st == A) st <= B;\n"
     "always_ff @(negedge clk) if (st == B) st <= A;", "assigned in more than one place"),
    ("always_ff @(posedge clk) if (rst) st <= A; else st <= f(st, d);\n"
     "function automatic e f(e s, logic d); return d ? B : s; endfunction", "cannot be followed"),
    ("always_ff @(posedge clk) if (rst) st <= A; else if (st == A) st[d] <= 1;", "not constant")])
def test_problems_have_a_reason_and_a_line(tmp_path, code, why):
    p, = read(tmp_path, "module bad(input logic clk, rst, d);\ntypedef enum logic [1:0] {A, B} e;\ne st;\n" + code
              + "\nendmodule")
    assert isinstance(p, fsm.Problem) and why in p.why and p.where[1] >= 4


# ---- the recording

def test_at_the_cursor(ctrl, tmp_path):
    w = watch(ctrl, tmp_path)

    def at(time):
        s = w.at(time)
        r = s.change
        assert r is None or r.sure or r.why
        return s, r and r.sure and (r.time, r.taken[0].where[1])
    assert at(3)[0].change is None and at(3)[0].stay is None and ctrl.state(at(3)[0].bits) == "IDLE"
    assert at(20)[1] == (15, line_of("GO")) and at(20)[0].since == 15
    assert at(30)[1] == (25, line_of("LOADED"))
    s, change = at(50)                                                   # a self-loop with an assignment
    assert change == (25, line_of("LOADED")) and s.stay.time == 45 and s.stay.sure
    assert s.stay.taken[0].where[1] == line_of("HOLD")
    assert at(60)[1] == (55, line_of("STOP")) and at(66)[1] == (65, line_of("AGAIN"))
    assert at(96)[1] == (95, line_of("ABORT"))
    s, change = at(99)                                                   # reset without a clock edge
    assert change == (97, line_of("RESET")) and s.change.taken[0].reset


def test_an_illegal_code(ctrl, tmp_path):
    w = watch(ctrl, tmp_path)
    s = w.at(73)
    assert not s.legal and s.bits == "110" and ctrl.state(s.bits) == "6"
    assert not s.change.sure and s.change.taken == [] and "no such transition" in s.change.why
    s = w.at(76)
    assert s.legal and s.change.sure and s.change.taken[0].where[1] == line_of("ILLEGAL")


def test_a_condition_that_was_not_recorded(ctrl, tmp_path):
    w = watch(ctrl, tmp_path, without=["stop"])
    r = w.at(60).change                                                  # seen, but without the reason
    assert not r.sure and [t.where[1] for t in r.taken] == [line_of("STOP")] and "stop is not recorded" in r.why
    assert [r.truth[g] for g in r.taken[0].guards if not g.quiet] == [True, None]
    assert w.at(20).change.sure                                          # others do not need it
    assert "state is not recorded" in watch(ctrl, tmp_path, without=["state"]).at(20).why
    r = watch(ctrl, tmp_path, without=["clk", "rst_n"]).at(20).change
    assert not r.sure and "is not recorded" in r.why and r.taken


def test_it_agrees_with_the_active_driver(ctrl, tmp_path):
    w, design = watch(ctrl, tmp_path), ctrl.module.design
    finder = active.Finder(tracing.Tracer(design), w.link)
    for time in (15, 25, 55, 65, 75, 85, 95, 97):
        r, answer = w.at(time).change, finder.find(ctrl.symbol, time)
        assert r.sure and r.taken[0].where in {h.where for h in answer.hits} and r.time == answer.time


def test_two_processes_in_a_recording(tmp_path):
    m, = read(tmp_path, TWO)
    (tmp_path / "t.vcd").write_text("""$timescale 1ns $end
$scope module two $end
""" + "\n".join(f"$var wire {w} {n} {n} $end" for n, w in
                dict(clk=1, rst=1, a=1, b=1, k=2, q=1, cs=2, ns=2, start=1).items()) + """
$upscope $end
$enddefinitions $end
#0
b0 clk
b0 rst
b0 a
b1 b
b0 k
b10 cs
b0 ns
b0 start
#5
b1 clk
b0 cs
""")
    r = m.watch(waves.Link(waves.load(tmp_path / "t.vcd"), m.module.design)).at(6).change
    assert r.sure and r.taken[0].condition == "b" and r.taken[0].where[1] == line_of("CHOICE", TWO)


# ---- the window

@pytest.fixture
def window(app, monkeypatch):
    told = []
    for kind in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, kind, lambda *a: told.append(a[1:]))
    w = bajic.Window()
    w.told = told
    w.show()
    yield w
    assert not told
    w.close()


def test_the_tab(window, tmp_path):
    (tmp_path / "t.sv").write_text(RTL + """
module top(input logic clk, rst_n, go, stop, hold, output logic busy);
  ctrl u (.*);
endmodule""")
    (tmp_path / "t.vcd").write_text(vcd().replace("$scope module ctrl $end", "$scope module top $end\n" + "\n".join(
        f"$var wire 1 {n} {n} $end" for n in SIGNALS if n != "state") + "\n$scope module u $end").replace(
        "$upscope $end", "$upscope $end\n$upscope $end"))
    window.open([str(tmp_path / "t.sv")])
    view = window.state_view
    window.messages.open(view)                                           # by itself: the module that is shown
    assert "No state machine was found in <b>top</b>" in view.title.text() and view.both.isHidden()
    box = next(b.box for b in window.diagram.boxes if b.box.name == "u")
    next(a for a in window.diagram.menu_for(box).actions() if a.text() == "Show state machines").trigger()
    m = view.machine
    assert m.name == "state" and len(view.graph.nodes) == 4 and view.list.topLevelItemCount() == len(m.transitions)
    assert "With a recording" in view.now.text() and not any(a.taken for a in view.graph.arrows)
    rects = [n.rect.translated(n.pos()) for n in view.graph.nodes.values()]
    assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])

    def line():
        return window.source.editor.textCursor().blockNumber() + 1
    go = next(t for t in m.transitions if t.condition == "go")
    view.graph.arrow_clicked.emit([go])                                  # its assignment, and its condition
    assert line() == go.where[1] == line_of("GO") and view.list.currentItem() is view._items[go]
    view.list.itemClicked.emit(view._items[go].child(1), 0)
    assert line() == go.guards[1].where[1]
    view.graph.state_clicked.emit(m.states[2])
    assert view.graph.nodes[m.states[2]].selected and view.list.currentItem().text(0) == "RUN"

    window.open_waves(str(tmp_path / "t.vcd"))
    window.messages.open(view)
    window.waves.canvas.set_cursor(50)
    nodes = view.graph.nodes
    assert [m.state(s) for s, n in nodes.items() if n.current] == ["RUN"]
    assert {(m.state(t.source), a.taken) for a in view.graph.arrows if a.taken for t in a.transitions} \
        == {("LOAD", "sure"), ("RUN", "sure")}
    assert "<b>RUN</b> since 25 ns, from <b>LOAD</b>: !(stop &amp;&amp; state == LOAD)" in view.now.text()
    assert "It stayed at the clock edge at 45 ns: hold" in view.now.text()
    window.waves.canvas.set_cursor(73)
    assert "<b>6</b>, which is not a state" in view.now.text() and "no such transition" in view.now.text()
    assert not any(n.current for n in nodes.values())
    view.waves.click()
    assert any(r.path == "top.u.state" for r in window.waves.rows)

    window.messages.open(view)
    window.reload()                                                      # keeps what is shown
    assert view.machine is not m and view.machine.name == "state" and view.now.text()
    window.close_waves()
    assert "With a recording" in view.now.text()
    window.messages.setCurrentWidget(view)
    window.messages._clear()
    assert view.machine is None and view.title.text() == state_hint()


def state_hint():
    import state_view
    return state_view.HINT


def test_one_that_cannot_be_read(window, tmp_path):
    (tmp_path / "t.sv").write_text("""module bad(input logic clk, rst, d);
  enum logic [1:0] {A, B} st;
  always_ff @(posedge clk) if (rst) st <= A; else if (st == A) st[d] <= 1;
endmodule""")
    window.open([str(tmp_path / "t.sv")])
    window.show_states(window.design.tops[0])
    view = window.state_view
    item = view.list.topLevelItem(0)
    assert view.graph.isHidden() and "not constant" in item.text(2) and item.text(3) == "t.sv:3"
    view.list.itemClicked.emit(item, 0)
    assert window.source.editor.textCursor().blockNumber() == 2
    QApplication.processEvents()

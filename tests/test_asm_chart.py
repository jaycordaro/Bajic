"""ASM charts of state machines, and the path through them in a recording."""
import asm_chart
from asm_chart import EXIT, OUTPUT, STATE, TEST
from test_fsm import RTL, TWO, ctrl, line_of, read, vcd, watch, window  # noqa: F401


def told(m, name, chart=None):
    """The chart of a state as nested lists: what is assigned, {way out: the rest} and the next state."""
    chart = chart or asm_chart.Chart(m)

    def tell(b):
        if b.kind == EXIT:
            return ["stays" if b.stays else b.text]
        if b.kind == TEST:
            return [b.text, {label: tell(n) for _, label, n in b.outs}]
        return [o.text for o in b.ops] + tell(b.outs[0][2])
    return tell(chart.starts[next((s for s in m.states if m.state(s) == name), asm_chart.OTHER)])


def test_one_process(ctrl):
    assert told(ctrl, "IDLE") == ["go", {"yes": ["LOAD"], "no": ["stays"]}]
    assert told(ctrl, "LOAD") == ["busy = 1", "stop && state == LOAD", {"yes": ["DONE"], "no": ["RUN"]}]   # the later one wins
    assert told(ctrl, "RUN") == ["busy = 1", "hold", {"yes": ["RUN"], "no": ["stop", {"yes": ["DONE"], "no": ["stays"]}]}]
    assert told(ctrl, "DONE") == ["busy = 1", "IDLE"] and told(ctrl, "other codes") == ["busy = 1", "IDLE"]


def test_two_processes(tmp_path):
    m, = read(tmp_path, TWO)
    assert told(m, "S0") == ["start = cs == S0 && a", "start", {"yes": ["S1"], "no": ["S0"]}]
    assert told(m, "S1") == ["q = 1", "k", {"0": ["S0"], "1 or 2": ["S2"], "otherwise": ["S1"]}]
    assert told(m, "S2") == ["b", {"yes": ["S0"], "no": ["S1"]}]


DATA = """
module data(input logic clk, rst_n, go, last, wr, input logic [7:0] d, output logic ready, valid, done, output logic [7:0] sum);
  typedef enum logic [1:0] {IDLE, ADD, OUT} state_t;
  state_t st, nx;
  logic [7:0] other;
  always_comb begin
    nx = st; ready = 0; valid = 0;
    unique case (st)
      IDLE: begin ready = 1; if (go) nx = ADD; end
      ADD: if (last) nx = OUT;
      OUT: begin valid = 1; nx = IDLE; end
      default: nx = IDLE;
    endcase
  end
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) st <= IDLE; else st <= nx;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin sum <= 0; done <= 0; end
    else begin
      done <= 0;
      if (st == IDLE && go) sum <= 0;
      if (st == ADD) begin sum <= sum + d; if (last) done <= 1; end          // SUM
      if (wr) other <= d;
    end
endmodule
"""


def test_outputs_and_registers(tmp_path):
    m, = read(tmp_path, DATA)
    chart = asm_chart.Chart(m)
    assert {o.text for o in chart.always} == {"ready = 0", "valid = 0", "done <= 0", "depending on wr: see the code"}
    assert told(m, "ADD", chart) == ["sum <= sum + d", "last", {"yes": ["done <= 1", "OUT"], "no": ["ADD"]}]    # one decision
    assert told(m, "OUT", chart) == ["valid = 1", "IDLE"]
    assert told(m, "IDLE", chart)[0] == "ready = 1"
    op = chart.starts[m.states[1]].ops[0]
    assert op.where[1] == line_of("SUM", DATA)


def test_ways_meet_again(tmp_path):
    tests = " ".join(f"if (c[{i}]) r[{i}] <= 1;" for i in range(12))
    m, = read(tmp_path, f"""
module many(input logic clk, rst, input logic [11:0] c, output logic [11:0] r);
  enum logic {{A, B}} st;
  always_ff @(posedge clk) if (rst) st <= A; else case (st)
    A: begin {tests} if (c == 3) st <= B; end
    B: st <= A;
  endcase
endmodule""")
    chart = asm_chart.Chart(m)
    assert len(chart.starts[m.states[0]].all()) == 1 + 2 * 12 + 1 + 2 and not chart.cut      # and not 2 ** 12


def test_places(tmp_path):
    m, = read(tmp_path, DATA)
    for start in asm_chart.Chart(m).starts.values():
        for b in start.all():
            b.w, b.h = 100, 40
        placed = asm_chart.arrange(start)
        boxes = [(b.x - b.w / 2, b.y, b.x + b.w / 2, b.y + b.h) for b in placed.blocks]
        assert all(a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
                   for i, a in enumerate(boxes) for b in boxes[i + 1:])
        assert all(0 <= x0 and x1 <= placed.width and y1 <= placed.height for x0, _, x1, y1 in boxes)
        for b, i, points in placed.lines:
            end = b.outs[i][2]
            assert points[-1][1] == end.y and abs(points[-1][0] - end.x) <= end.w / 2
            assert all(p[0] == q[0] or p[1] == q[1] for p, q in zip(points, points[1:]))


def path(chart, w, time):
    seen = w.at(time)
    r = seen.stay or seen.change
    way, sure = chart.follow(w, r.old, r.new, r.time)
    return [b.text for b in chart.starts[r.old].all() if b in way and b.kind in (STATE, TEST, EXIT)], sure


def test_path_in_a_recording(ctrl, tmp_path):
    chart, w = asm_chart.Chart(ctrl), watch(ctrl, tmp_path)
    assert path(chart, w, 26) == (["LOAD", "stop && state == LOAD", "RUN"], True)
    assert path(chart, w, 46) == (["RUN", "hold", "RUN"], True)
    assert path(chart, w, 56) == (["RUN", "hold", "stop", "DONE"], True)
    w = watch(ctrl, tmp_path, without=("hold",))
    texts, sure = path(chart, w, 56)
    assert texts[0] == "RUN" and texts[-1] == "DONE" and not sure


def test_in_the_window(window, tmp_path):
    (tmp_path / "t.sv").write_text(RTL)
    window.open([str(tmp_path / "t.sv")])
    window.show_states(window.design.tops[0])
    view = window.state_view
    view.kinds.button(1).click()
    chart, m = view.chart, view.machine
    assert view.graph.isHidden() and not chart.isHidden() and list(chart.chart.starts)[:4] == m.states
    assert "Double-click" in view.now.text() and chart._start(m.reset).reset
    run = next(b for b in chart.boxes if b.kind == STATE and b.text == "RUN")
    test = next(b for b in run.all() if b.kind == TEST and b.text == "stop")
    chart.clicked(chart.boxes[test], chart.boxes[test].pos())
    assert window.source.editor.textCursor().blockNumber() + 1 == line_of("STOP")
    go = next(t for t in m.transitions if t.source == m.reset and t.where)
    view.list.setCurrentItem(view._items[go])                             # shows its end in the chart
    assert [b.text for b, x in chart.boxes.items() if x.selected] == ["LOAD"] and chart.frames[go.source].selected

    (tmp_path / "t.vcd").write_text(vcd())
    window.open_waves(str(tmp_path / "t.vcd"))
    window.messages.open(view)
    window.waves.canvas.set_cursor(56)
    assert [b.text for b, x in chart.boxes.items() if x.current] == ["DONE"]
    assert [b.text for b, x in chart.boxes.items() if x.taken == "sure"] == ["RUN", "hold", "stop", "DONE"]
    window.waves.canvas.set_cursor(98)                                    # reset has no path
    assert not any(x.taken for x in chart.boxes.values()) and any(x.current for x in chart.boxes.values())
    window.reload()
    assert view.kinds.checkedId() == 1 and view.chart.machine is view.machine
    view.kinds.button(0).click()
    assert view.chart.isHidden() and not view.graph.isHidden() and any(n.current for n in view.graph.nodes.values())

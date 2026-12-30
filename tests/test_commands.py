"""The commands of commands.py, as text, as typed calls, and from the terminal without a window."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import cli
import command_text
import commands
import model
import queries
import waves
from commands import CommandError

ROOT = Path(__file__).parent.parent
DATA = ROOT / "tests" / "data"
PIPE = ["tests/data/pipe.sv", "--waves", "tests/data/pipe.vcd"]


@pytest.fixture(scope="module")
def pipe():
    return queries.Context(model.load([DATA / "pipe.sv"]), waves.load(DATA / "pipe.vcd"), base=ROOT)


@pytest.fixture(scope="module")
def soc():
    return queries.Context(model.load([ROOT / "examples" / "soc"]), base=ROOT)


def ask(context, line):
    """The result of a line of text. Every result must do as JSON and as text."""
    name, params = commands.parse(line)
    result = commands.run(context, name, params)
    assert json.loads(json.dumps(result)) == result and command_text.show(name, result)
    return result


def refused(context, line):
    with pytest.raises(CommandError) as e:
        ask(context, line)
    return e.value.code


def small(folder, rtl, vcd=None, **more):
    """A Context for a few lines of source, and the inside of a VCD file in ns."""
    (folder / "t.sv").write_text(rtl)
    dump = None
    if vcd is not None:
        variables, changes = vcd
        lines = [f"$var {'real 64' if w == 'real' else f'wire {w}'} {c} {n} $end" for c, w, n in variables]
        (folder / "t.vcd").write_text("$timescale 1ns $end\n$scope module t $end\n" + "\n".join(lines)
                                      + "\n$upscope $end\n$enddefinitions $end\n" + changes)
        dump = waves.load(folder / "t.vcd")
    return queries.Context(model.load([folder / "t.sv"]), dump, base=folder, **more)


# ------------------------------------------------------------------ a line of text

def test_a_line_becomes_a_typed_call():
    assert commands.parse("value pipe.q --at 60ns") == ("wave.value", {"signal": "pipe.q", "at": "60ns"})
    assert commands.parse('value --before --at="60 ns" "g_sync[3].u_ff.q"') == (
        "wave.value", {"signal": "g_sync[3].u_ff.q", "at": "60 ns", "before": True})
    assert commands.parse("trace temporal q --at 1us --max-steps 5")[1]["max_steps"] == 5
    assert commands.parse("help trace drivers") == ("command.list", {"topic": "trace drivers"})
    assert commands.split(r"find \a $(x) `y` #z") == ["find", r"\a", "$(x)", "`y`", "#z"]        # nothing is run


@pytest.mark.parametrize("line, code, says", [
    ("", "UNKNOWN_COMMAND", "no command"), ("trace", "UNKNOWN_COMMAND", "trace drivers"),
    ("quit now", "UNKNOWN_COMMAND", "help"), ("value 'pipe.q", "INVALID_ARGUMENT", "quote"),
    ("value q --at", "INVALID_ARGUMENT", "needs a value"), ("value q --at --before", "INVALID_ARGUMENT", "needs"),
    ("value q --when 1ns", "INVALID_ARGUMENT", "--when"), ("value q --at 60 ns", "INVALID_ARGUMENT", "60ns"),
    ("value q --at 1ns --at 2ns", "INVALID_ARGUMENT", "twice"), ("value q --before=1", "INVALID_ARGUMENT", "no value"),
    ("find a --limit -1", "INVALID_ARGUMENT", "whole number"), ("find a b", "INVALID_ARGUMENT", "too much")])
def test_lines_that_are_wrong(line, code, says):
    with pytest.raises(CommandError) as e:
        commands.parse(line)
    assert e.value.code == code and says in e.value.message and e.value.exit == 2


def test_typed_calls_are_checked(pipe):
    for name, params, code in [
            ("wave.value", {"signal": "pipe.q"}, "INVALID_ARGUMENT"),
            ("wave.value", {"signal": "pipe.q", "at": 60}, "INVALID_ARGUMENT"),
            ("wave.value", {"signal": "pipe.q", "at": "60ns", "before": 1}, "INVALID_ARGUMENT"),
            ("wave.value", {"signal": "pipe.q", "at": "60ns", "file": "x"}, "INVALID_ARGUMENT"),
            ("wave.value", {"signal": " ", "at": "60ns"}, "INVALID_ARGUMENT"),
            ("design.find", {"pattern": "q", "limit": 0}, "INVALID_ARGUMENT"),
            ("design.find", {"pattern": "q", "limit": True}, "INVALID_ARGUMENT"),
            ("value", {"signal": "pipe.q", "at": "60ns"}, "UNKNOWN_COMMAND")]:
        with pytest.raises(CommandError) as e:
            commands.run(pipe, name, params)
        assert e.value.code == code


def test_help(pipe):
    names = [c["name"] for c in ask(pipe, "help")["commands"]]
    assert "trace.x" in names and not any(n.startswith("ui.") for n in names)       # there is no window
    one = ask(pipe, "help trace drivers")["commands"]
    assert len(one) == 1 and one[0]["example"] and one[0]["parameters"][0]["required"]
    assert refused(pipe, "help nothing") == "UNKNOWN_COMMAND"
    for line in ("show pipe.u_alu", "cursor 60ns", "waves add pipe.q"):
        assert refused(pipe, line) == "GUI_REQUIRED"


def test_examples_of_the_help_work(pipe, soc):
    for c in commands.COMMANDS.values():
        if commands.WINDOW not in c.needs:
            ask(soc if "uart" in c.example else pipe, c.example)


# ------------------------------------------------------------------ values and times

def test_a_value(pipe):
    assert ask(pipe, "value pipe.q --at 60ns") == {
        "schema": "bajic.v1", "revision": pipe.revision, "signal": "pipe.q", "range": "[3:0]", "width": 4,
        "bits": "0111", "at": "60ns", "sample": "at", "last_change": "45ns", "warnings": []}
    assert command_text.show("wave.value", ask(pipe, "value q --at 0.06us")) == \
        "pipe.q[3:0] = 4'b0111 at 60 ns (last change 45 ns)"


def test_right_before_and_at_a_change(pipe):
    before, at = ask(pipe, "value pipe.q --at 45ns --before"), ask(pipe, "value pipe.q --at 45ns")
    assert (before["bits"], before["sample"], before["last_change"]) == ("0000", "before", "15ns")
    assert (at["bits"], at["sample"], at["last_change"]) == ("0111", "at", "45ns")
    assert ask(pipe, "value pipe.rst_n --at 1ns")["last_change"] is None
    assert refused(pipe, "value pipe.q --at 0s --before") == "NO_SAMPLE"


@pytest.mark.parametrize("time, code", [
    ("60", "INVALID_TIME"), ("ns", "INVALID_TIME"), ("-1ns", "INVALID_TIME"), ("1e3ns", "INVALID_TIME"),
    ("60.5ns", "INVALID_TIME"), ("1fs", "INVALID_TIME"), ("161ns", "TIME_OUT_OF_RANGE"),
    ("1s", "TIME_OUT_OF_RANGE")])
def test_times_that_cannot_be_used(pipe, time, code):
    assert refused(pipe, f"value pipe.q --at {time}") == code


def test_times_are_exact(tmp_path):
    c = small(tmp_path, "module t(input a); endmodule", ([("a", 1, "a")], "#0\n0a\n#9007199254740993\n1a\n"))
    found = ask(c, "value a --at 9007199254740993ns")        # more than a float can hold
    assert (found["bits"], found["last_change"]) == ("1", "9007199.254740993s")
    assert ask(c, "value a --at 9007199.254740992s")["bits"] == "0"


def test_kinds_of_values(tmp_path):
    c = small(tmp_path, """module t(input logic [0:3] up, input logic [7:0] data, output real r);
        typedef enum logic [1:0] {IDLE, BUSY} state_t; state_t state; logic [3:0] mem [2];
        struct packed {logic [1:0] hi; logic [2:0] lo;} s; logic gone; logic [5:0] other; endmodule""",
              ([("u", 4, "up"), ("d", 8, "data"), ("r", "real", "r"), ("s", 2, "state"), ("m", 4, "mem[0]"),
                ("n", 4, "mem[1]"), ("p", 5, "s"), ("o", 4, "other")],
               "#0\nb1 u\nbx d\nr1.5 r\nb1 s\nb11 m\nb10z1 n\nb10110 p\nb1 o\n#5\nb1000x d\n#9\nb10001 d\n"))
    assert ask(c, "value up --at 1ns")["bits"] == "0001"
    assert ask(c, "value up[3] --at 1ns")["bits"] == "1"
    assert ask(c, "value data --at 1ns")["bits"] == "xxxxxxxx"
    part = ask(c, "value t.data[4:3] --at 9ns")
    assert (part["signal"], part["range"], part["bits"], part["last_change"]) == ("t.data", "[4:3]", "10", "5ns")
    assert ask(c, "value state --at 1ns")["label"] == "BUSY"
    assert (one := ask(c, "value mem[1] --at 1ns"))["signal"] == "t.mem[1]" and one["bits"] == "10z1"
    assert ask(c, "value mem[1][1:0] --at 1ns")["bits"] == "z1"
    assert ask(c, "value s.hi --at 1ns")["bits"] == "10"
    assert ask(c, "value s.lo[0] --at 1ns")["bits"] == "0"
    assert "4 bits" in ask(c, "value other --at 1ns")["warnings"][0]
    assert refused(c, "value other[1] --at 1ns") == "UNSUPPORTED_VALUE"
    assert refused(c, "value r --at 1ns") == refused(c, "value mem --at 1ns") == "UNSUPPORTED_VALUE"
    assert refused(c, "trace temporal mem[0] --at 1ns") == "UNSUPPORTED_VALUE"
    assert refused(c, "value gone --at 1ns") == "NOT_RECORDED"
    for wrong in ("data[8]", "data[3:4]", "up[3:0]", "s.no", "gone[0]", "mem[2]"):
        assert refused(c, f"value {wrong} --at 1ns") == "INVALID_ARGUMENT", wrong


def test_what_is_not_open(pipe):
    assert refused(queries.Context(), "design info") == "NO_DESIGN"
    assert refused(queries.Context(pipe.design), "value pipe.q --at 60ns") == "NO_RECORDING"
    assert ask(queries.Context(), "help")["commands"]


def test_a_recording_that_cannot_be_read_on(tmp_path):
    data = bytearray((DATA / "mix_zlib.fst").read_bytes())
    (tmp_path / "mix.fst").write_bytes(data)
    c = queries.Context(model.load([DATA / "mix.sv"]), waves.load(tmp_path / "mix.fst"))
    (tmp_path / "mix.fst").write_bytes(b"")
    paths = [x["path"] for x in ask(c, "find * --limit 1000")["items"] if x["kind"] == "signal"]
    codes = {refused(c, f"value {p} --at {c._when(c.dump.end)}") for p in paths[:3]}
    assert codes == {"READ_FAILED"}


# ------------------------------------------------------------------ names

def test_names(soc):
    full = ask(soc, "signal info soc_top.u_cpu.u_fetch.irq")
    assert (full["direction"], full["width"], full["recorded"]) == ("input", 1, None)
    assert full["location"] == {"file": "examples/soc/cpu.sv", "line": 19}
    assert ask(soc, "signal info u_fetch.irq") == full
    with pytest.raises(CommandError) as e:
        ask(soc, "signal info irq")
    assert e.value.code == "AMBIGUOUS_SIGNAL"
    assert {"soc_top.irq", "soc_top.u_uart.irq"} <= set(e.value.as_dict()["error"]["candidates"])
    assert refused(soc, "signal info soc_top.nothing") == refused(soc, "signal info soc_top.ir*") == "UNKNOWN_SIGNAL"
    with pytest.raises(CommandError, match="an instance, not a signal"):
        ask(soc, "trace drivers soc_top.u_cpu")


def test_generated_names(tmp_path):
    c = small(tmp_path, """module ff(input d, output logic q); assign q = d; endmodule
        module t(input [3:0] d); for (genvar i = 0; i < 4; i++) begin : g_sync wire w; ff u_ff(.d(d[i]), .q(w));
        end endmodule""")
    found = ask(c, 'trace drivers "g_sync[3].u_ff.q"')
    assert found["signal"] == "t.g_sync[3].u_ff.q" and found["hits"][0]["instance"] == "t.g_sync[3].u_ff"
    assert ask(c, "trace drivers t.g_sync[2].w")["hits"][0]["signal"] == "t.g_sync[2].u_ff.q"
    assert refused(c, "trace drivers u_ff.q") == "AMBIGUOUS_SIGNAL"
    assert refused(c, "trace drivers t.g_sync[4].w") == "UNKNOWN_SIGNAL"


def test_find_in_pages(soc):
    everything = ask(soc, "find irq")
    assert everything["total"] == len(everything["items"]) and everything["next_offset"] is None
    pages, at = [], 0
    while at is not None:
        page = ask(soc, f"find irq --limit 2 --offset {at}")
        pages, at = pages + page["items"], page["next_offset"]
    assert pages == everything["items"]
    assert {"path": "soc_top.u_uart.irq", "kind": "signal", "module": "uart"} in pages
    assert ask(soc, "find uart")["items"][0] == {"path": "uart", "kind": "module", "instances": 1}
    assert ask(soc, "find nothing_like_it")["total"] == 0


def test_design_info(pipe, soc):
    info = ask(pipe, "design info")
    assert info["tops"] == [{"path": "pipe", "module": "pipe", "recorded_as": "tb.dut"}]
    assert info["recording"] == {"file": "tests/data/pipe.vcd", "step": "1ns", "start": "0s", "end": "160ns"}
    assert ask(soc, "design info")["recording"] is None


def test_revision(tmp_path, pipe):
    rtl = "module t(input a); endmodule"
    first = small(tmp_path, rtl).revision
    assert small(tmp_path, rtl).revision == first and first != pipe.revision
    assert small(tmp_path, rtl + "\n").revision != first
    with_waves = small(tmp_path, rtl, ([("a", 1, "a")], "#0\n0a\n#5\n1a\n"))
    assert with_waves.revision != first
    unmapped = queries.Context(with_waves.design, waves.load(tmp_path / "t.vcd"))
    unmapped.link.scopes["t"] = None
    assert unmapped._revision() != with_waves.revision


def test_errors_in_the_source_are_not_hidden(tmp_path):
    c = small(tmp_path, "module t(input a, output b); assign b = a & missing; endmodule")
    assert "1 error" in ask(c, "trace loads a")["warnings"][0] and ask(c, "design info")["errors"] == 1


# ------------------------------------------------------------------ traces

def test_drivers_and_loads(soc, pipe):
    hits = ask(soc, "trace drivers soc_top.u_cpu.u_fetch.irq")["hits"]
    assert hits == [{"instance": "soc_top.u_uart", "signal": "soc_top.u_uart.irq", "range": None, "kind": "assign",
                     "location": {"file": "examples/soc/uart.sv", "line": 18}}]
    assert {(h["range"], h["location"]["line"]) for h in ask(pipe, "trace loads pipe.ticks")["hits"]} >= {
        ("[3]", 43), ("[3:0]", 46)}
    assert [h["location"]["line"] for h in ask(pipe, "trace loads pipe.ticks[2]")["hits"]] == [46, 49]


def test_nothing_drives_it(tmp_path):
    found = ask(small(tmp_path, "module t(output b); wire a; assign b = a; endmodule"), "trace drivers a")
    assert found["hits"] == [] and not found["truncated"]


def test_a_long_list_says_so(soc, monkeypatch):
    import tracing
    monkeypatch.setattr(tracing, "LIMIT", 2)
    assert ask(soc, "trace loads soc_top.clk")["truncated"]


def test_active(pipe):
    found = ask(pipe, "trace active pipe.q --at 60ns")
    assert (found["requested_at"], found["evaluated_at"], found["certainty"]) == ("60ns", "45ns", "confirmed")
    assert [h["location"]["line"] for h in found["hits"]] == [43] and found["missing"] == []
    assert found["inputs"][0] == {"signal": "pipe.y", "range": "[2:0]", "bits": "111", "at": "45ns",
                                  "sample": "before", "role": "data", "step": None}


def test_temporal(pipe):
    found = ask(pipe, "trace temporal pipe.q --at 60ns")
    steps = {s["signal"]: s for s in found["steps"]}
    assert (found["requested_at"], found["evaluated_at"], found["truncated"]) == ("60ns", "45ns", False)
    assert steps["pipe.y"]["evaluated_at"] == "35ns" and steps["pipe.a"]["stop"] == "comes from outside the design"
    assert (steps["pipe.u_alu.next"]["old"], steps["pipe.u_alu.next"]["new"]) == ("000", "111")
    assert command_text.show("trace.temporal", found).startswith(
        "pipe.q at 45 ns <- pipe.y at 35 ns <- pipe.u_alu.next at 25 ns")
    ids = {s["id"] for s in found["steps"]}
    ends = ids - {e["to"] for e in found["edges"]}
    assert all(e["from"] in ids and e["to"] in ids for e in found["edges"])
    assert all((s["stop"] is not None) == (s["id"] in ends) for s in found["steps"])


def test_temporal_with_a_limit(pipe):
    whole = ask(pipe, "trace temporal pipe.q --at 60ns")
    for most in (1, 2, 3, 6):
        part = ask(pipe, f"trace temporal pipe.q --at 60ns --max-steps {most}")
        assert len(part["steps"]) == most and part["truncated"]
        assert [s["signal"] for s in part["steps"]] == [s["signal"] for s in whole["steps"]][:most]
    assert any(s["stop"] == "not followed any further" for s in part["steps"])
    assert len(ask(pipe, "trace temporal pipe.done --at 120ns")["steps"]) <= 30


def test_an_index_is_not_a_condition(tmp_path):
    c = small(tmp_path, """module t(input [1:0] i, input [3:0] d, input en, output logic y);
        always_comb begin y = 0; if (en) y = d[i]; end endmodule""",
              ([("i", 2, "i"), ("d", 4, "d"), ("e", 1, "en"), ("y", 1, "y")],
               "#0\nb10 i\nb0 d\n1e\n0y\n#5\nb100 d\n1y\n#9\n"))
    found = ask(c, "trace active y --at 6ns")
    assert {x["signal"]: x["role"] for x in found["inputs"]} == {"t.d": "data", "t.i": "index", "t.en": "control"}


def test_without_a_sample_nothing_is_confirmed(tmp_path):
    rtl = """module t(input clk, sel, a, output logic q, r);
        always_ff @(posedge clk) if (sel) q <= a;
            else q <= ~a;
        always_ff @(posedge clk) r <= a; endmodule"""
    changes = "#0\n0c\n0a\n0q\n0r\n#4\n1a\n#5\n1c\n1q\n1r\n#9\n"
    signals = [("c", 1, "clk"), ("a", 1, "a"), ("q", 1, "q"), ("r", 1, "r")]
    c = small(tmp_path, rtl, (signals, changes))             # sel is not recorded
    found = ask(c, "trace active q --at 6ns")
    assert found["certainty"] == "possible" and len(found["hits"]) == 2
    assert found["missing"] == ["t.sel is not recorded"]
    assert ask(c, "trace active r --at 6ns")["certainty"] == "confirmed"
    c = small(tmp_path, rtl, (signals[1:], changes.replace("0c\n", "").replace("1c\n", "")))
    found = ask(c, "trace active r --at 6ns")                # nor the clock; only one place can write r
    assert found["certainty"] == "possible" and "t.clk is not recorded" in found["missing"]


def test_x(pipe):
    for signal, origin, reason in [("fight", "pipe.both", "drivers give different values"),
                                   ("float_x", "pipe.bus", "no driver is on, so it floats")]:
        found = ask(pipe, f"trace x pipe.{signal} --at 120ns")
        assert [(o["signal"], o["reason"]) for o in found["origins"]] == [(origin, reason)]
        assert found["sampled_at"] == found["requested_at"] == "120ns"


def test_x_keeps_to_the_time(pipe):
    known = ask(pipe, "trace x pipe.bad --at 120ns")         # it is 0 then
    assert (known["bits"], known["origins"], known["steps"], known["sampled_at"]) == ("0", [], [], "120ns")
    near = ask(pipe, "trace x pipe.bad --at 120ns --nearest")
    assert [o["signal"] for o in near["origins"]] == ["pipe.tag"] and near["bits"] == "x"
    assert near["requested_at"] == "120ns" and near["sampled_at"] != "120ns" and near["warnings"]
    assert "all the time" in ask(pipe, "trace x pipe.clk --at 50ns --nearest")["warnings"][0]


def test_x_that_cannot_matter_is_not_blamed(tmp_path):
    c = small(tmp_path, """module t(input a, b, c, output y, z); assign y = a & b; assign z = y | c;
        endmodule""", ([(n, 1, n) for n in "abcyz"], "#0\nxa\n0b\nxc\n0y\nxz\n#9\n"))
    assert ask(c, "trace x y --at 5ns")["origins"] == []
    assert [o["signal"] for o in ask(c, "trace x z --at 5ns")["origins"]] == ["t.c"]


def test_x_of_some_bits(tmp_path):
    c = small(tmp_path, "module t(input a, b, output [1:0] y); assign y = {a, b}; endmodule",
              ([("a", 1, "a"), ("b", 1, "b"), ("y", 2, "y")], "#0\nxa\nxb\nbxx y\n#4\n0b\nbx0 y\n#9\n"))
    assert [o["signal"] for o in ask(c, "trace x y --at 5ns")["origins"]] == ["t.a"]
    assert ask(c, "trace x y[0] --at 5ns")["origins"] == []
    near = ask(c, "trace x y[0] --at 5ns --nearest")
    assert near["sampled_at"] == "3ns" and [o["signal"] for o in near["origins"]] == ["t.b"]


# ------------------------------------------------------------------ the terminal

def bajic(*args, folder=ROOT, **env):
    """Run it as a user does, where PySide6 cannot be used and there is no display."""
    return subprocess.run([sys.executable, str(ROOT / "bajic.py"), *map(str, args)], cwd=folder, text=True,
                          capture_output=True, timeout=60, env={
                              **{k: v for k, v in os.environ.items() if k not in ("DISPLAY", "QT_QPA_PLATFORM")},
                              "PYTHONDONTWRITEBYTECODE": "1", **env})


@pytest.fixture
def no_qt(tmp_path):
    (tmp_path / "none").mkdir()
    (tmp_path / "none" / "PySide6.py").write_text("raise ImportError('Qt was needed')")
    return {"PYTHONPATH": str(tmp_path / "none")}


def test_terminal(pipe, no_qt):
    done = bajic(*PIPE, "--command", "value pipe.q --at 60ns", "--format", "json", **no_qt)
    assert done.returncode == 0 and done.stderr == "" and done.stdout.count("\n") == 1
    assert json.loads(done.stdout) == ask(pipe, "value pipe.q --at 60ns")
    done = bajic(*PIPE, "--command", "value pipe.q --at 60ns", **no_qt)
    assert done.stdout == "pipe.q[3:0] = 4'b0111 at 60 ns (last change 45 ns)\n"


def test_it_stops_at_the_first_failure():
    done = bajic(*PIPE, "--command", "value pipe.q --at 60ns", "--command", "value pipe.no --at 60ns",
                 "--command", "design info", "--format", "json")
    lines = [json.loads(x) for x in done.stdout.splitlines()]
    assert done.returncode == 3 and len(lines) == 2
    assert lines[0]["bits"] == "0111" and lines[1]["error"]["code"] == "UNKNOWN_SIGNAL"


def test_exit_codes(tmp_path):
    (tmp_path / "bad.vcd").write_text("nothing")
    for args, code in [
            ([*PIPE, "--command", "value"], 2), ([*PIPE, "--command", "no"], 2),
            (["tests/data/pipe.sv", "--command", "value pipe.q --at 60ns"], 3),
            (["--command", "design info"], 3), (["--command", "help"], 0),
            (["nothing.sv", "--command", "help"], 4),
            (["tests/data/pipe.sv", "--waves", tmp_path / "bad.vcd", "--command", "design info"], 4),
            (["tests/data/pipe.sv", "--format", "json"], 2)]:
        done = bajic(*args)
        assert done.returncode == code and (done.stderr or not code) and "Traceback" not in done.stderr, args


def test_a_saved_session(tmp_path):
    import session
    contents = session._usual(session._SHAPE)
    contents["design"]["paths"] = [str(DATA / "pipe.sv")]
    contents["recording"] = {"file": str(DATA / "pipe.vcd"), "size": 0, "modified": 0, "scopes": {"pipe": "tb.dut"}}
    contents["log"] = [{"time": "", "text": "value pipe.b --at 60ns", "details": [], "error": False}]
    session.write(tmp_path / "s.bajic", contents)
    done = bajic(tmp_path / "s.bajic", "--command", "value pipe.q --at 60ns")
    assert done.stdout.count("\n") == 1 and "4'b0111" in done.stdout         # and nothing from the log


def test_arguments_for_the_window(capsys):
    args = cli.arguments(["rtl", "a.f", "-D", "X=1", "-I", "inc", "--waves", "s.fst"])
    assert (args.paths, args.defines, args.incdirs, args.waves, args.commands, args.saved) == (
        ["rtl", "a.f"], ["X=1"], ["inc"], "s.fst", [], False)
    assert cli.arguments(["s.bajic"]).saved and cli.run_commands(["rtl"]) is None
    with pytest.raises(SystemExit):
        cli.arguments(["s.bajic", "-D", "X"])


# ------------------------------------------------------------------ completing a line

class Window:
    """Stands in for the window of Bajic."""


def offered(context, text):
    start, words = commands.complete(context, text)
    return [text[:start] + w for w in words]


def test_completing_commands(pipe):
    assert offered(pipe, "tr") == ["trace "]
    assert offered(pipe, "trace a") == ["trace active "]
    assert offered(pipe, "trace ") == [f"trace {w} " for w in ("active", "drivers", "loads", "temporal", "x")]
    assert offered(pipe, "sh") == [] and offered(pipe, "nothing ") == []             # show needs a window
    assert offered(queries.Context(window=Window()), "sh") == ["show "]
    assert offered(pipe, "help trace d") == ["help trace drivers "]
    assert offered(pipe, "value pipe.q --") == ["value pipe.q --at ", "value pipe.q --before "]
    assert offered(pipe, "value pipe.q --at 60ns ") == ["value pipe.q --at 60ns --before "]
    assert offered(pipe, "value pipe.q --at ") == [] and offered(queries.Context(), "value a") == []


def test_completing_names(pipe, soc):
    assert offered(pipe, "value pi") == ["value pipe."]
    assert offered(pipe, "value pipe.cl") == ["value pipe.clk"]
    assert "value --before pipe.u_alu." in offered(pipe, "value --before pipe.")
    assert offered(pipe, "value fig") == ["value pipe.fight"]                        # the end of a path
    assert offered(pipe, 'value "pipe.cl') == ['value "pipe.clk']
    assert offered(soc, "trace loads soc_top.u_cpu.u_f") == ["trace loads soc_top.u_cpu.u_fetch."]
    everything = offered(soc, "trace loads soc_top.")
    assert "trace loads soc_top.u_cpu." in everything and len(everything) == len(set(everything))
    c = queries.Context(soc.design, window=Window())
    assert {"show soc_top.u_uart", "show soc_top.u_uart."} <= set(offered(c, "show soc_top.u_u"))


def test_a_call_as_text_and_back():
    for call in [("wave.value", {"signal": "pipe.q", "at": "60ns", "before": True}),
                 ("trace.x", {"signal": "g[3].q", "at": "1us", "max_steps": 7}),
                 ("design.find", {"pattern": "a b"}), ("design.find", {"pattern": 'say "x"'}),
                 ("command.list", {"topic": "trace x"})]:
        assert commands.parse(commands.write(*call)) == call

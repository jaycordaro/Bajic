"""Writes the results of commands.py for people. No Qt in here.

    show("wave.value", result)       # "pipe.q[3:0] = 4'b0111 at 60 ns (last change 45 ns)"
"""
import re


def show(name, result):
    text = globals()["_" + name.replace(".", "_")](result)
    return "\n".join([text, *(f"note: {w}" for w in result.get("warnings", []))]).strip("\n")


def _time(text):
    return re.sub(r"(?<=\d)(?=[a-z])", " ", text) if text else "the start"


def _name(x):
    return x["signal"] + (x["range"] or "")


def _bits(bits, label=None):
    if bits is None:
        return "not recorded"
    return f"{len(bits)}'b{bits}" + (f" ({label})" if label else "")


def _table(rows):
    """Rows of texts in columns."""
    widths = [max(map(len, column)) for column in zip(*rows)]
    return "\n".join("  ".join(t.ljust(w) for t, w in zip(r, widths)).rstrip() for r in rows)


def _place(hit):
    return f"{hit['location']['file']}:{hit['location']['line']}"


def _command_list(r):
    if len(r["commands"]) > 1:
        return _table([(c["syntax"], c["help"]) for c in r["commands"]])
    c = r["commands"][0]
    lines = [c["syntax"], "", c["help"]]
    if c["parameters"]:
        rows = []
        for p in c["parameters"]:
            usual = p.get("default")
            rows.append(("  " + p["name"].replace("_", "-"), p["help"] + (
                f" (usually {usual})" if usual not in (None, False) else "")))
        lines += ["", _table(rows)]
    needs = [n for n in c["needs"] if n != "design"]
    if needs:
        lines += ["", "Needs a " + " and the ".join(needs) + "."]
    return "\n".join([*lines, "", "Example: " + c["example"]])


def _design_info(r):
    rows = [("top", f"{t['path']} ({t['module']})" * (t["path"] != t["module"]) or t["path"],
             f"recorded as {t['recorded_as']}" if t["recorded_as"] else "") for t in r["tops"]]
    rows.append(("files", str(r["files"]), f"{r['errors']} errors" if r["errors"] else ""))
    rows += [("missing", f, "") for f in r["missing_files"]]
    w = r["recording"]
    rows.append(("recording", w["file"] if w else "none", f"{_time(w['start'])} to {_time(w['end'])}, in steps of "
                 f"{_time(w['step'])}" if w else ""))
    return _table([*rows, ("revision", r["revision"], "")])


def _design_find(r):
    lines = [_table([(x["kind"], x["path"], f"{x['instances']} instance{'s' * (x['instances'] != 1)}"
                      if "instances" in x else x["module"] if x["kind"] != "signal" else "")
                     for x in r["items"]])] if r["items"] else []
    if r["next_offset"] is not None:
        lines.append(f"{r['offset'] + 1} to {r['next_offset']} of {r['total']}; --offset {r['next_offset']} goes on")
    elif not r["items"]:
        lines.append("Nothing found." if not r["total"] else f"There are only {r['total']}.")
    return "\n".join(lines)


def _signal_info(r):
    recorded = {None: "no recording is open", True: "yes", False: "no"}[r["recorded"]]
    return _table([("signal", _name(r)), ("type", r["type"]), ("kind", " ".join(filter(None, [
        r["direction"], r["kind"]]))), ("width", str(r["width"] or "not fixed")), ("declared", _place(r)),
        ("recorded", recorded)])


def _wave_value(r):
    when = "right before" if r["sample"] == "before" else "at"
    last = f"last change {_time(r['last_change'])}" if r["last_change"] else "no change before"
    return f"{_name(r)} = {_bits(r['bits'], r.get('label'))} {when} {_time(r['at'])} ({last})"


def _hits(hits):
    return _table([("  " + _place(h), h["kind"], h["signal"] + (h["range"] or ""), "in " + h["instance"])
                   for h in hits])


def _static(r, word):
    if not r["hits"]:
        return f"Nothing {word} {_name(r)}."
    more = "\n  ... and more" if r["truncated"] else ""
    return f"{len(r['hits'])} place{'s' * (len(r['hits']) != 1)} where code {word} {_name(r)}:\n" \
        f"{_hits(r['hits'])}{more}"


def _trace_drivers(r):
    return _static(r, "drives")


def _trace_loads(r):
    return _static(r, "reads")


_SURE = {"confirmed": "", "possible": "perhaps ", "unresolved": "one of these, but which is not known: "}


def _trace_active(r):
    since = f"since {_time(r['changed_at'])}" if r["changed_at"] else "since the start"
    lines = [f"{_name(r)} = {_bits(r['bits'])} at {_time(r['requested_at'])}, {since}"]
    lines.append(f"{_SURE[r['certainty']]}written at {_time(r['evaluated_at'])} by" if r["hits"] else
                 "nothing drives it")
    if r["hits"]:
        lines.append(_hits(r["hits"]))
    if r["inputs"]:
        lines += ["from", _table([(f"  {_name(x)}", _bits(x["bits"]), x["role"]) for x in r["inputs"]])]
    return "\n".join([*lines, *(f"note: {m}" for m in filter(None, [r["note"], *r["missing"]]))])


def _steps(r):
    """Every step, with where it goes on."""
    sources = {}
    for e in r["edges"]:
        sources.setdefault(e["to"], []).append(e["from"])
    rows = []
    for s in r["steps"]:
        where = _place(s["hits"][0]) if s["hits"] else ""
        change = f"{s['old']} -> {s['new']}" if s["old"] is not None else str(s["new"])
        end = "from " + ", ".join(sources[s["id"]]) if s["id"] in sources else s["stop"] or ""
        doubt = "" if s["certainty"] == "confirmed" or s["stop"] else f"{s['certainty']}; "
        rows.append(("  " + s["id"], _name(s), change, _time(s["evaluated_at"]), where, doubt + end))
    missing = dict.fromkeys(m for s in r["steps"] for m in s["missing"])
    more = ["  ... there is more; --max-steps finds it"] if r["truncated"] else []
    return "\n".join([_table(rows), *more, *(f"note: {m}" for m in missing)])


def _ui_reveal(r):
    return f"{r['kind']} {r['path']}, {_place(r)}"


def _ui_cursor(r):
    return f"The cursor is at {_time(r['at'])}"


def _ui_waves_add(r):
    if not r["changed"]:
        return f"{r['signal']} is in the waves already"
    return f"Added to the waves: {', '.join(r['added'][:4])}" + (
        f" and {len(r['added']) - 4} more" if len(r["added"]) > 4 else "")


def _ui_waves_list(r):
    cursors = ", ".join(_time(t) for t in r["cursors"])
    return "\n".join([f"{len(r['signals'])} signal{'s' * (len(r['signals']) != 1)} in the waves, "
                      f"cursor{'s' * (len(r['cursors']) != 1)} at {cursors}", *(f"  {s}" for s in r["signals"])])


def _ui_waves_remove(r):
    if not r["changed"]:
        return f"{r['signal']} is not in the waves"
    return f"Removed from the waves: {', '.join(r['removed'][:4])}" + (
        f" and {len(r['removed']) - 4} more" if len(r["removed"]) > 4 else "")


def _recording_open(r):
    d = r["recording"]
    return f"Opened {d['file']}, {_time(d['start'])} to {_time(d['end'])}"


def _session_reload(r):
    return f"Read {r['files']} file{'s' * (r['files'] != 1)} again" + (
        " and the recording, which has changed" if r["recording_changed"] else "")


def _session_save(r):
    return f"Saved {r['file']}"


def _path(r):
    """One way back from the root, along the data."""
    steps, first = {s["id"]: s for s in r["steps"]}, {}
    for e in r["edges"]:
        first.setdefault(e["to"], e["from"])
    at, seen, parts = r["root"], set(), []
    while at and at not in seen:
        seen.add(at)
        parts.append(f"{steps[at]['signal']} at {_time(steps[at]['evaluated_at'])}")
        at = first.get(at)
    return " <- ".join(parts)


def _trace_temporal(r):
    return f"{_path(r)}\n{_steps(r)}"


def _trace_x(r):
    head = f"{_name(r)} = {_bits(r['bits'])} at {_time(r['sampled_at'])}"
    if not r["steps"]:
        return head
    found = [f"  {_name(o)}: {o['reason']}" for o in r["origins"]] or ["  no origin was found"]
    return "\n".join([head, "it comes from", *found, "steps", _steps(r)])

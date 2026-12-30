"""The commands of Bajic: their names, parameters and errors, the same for every way to call them.

    result = run(context, "wave.value", {"signal": "pipe.q", "at": "60ns"})     # typed
    name, params = parse("value pipe.q --at 60ns")                              # a line of text

`context` is a queries.Context. A result is a dict that json can write. CommandError has a code for
programs and a message for people. What the commands do is in queries.py. No Qt in here.
"""
import re
import shlex
from dataclasses import dataclass, field

SCHEMA = "bajic.v1"
DESIGN, RECORDING, WINDOW = "design", "recording", "window"
_REQUIRED = object()

# Code -> how a program that ran the command ends.
BAD, ABSENT, FAILED, STOPPED = 2, 3, 4, 130
_EXITS = {
    **dict.fromkeys(["UNKNOWN_COMMAND", "INVALID_ARGUMENT", "INVALID_TIME", "TIME_OUT_OF_RANGE"], BAD),
    **dict.fromkeys(["NO_DESIGN", "NO_RECORDING", "UNKNOWN_SIGNAL", "AMBIGUOUS_SIGNAL", "NOT_RECORDED",
                     "NO_SAMPLE", "GUI_REQUIRED"], ABSENT),
    **dict.fromkeys(["LOAD_FAILED", "READ_FAILED", "SAVE_FAILED", "UNSUPPORTED_VALUE", "INTERNAL_ERROR"], FAILED),
}


class CommandError(Exception):
    def __init__(self, code, message, **more):
        super().__init__(message)
        self.code, self.message, self.more = code, message, more
        self.exit = _EXITS[code]

    def as_dict(self):
        return {"error": {"code": self.code, "message": self.message, **self.more}}


@dataclass
class Param:
    name: str
    type: str                # "signal", "text", "time", "integer" or "flag"
    help: str
    default: object = _REQUIRED
    option: bool = True      # given as --name; else by its place
    least: int = 0           # of an integer
    most: int = None

    @property
    def required(self):
        return self.default is _REQUIRED

    @property
    def flag(self):
        return "--" + self.name.replace("_", "-")

    def check(self, value):
        """The value, if it has the right type."""
        right = {"integer": int, "flag": bool}.get(self.type, str)
        if type(value) is not right:
            raise CommandError("INVALID_ARGUMENT", f"{self.name} must be "
                               + {int: "a whole number", bool: "true or false", str: "a text"}[right] + ".")
        if right is str and not value.strip():
            raise CommandError("INVALID_ARGUMENT", f"{self.name} is empty.")
        if right is int and (value < self.least or self.most is not None and value > self.most):
            raise CommandError("INVALID_ARGUMENT", f"{self.name} must be {self.least} "
                               + (f"to {self.most}." if self.most is not None else "or more."))
        return value


@dataclass
class Command:
    name: str                # "wave.value"
    words: str               # as typed: "value"
    help: str
    params: list = field(default_factory=list)
    needs: tuple = ()        # DESIGN, RECORDING, WINDOW
    example: str = ""
    effect: str = "none"     # "view": it changes what the window shows; "edit": the session

    @property
    def syntax(self):
        parts = [self.words]
        for p in self.params:
            if not p.option:
                parts.append(f"<{p.name}>" if p.required else f"[{p.name}]")
            else:
                text = p.flag if p.type == "flag" else f"{p.flag} <{p.name}>"
                parts.append(text if p.required else f"[{text}]")
        return " ".join(parts)

    def as_dict(self):
        return {"name": self.name, "syntax": self.syntax, "help": self.help, "example": self.example,
                "needs": list(self.needs), "effect": self.effect,
                "parameters": [{"name": p.name, "type": p.type, "required": p.required, "help": p.help,
                                **({} if p.required else {"default": p.default}),
                                **({"minimum": p.least} if p.type == "integer" else {}),
                                **({"maximum": p.most} if p.most is not None else {})}
                               for p in self.params]}


def _signal(what="the signal: its full path, or the end of it if that is unique; [3] or [7:4] for some bits"):
    return Param("signal", "signal", what, option=False)


def _steps(default):
    return Param("max_steps", "integer", "how many steps to find at most", default, least=1, most=10_000)


_AT = Param("at", "time", "a time with its unit, such as 60ns or 1.25us; the console takes the cursor if it is left out")
COMMANDS = {c.name: c for c in [
    Command("command.list", "help", "List the commands, or explain one.",
            [Param("topic", "text", "the command", None, option=False)], example="help trace drivers"),
    Command("design.info", "design info", "Show the top modules, and what was recorded.", [], (DESIGN,),
            "design info"),
    Command("design.find", "find", "Find modules, instances and signals by name.",
            [Param("pattern", "text", "a part of the name; * and ? are wildcards", option=False),
             Param("limit", "integer", "how many to list", 25, least=1, most=1000),
             Param("offset", "integer", "how many to leave out first", 0)], (DESIGN,), "find u_uart.*irq"),
    Command("signal.info", "signal info", "Show the type and declaration of a signal.", [_signal()],
            (DESIGN,), "signal info pipe.q"),
    Command("wave.value", "value", "Read the value of a signal at a time.",
            [_signal(), _AT, Param("before", "flag", "read it right before that time", False)],
            (DESIGN, RECORDING), "value pipe.q --at 60ns"),
    Command("trace.drivers", "trace drivers", "Find the code that writes a signal.", [_signal()],
            (DESIGN,), "trace drivers pipe.q"),
    Command("trace.loads", "trace loads", "Find the code that reads a signal.", [_signal()], (DESIGN,),
            "trace loads pipe.q"),
    Command("trace.active", "trace active", "Find the code that gave a signal its value at a time.",
            [_signal(), _AT], (DESIGN, RECORDING), "trace active pipe.q --at 60ns"),
    Command("trace.temporal", "trace temporal", "Follow a value back through registers and logic.",
            [_signal(), _AT, _steps(30)], (DESIGN, RECORDING), "trace temporal pipe.q --at 60ns"),
    Command("trace.x", "trace x", "Find where the X or Z in a signal comes from.",
            [_signal(), _AT, Param("nearest", "flag", "if it is known then, use the nearest time when it is not",
                                   False), _steps(400)],
            (DESIGN, RECORDING), "trace x pipe.fight --at 120ns"),
    Command("ui.reveal", "show", "Show an instance or a signal in the window.",
            [Param("path", "text", "its full path, or the end of it if that is unique", option=False)],
            (DESIGN, WINDOW), "show pipe.u_alu", "view"),
    Command("ui.cursor", "cursor", "Move the active cursor in the waves.",
            [Param("at", "time", "a time with its unit, such as 60ns or 1.25us", option=False)],
            (DESIGN, RECORDING, WINDOW), "cursor 60ns", "view"),
    Command("ui.waves.add", "waves add", "Add a recorded signal to the waves.", [_signal()],
            (DESIGN, RECORDING, WINDOW), "waves add pipe.q", "view"),
    Command("ui.waves.list", "waves list", "List the signals in the waves, and the cursors.", [],
            (RECORDING, WINDOW), "waves list"),
    Command("ui.waves.remove", "waves remove", "Remove a signal from the waves.", [_signal()],
            (DESIGN, RECORDING, WINDOW), "waves remove pipe.q", "edit"),
    Command("recording.open", "waves open", "Open another recording, a VCD or FST file.",
            [Param("file", "text", "the file", option=False)], (WINDOW,), "waves open sim.fst", "edit"),
    Command("session.reload", "reload", "Read the source again, and the recording if it has changed.", [],
            (DESIGN, WINDOW), "reload", "edit"),
    Command("session.save", "save", "Save the session.",
            [Param("file", "text", "a new .bajic file; without one, the file the session has", None, option=False)],
            (DESIGN, WINDOW), "save debug.bajic", "edit"),
]}
_BY_WORDS = {tuple(c.words.split()): c for c in COMMANDS.values()}


def find(text):
    """The Command with some words, or with its name; None if there is none."""
    return _BY_WORDS.get(tuple(text.split())) or COMMANDS.get(text.strip())


def split(line):
    """The words of a line. Quotes keep spaces; nothing else is special, not even a backslash."""
    lex = shlex.shlex(line, posix=True)
    lex.whitespace_split, lex.commenters, lex.escape = True, "", ""
    try:
        return list(lex)
    except ValueError:
        raise CommandError("INVALID_ARGUMENT", "A quote is not closed.") from None


def parse(line):
    """(name, parameters) of a line of text."""
    words = split(line)
    command = next((c for n in (2, 1) if (c := _BY_WORDS.get(tuple(words[:n])))), None)
    if command is None:
        first = [" ".join(w) for w in _BY_WORDS if words and w[0] == words[0]]
        raise CommandError("UNKNOWN_COMMAND", ("There is no command." if not words else
                           f"There is no command “{' '.join(words[:2])}”.") + (
                           f" Did you mean {' or '.join(first)}?" if first else " “help” lists them."))
    words = words[len(command.words.split()):]
    if command.name == "command.list" and words:         # its topic can have two words
        words = [" ".join(words)]
    options, places = {p.flag: p for p in command.params if p.option}, [p for p in command.params if not p.option]
    params = {}

    def wrong(text):
        return CommandError("INVALID_ARGUMENT", f"{text} Usage: {command.syntax}")
    while words:
        word = words.pop(0)
        if word.startswith("--"):
            flag, has, value = word.partition("=")
            p = options.get(flag)
            if p is None:
                raise wrong(f"There is no option {flag}.")
            if p.type == "flag":
                if has:
                    raise wrong(f"{flag} takes no value.")
                value = True
            elif not has:
                if not words or words[0].startswith("--"):
                    raise wrong(f"{flag} needs a value.")
                value = words.pop(0)
        elif not places:
            hint = " Write a time without a space, such as 60ns." if word in ("s", "ms", "us", "ns", "ps", "fs") else ""
            raise wrong(f"“{word}” is too much.{hint}")
        else:
            p, value = places.pop(0), word
        if p.name in params:
            raise wrong(f"{p.flag} is given twice.")
        if p.type == "integer":
            if not value.isascii() or not value.isdigit():
                raise wrong(f"{p.flag} must be a whole number.")
            value = int(value[:20])
        params[p.name] = value
    return command.name, params


def write(name, params):
    """The line of text that means a typed call; parse() reads it back."""
    command, words = COMMANDS[name], []
    for p in command.params:
        value = params.get(p.name)
        if value is None or value is False:
            continue
        text = str(value)
        if not text or re.search(r"[\s'\"]", text) or not p.option and text.startswith("--"):
            text = f"'{text}'" if '"' in text else f'"{text}"'
        words += [text] if not p.option else [p.flag] if p.type == "flag" else [p.flag, text]
    return " ".join([command.words, *words])


def complete(context, text):
    """(where the last word starts, what could stand there) for a line up to where one types.

    A name is completed one step of its path at a time."""
    start = max(text.rfind(" "), text.rfind("\t")) + 1
    word, start = (text[start + 1:], start + 1) if text[start:start + 1] in ("'", '"') else (text[start:], start)
    before = text[:start].replace("'", " ").replace('"', " ").split()
    starts = [w for w in _BY_WORDS if len(w) > len(before) and list(w[:len(before)]) == before
              and (context.window or WINDOW not in _BY_WORDS[w].needs)]
    if starts:
        return start, sorted({w[len(before)] + " " for w in starts if w[len(before)].startswith(word)})
    command = next((c for n in (2, 1) if (c := _BY_WORDS.get(tuple(before[:n])))), None)
    if command is None:
        return start, []
    if command.name == "command.list":
        topic = before[1:]
        return start, sorted({w[len(topic)] + " " for w in _BY_WORDS if len(w) > len(topic)
                              and list(w[:len(topic)]) == topic and w[len(topic)].startswith(word)})
    given = before[len(command.words.split()):]
    options = {p.flag: p for p in command.params if p.option}
    if given and given[-1] in options and options[given[-1]].type != "flag":
        return start, []                         # a time or a number
    places, skip = 0, False
    for w in given:
        if skip:
            skip = False
        elif w.startswith("--"):
            p = options.get(w.partition("=")[0])
            skip = p is not None and p.type != "flag" and "=" not in w
        else:
            places += 1
    left = [p for p in command.params if not p.option][places:]
    if left and not word.startswith("-"):
        if left[0].type == "signal" or command.name == "ui.reveal":
            return start, context.names(word, instances=command.name == "ui.reveal")
        return start, []
    return start, [f + " " for f in options if f.startswith(word) and f not in given]


def run(context, name, params):
    """The result of a command, or CommandError."""
    command = COMMANDS.get(name)
    if command is None:
        raise CommandError("UNKNOWN_COMMAND", f"There is no command “{name}”.")
    if WINDOW in command.needs and not context.window:
        raise CommandError("GUI_REQUIRED", f"“{command.words}” needs the window of Bajic.")
    if DESIGN in command.needs and context.design is None:
        raise CommandError("NO_DESIGN", "No design is open.")
    if RECORDING in command.needs and context.dump is None:
        raise CommandError("NO_RECORDING", "No recording is open. " + (
            "The Waves tab can open one." if context.window else "--waves names one."))
    known = {p.name: p for p in command.params}
    for key in params:
        if key not in known:
            raise CommandError("INVALID_ARGUMENT", f"{command.words} has no parameter “{key}”.")
    given = {}
    for p in command.params:
        if params.get(p.name) is not None:
            given[p.name] = p.check(params[p.name])
        elif p.required:
            raise CommandError("INVALID_ARGUMENT", f"{p.flag if p.option else f'<{p.name}>'} is missing. "
                               f"Usage: {command.syntax}")
        else:
            given[p.name] = p.default
    return context.run(command, given)

"""The file of a saved debug session: what was open, and where the work stopped. No Qt in here.

    write(path, contents)
    contents = read(path)          # SessionError says why it cannot be used

It is JSON. Files are named relative to its own folder, so that a project can be moved or shared with it,
and folders end in "/". `contents` has full paths, and is always complete: what a file lacks gets its usual
value.
"""
import json
import math
import os
from pathlib import Path

SUFFIX = ".bajic"
VERSION = 1
_MARK = "bajic session"      # the key with the version


class SessionError(Exception):
    pass


class Maybe:
    """A value that can be missing."""
    def __init__(self, shape):
        self.shape = shape


class File(str):
    """The path of a file or folder."""


_FILE = File("")
_HIT = {"module": "", "kind": "", "signal": "", "file": _FILE, "line": 1, "text": "", "box": Maybe(""),
        "code": False}
# The usual values. [x] is a list of x, and {str: x} has any names.
_SHAPE = {
    "note": "",
    "design": {"paths": [_FILE], "defines": [""], "includes": [_FILE], "library": [_FILE]},
    "recording": Maybe({"file": _FILE, "size": 0, "modified": 0, "scopes": {str: ""}}),
    "waves": {"signals": [{"path": "", "base": "", "radix": "", "curve": False}],
              "selected": "", "cursors": [Maybe(0)], "active": 0,
              "unit": [0],                                # of the times: waves.Dump.scale
              "view": Maybe({"start": 0.0, "per": 1.0}),  # None: the whole recording
              "columns": [0], "values": True},
    "place": {"module": "", "signals": [""], "box": "",
              "source": Maybe({"file": _FILE, "line": 1, "text": "", "module": ""})},
    "view": {"colors": "", "tab": "Console", "panel": True, "hierarchy": True, "sizes": [[0]],
             "clocks": True, "arrays": False, "symbols": True,
             "only": {"clocks": False, "activity": False, "lint": False}, "between": False,
             "waves window": Maybe("")},                  # its geometry, if they are in their own
    "traces": [{"title": "", "signal": Maybe(_HIT), "hits": [_HIT], "value": "", "time": "", "note": "",
                "details": [[""]]}],
    "log": [{"time": "", "text": "", "details": [""], "error": False}],      # the console
}


def _walk(value, shape, name, on_file):
    """`value` with everything that `shape` has, or SessionError. Files go through `on_file`."""
    def wrong():
        return SessionError(f"“{name}” is not what it should be.")
    if isinstance(shape, Maybe):
        return None if value is None else _walk(value, shape.shape, name, on_file)
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            raise wrong()
        if str in shape:
            return {k: _walk(v, shape[str], f"{name}: {k}", on_file) for k, v in value.items()}
        return {k: _walk(value[k], s, f"{name}: {k}" if name else k, on_file) if k in value else _usual(s)
                for k, s in shape.items()}
    if isinstance(shape, list):
        if not isinstance(value, list):
            raise wrong()
        return [_walk(v, shape[0], name, on_file) for v in value]
    if isinstance(shape, File):
        if not isinstance(value, str) or not value or "\0" in value:
            raise wrong()
        return on_file(value)
    if isinstance(shape, float) and type(value) is int:
        value = float(value)
    if type(value) is not type(shape) or isinstance(value, float) and not math.isfinite(value):
        raise wrong()
    return value


def _usual(shape):
    if isinstance(shape, Maybe):
        return None
    if isinstance(shape, dict):
        return {k: _usual(s) for k, s in shape.items() if k is not str}
    return [] if isinstance(shape, list) else shape


def full(path):
    """The full path. A link stays one, such as latest.fst to the newest recording."""
    path = Path(os.path.abspath(os.path.expanduser(path)))
    return str(Path(os.path.realpath(path.parent), path.name))


def write(path, contents):
    """Save a session. The old file stays as it was if that fails (OSError)."""
    path = os.path.realpath(path)
    folder = os.path.dirname(path)

    def relative(file):
        end = "/" * os.path.isdir(file)
        try:
            return Path(os.path.relpath(full(file), folder)).as_posix() + end
        except ValueError:                       # another drive
            return Path(full(file)).as_posix() + end
    text = json.dumps({_MARK: VERSION, **_walk(contents, _SHAPE, "", relative)}, indent=1, ensure_ascii=False)
    part = path + ".part"
    try:
        with open(part, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        os.replace(part, path)
    except OSError:
        if os.path.exists(part):
            os.remove(part)
        raise


def read(path):
    """The contents of a session file. Whether the files in it still exist is not checked."""
    name, folder = Path(path).name, os.path.dirname(os.path.realpath(path))
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise SessionError(f"Cannot read {path}: {e.strerror}.") from e
    except (ValueError, RecursionError) as e:
        raise SessionError(f"{name} is damaged, or not a session of Bajic: {e}.") from e
    version = data.get(_MARK) if isinstance(data, dict) else None
    if type(version) is not int:
        raise SessionError(f"{name} is not a session of Bajic.")
    if version > VERSION:
        raise SessionError(f"{name} was saved by a newer version of Bajic.")

    def there(file):
        found = os.path.normpath(os.path.join(folder, file))
        return found + "/" * file.endswith("/")
    try:
        contents = _walk(data, _SHAPE, "", there)
    except SessionError as e:
        raise SessionError(f"{name} is damaged: {e}") from e
    if not contents["design"]["paths"]:
        raise SessionError(f"{name} is damaged: it names no design.")
    return contents


class Moves:
    """Where files are now. What moved together is found together."""

    def __init__(self):
        self._pairs = []                         # (old folder, new folder)

    def add(self, old, new):
        """The user found `old` at `new`."""
        old, new = Path(old), Path(new)
        while old.name and old.name == new.name:
            old, new = old.parent, new.parent
        self._pairs.append((old, new))

    def find(self, file):
        """The path to use, whether it exists or not."""
        if os.path.exists(file):
            return file
        for old, new in self._pairs:
            if Path(file).is_relative_to(old) and (there := new / Path(file).relative_to(old)).exists():
                return str(there) + "/" * file.endswith("/")
        return file

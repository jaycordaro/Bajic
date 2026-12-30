"""Lets other programs on this computer run commands in an open Bajic. No Qt in here.

    server = Server(answer, port=0)         # on 127.0.0.1 only; 0: the system chooses a free port
    server.key                              # a program must know it, besides the port

One JSON object per line, as in JSON-RPC 2.0. The first request must be session.authenticate; the others are
the commands of commands.py. Each client has a thread, in which answer(client, method, params, check) is
called; check() raises Stop when nobody needs the answer any more.
"""
import hmac
import json
import os
import re
import secrets
import select
import socket
import stat
import sys
import threading
import time
from pathlib import Path

from commands import SCHEMA, CommandError

HOST = "127.0.0.1"
CLIENTS = 4
SIZE = 1 << 20                                # bytes in a request or an answer, at most
TO_START, TO_ANSWER, TO_SEND = 5, 30, 10      # seconds
PARSE, REQUEST, METHOD, PARAMS, INTERNAL = -32700, -32600, -32601, -32602, -32603
KEY, DENIED, STALE, ABSENT, BUSY, LARGE = -32001, -32002, -32003, -32004, -32005, -32006
_CODES = {"UNKNOWN_COMMAND": METHOD, "INTERNAL_ERROR": INTERNAL,
          **dict.fromkeys(["INVALID_ARGUMENT", "INVALID_TIME", "TIME_OUT_OF_RANGE"], PARAMS)}


class Problem(Exception):
    """An answer that is an error. `name`: the code for programs, as in CommandError."""

    def __init__(self, code, name, message, **more):
        super().__init__(message)
        self.code, self.message, self.data = code, message, {"code": name, **more}


class Stop(Exception):
    """The client has gone, or may not go on."""


class Client:
    def __init__(self, server, sock, number):
        self.server, self.sock = server, sock
        self.name, self.known = f"program {number}", False       # known: it had the key
        self.closed = False
        self.deadline = None                     # of the request that is being answered

    # ---- its thread
    def run(self):
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            start = time.monotonic()
            for line in self._lines(start + TO_START):
                if not self._answer(line):
                    break
        except (OSError, Stop):
            pass
        finally:
            self.close()
            self.server.gone(self)

    def _lines(self, until):
        rest = b""
        while not self.closed:
            line, end, after = rest.partition(b"\n")
            if len(line) > SIZE:
                self._send(None, error=Problem(REQUEST, "TOO_LARGE", f"A request has at most {SIZE} bytes."))
                return
            if end:
                rest = after
                yield line
                continue
            left = None if self.known else until - time.monotonic()
            if left is not None and left <= 0:
                return
            self.sock.settimeout(left)
            more = self.sock.recv(1 << 16)
            if not more:
                return
            rest += more

    def _answer(self, line):
        """Answer a request. Whether to go on."""
        try:
            request = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            self._send(None, error=Problem(PARSE, "PARSE_ERROR", "This is not JSON."))
            return self.known
        number = request.get("id") if isinstance(request, dict) else None
        good = type(number) in (str, int)
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" \
                or not isinstance(request.get("method"), str) or "id" in request and not good:
            self._send(number if good else None, error=Problem(
                REQUEST, "INVALID_REQUEST", "A request is one object with jsonrpc, id, method and params."))
            return self.known
        if "id" not in request:                  # a notification has no answer, and does nothing
            return True
        self.deadline = time.monotonic() + TO_ANSWER
        try:
            method, params = request["method"], request.get("params", {})
            if not self.known:
                self._send(number, self._authenticate(method, params))
                return True
            if not isinstance(params, dict):
                raise Problem(PARAMS, "INVALID_ARGUMENT", "params must be an object with names.")
            if method == "session.authenticate":
                raise Problem(REQUEST, "INVALID_REQUEST", "This connection has given the key already.")
            self._send(number, self.server.answer(self, method, params, self.check))
        except Problem as e:
            self._send(number, error=e)
        except CommandError as e:
            self._send(number, error=Problem(_CODES.get(e.code, ABSENT), e.code, e.message, **e.more))
        except (OSError, Stop):
            raise
        except Exception:                        # a mistake in Bajic
            name = secrets.token_hex(4)
            self.server.report(name, sys.exc_info())
            self._send(number, error=Problem(INTERNAL, "INTERNAL_ERROR", "Something went wrong in Bajic. Its "
                                             "console says more.", diagnostic=name))
        return self.known

    def _authenticate(self, method, params):
        key = params.get("key") if isinstance(params, dict) else None
        if method != "session.authenticate" or not isinstance(key, str) or not self.server.is_key(key):
            raise Problem(KEY, "NOT_AUTHENTICATED", "The session key is needed first.")
        if params.get("api", SCHEMA) != SCHEMA:
            raise Problem(PARAMS, "INVALID_ARGUMENT", f"This is {SCHEMA}.")
        name = params.get("client")
        if isinstance(name, str) and (name := re.sub(r"[^\w .+-]", "", " ".join(name.split())).strip()[:40]):
            self.name = name
        self.check()
        self.known = True
        return self.server.welcome(self)

    def _send(self, number, result=None, error=None):
        def text(**what):
            return json.dumps({"jsonrpc": "2.0", "id": number, **what}, separators=(",", ":")).encode() + b"\n"
        data = text(error={"code": error.code, "message": error.message, "data": error.data}) if error \
            else text(result=result)
        if len(data) > SIZE:
            data = text(error={"code": LARGE, "message": "The answer is too long. Ask for less, with a limit, fewer "
                               "steps or a narrower name.", "data": {"code": "RESULT_TOO_LARGE", "bytes": len(data)}})
        self.sock.settimeout(TO_SEND)
        self.sock.sendall(data)

    # ---- from any thread
    def check(self):
        """Raise something if the answer is not needed any more."""
        if self.closed or self.server.closed:
            raise Stop
        try:
            if select.select([self.sock], [], [], 0)[0] and not self.sock.recv(1, socket.MSG_PEEK):
                raise Stop
        except (OSError, ValueError):
            raise Stop from None
        if time.monotonic() > self.deadline:
            raise Problem(BUSY, "TIMEOUT", f"This took more than {TO_ANSWER} seconds.")

    def close(self):
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)             # wakes its thread
        except OSError:
            pass
        self.sock.close()


class Server:
    """Listens until close(). OSError if the port cannot be had."""

    def __init__(self, answer, port=0, welcome=lambda client: {}, changed=lambda: None,
                 report=lambda name, error: None):
        """`welcome` gives the answer to the right key. `changed`: called when a client comes or goes;
        `report`: with a name and sys.exc_info(). All of them are called in other threads."""
        self.answer, self.welcome, self.report, self._changed = answer, welcome, report, changed
        self._key = secrets.token_urlsafe(32)
        self.instance = secrets.token_hex(4)     # tells this one from another with the same name
        self.closed, self._clients, self._lock, self._count = False, [], threading.Lock(), 0
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "posix":               # the same port can be had again right away
                self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._socket.bind((HOST, port))
            self._socket.listen(CLIENTS)
        except (OSError, OverflowError):
            self._socket.close()
            raise
        self._threads = []                       # of clients
        self._socket.settimeout(0.1)
        self.port = self._socket.getsockname()[1]
        self._thread = threading.Thread(target=self._accept, daemon=True, name="Bajic listens")
        self._thread.start()

    @property
    def key(self):
        return self._key

    def is_key(self, text):
        return not self.closed and hmac.compare_digest(text.encode("utf-8", "replace"), self._key.encode())

    @property
    def clients(self):
        """Those that had the key."""
        with self._lock:
            return [c for c in self._clients if c.known]

    def _accept(self):
        while not self.closed:
            try:
                sock, _ = self._socket.accept()
            except TimeoutError:
                continue
            except OSError:
                if self.closed:
                    break
                time.sleep(0.1)                  # such as too many open files
                continue
            sock.setblocking(True)
            with self._lock:
                room = len(self._clients) < CLIENTS and not self.closed
                if room:
                    self._count += 1
                    client = Client(self, sock, self._count)
                    self._clients.append(client)
            if room:
                thread = threading.Thread(target=client.run, daemon=True, name=f"Bajic client {self._count}")
                self._threads = [t for t in self._threads if t.is_alive()] + [thread]
                thread.start()
                continue
            try:
                sock.settimeout(1)
                sock.sendall(b'{"jsonrpc":"2.0","id":null,"error":{"code":%d,"message":"%d programs are connected '
                             b'already.","data":{"code":"BUSY"}}}\n' % (BUSY, CLIENTS))
            except OSError:
                pass
            sock.close()
        self._socket.close()

    def working(self):
        """Whether a thread is not at its end yet, also after close()."""
        return self._thread.is_alive() or any(t.is_alive() for t in self._threads)

    def gone(self, client):
        with self._lock:
            self._clients.remove(client)
        if client.known:
            self._changed()

    def close(self):
        """Nobody can connect or ask any more. The key is worthless from now on."""
        with self._lock:
            self.closed = True
            clients = list(self._clients)
        for c in clients:
            c.close()
        self._thread.join(2)


# ------------------------------------------------------------------ the file with the key

def folder():
    return Path.home() / ".bajic"


def _own(path, mode, kind):
    """Whether something is ours alone, and not a link to something else."""
    s = os.lstat(path)
    return kind(s.st_mode) and s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == mode


NAME = re.compile(r"[A-Za-z][\w.-]{0,39}", re.A)


def write_file(server, edit, name=""):
    """A file that only this user can read, from which programs learn the port and the key. Its path, or None
    where that cannot be promised, as on Windows. OSError if it is not safe.

    With a `name`, the file is always called that, so that a program needs to be told only once."""
    if os.name != "posix":
        if name:
            raise OSError("a session can only have a name where others cannot read its key")
        return None
    place = folder()
    place.mkdir(mode=0o700, exist_ok=True)
    if stat.S_ISDIR(os.lstat(place).st_mode) and os.lstat(place).st_uid == os.getuid():
        os.chmod(place, 0o700)
    if not _own(place, 0o700, stat.S_ISDIR):
        raise OSError(f"{place} is not a folder that only you can use")
    _tidy(place)
    path = place / f"{name or f'{os.getpid()}-{server.instance}'}.json"
    if os.path.lexists(path):
        if _answers(path):
            raise OSError(f"another window has the name {name}")
        os.remove(path)                          # its Bajic was killed
    text = json.dumps({**details(server), "name": name, "pid": os.getpid(), "edit": edit}) + "\n"
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600), "w") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(text)
    if not _own(path, 0o600, stat.S_ISREG):      # such as on a disk without permissions
        os.remove(path)
        raise OSError(f"{path} cannot be kept from other users")
    return path


def details(server):
    """What a program needs to connect."""
    return {"host": HOST, "port": server.port, "key": server.key, "instance": server.instance, "api": SCHEMA}


def read_file(path):
    """The same, from the file. OSError if there is none, ValueError if it cannot be trusted."""
    if os.name == "posix":
        s = os.lstat(path)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or stat.S_IMODE(s.st_mode) & 0o077:
            raise ValueError(f"{path} is not a file that only you can use")
    with open(path, encoding="utf-8") as f:
        found = json.loads(f.read(1 << 16))
    if not isinstance(found, dict) or found.get("host") != HOST or type(found.get("port")) is not int \
            or not 0 < found["port"] < 65536 or not all(isinstance(found.get(k), str) for k in ("key", "instance")):
        raise ValueError(f"{path} does not say how to connect")
    return found


def _answers(path):
    """Whether a Bajic is still there for a file with the key."""
    try:
        there = read_file(path)
        with socket.create_connection((HOST, there["port"]), timeout=2) as s, s.makefile("rwb") as f:
            f.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "session.authenticate",
                                "params": {"key": there["key"], "client": "another window"}}).encode() + b"\n")
            f.flush()
            answer = json.loads(f.readline(SIZE))
        busy = answer.get("error", {}).get("data", {}).get("code") == "BUSY"
        return busy or answer.get("result", {}).get("instance") == there["instance"]
    except (OSError, ValueError, AttributeError):
        return False


def _tidy(place):
    """Remove the files of a Bajic that was killed."""
    for f in place.glob("*.json"):
        m = re.fullmatch(r"(\d+)-[0-9a-f]{8}\.json", f.name)
        if not m:
            continue
        try:
            os.kill(int(m[1]), 0)
        except (ProcessLookupError, OverflowError):
            f.unlink(missing_ok=True)
        except OSError:                          # it runs, as another user
            pass

# Automate a debug check

[Bajic](../README.md) · [Setup](setup.md) · Run examples from the repository root.

Use the terminal for batch checks. The Console, JSON-RPC socket and Model Context Protocol (MCP) server work with an open window. After [setup](setup.md), activate the environment with `source .venv/bin/activate` for the `python` examples.

## Commands in the terminal

With `--command`, Bajic answers in the terminal and opens no window. It needs no display then, so it also works in
scripts and on servers.

    python bajic.py tests/data/pipe.sv --waves tests/data/pipe.vcd --command "value pipe.q --at 60ns"
    pipe.q[3:0] = 4'b0111 at 60 ns (last change 45 ns)

| Command | Result |
| --- | --- |
| `help`, `help trace x` | all commands, or one |
| `design info` | top modules, files, the recording |
| `find <pattern>` | modules, instances and signals by name; `*` and `?` are wildcards |
| `signal info <signal>` | type, direction, declaration |
| `value <signal> --at <time>` | the value and its last change; `--before` reads it right before that time |
| `trace drivers <signal>`, `trace loads <signal>` | the code that writes or reads it |
| `trace active <signal> --at <time>` | the code that gave it that value |
| `trace temporal <signal> --at <time>` | back through registers and logic; `--max-steps` is usually 30 |
| `trace x <signal> --at <time>` | where an X or Z comes from; `--nearest` goes to the nearest time that has one |

- A signal is its full path in the design, or the end of it if that is unique: `u_fetch.irq`. `[3]`, `[7:4]` or `.field`
  takes a part. A time needs its unit: `60ns`, `1.25us`.
- `--command` can be given again. The commands run in order and stop at the first that fails.
- `--format json` writes one line of JSON for each command, with `{"error": {"code": ..., "message": ...}}` for one that
  failed. `revision` stands for exactly this source and recording. Messages go to stderr.
- A trace says how sure it is: `confirmed`, `possible` (something was not recorded, or the code gives another value) or
  `unresolved`. `truncated` means that there is more.
- A saved session can be given instead of the files: `python bajic.py uart_bug.bajic --command "design info"`.

| Exit code | Meaning |
| --- | --- |
| 0 | all commands were answered; finding nothing is an answer too |
| 2 | a command, argument or time is wrong |
| 3 | no such signal or value, or no design or recording is open |
| 4 | a file cannot be used, or the analysis failed |
| 130 | interrupted |

To compare a sample with its previous value, quote each command separately. The shell passes brackets and wildcards through unchanged inside these quotes.

```bash
python bajic.py tests/data/mix.sv --waves tests/data/mix.vcd --format json \
  --command 'value mix.u.q --at 25ns --before' \
  --command 'value mix.u.q --at 25ns'
```

Expect `0x67` before the edge and `0xCF` after it. Check the exit status before consuming the second result.

## Commands in the console

The same commands can be typed below the log in the Console tab. There, `--at` can be left out: the time is that of the
selected cursor in the waves, and the log shows which one it was. Three more commands change what the window shows:

| Command | Effect |
| --- | --- |
| `show <path>` | opens an instance or a signal in the diagram and the source |
| `cursor <time>` | moves the selected cursor |
| `waves add <signal>` | adds a signal to the waves, once |

Tab completes commands, options and names, one step of a path at a time; if there are several, it lists them, and Escape
closes the list. Up and Down bring back earlier lines; they are not saved. A saved session has the log, but opening it
runs nothing.

The console also has the commands that connected programs may only use with `--edit`:

| Command | Effect |
| --- | --- |
| `reload` | reads the source again, and the recording if it has changed |
| `waves open <file>` | opens another recording |
| `waves remove <signal>` | removes a signal from the waves |
| `save [file]` | saves the session: in its own file, or a new one |

`waves list` shows which signals and cursors there are.

With `mix.sv` and `mix.vcd` open, enter these lines one at a time in **Console**.

```text
show mix.v.q
waves add mix.v.q
cursor 25ns
trace active mix.v.q
```

The trace should identify [the clocked assignment](../tests/data/mix.sv#L13). Use `--at 25ns` to repeat the query independently of the selected cursor.

## Let other programs connect

Start the pipeline demo in one terminal. Keep this window open while running the client.

```bash
.venv/bin/python bajic.py tests/data/pipe.sv --waves tests/data/pipe.vcd --listen-local
```

Or switch it on in the settings menu (the gear). Without that, nothing listens.

- **Who:** only programs on this computer, on `127.0.0.1`, that know the port and the session key. The system chooses the
  port; `--listen-local 5555` sets it. The key is new each time.
- **How they learn both:** Bajic prints the name of a file in `~/.bajic` that only you can read. The settings menu can copy
  its path, or the port and the key themselves. The key is in no log and no saved session.

- **What you see:** the port and the number of programs in the status bar, and in the console what they move or change.
- **When it ends:** when you switch it off, close the window, or open another design.

To let connected programs also change the session, start Bajic with `--edit`:

```bash
.venv/bin/python bajic.py tests/data/pipe.sv --waves tests/data/pipe.vcd --listen-local --edit
```

| Interface | Default when listening | Additional operations with `--edit` |
| --- | --- | --- |
| Local socket | Query, trace, show signals, move cursors, add waves | Reload RTL, open a recording, remove waves, save the session |
| MCP | Query, trace, show signals, move cursors, add waves | Reload RTL and open a recording |

Neither interface writes RTL. Enable editing only when needed. The connection file contains a secret. Keep it out of version control, screenshots and chat.

### Query the open recording from Python

Save this [JSON-RPC 2.0](https://www.jsonrpc.org/specification) client as `ask.py`. In another terminal run `python3 ask.py "/path/to/connection.json"` using the path printed by Bajic. The response for `pipe.q` contains `0111`.

```python
import json, socket, sys

bajic = json.load(open(sys.argv[1]))
lines = socket.create_connection((bajic["host"], bajic["port"])).makefile("rw", encoding="utf-8")

def ask(method, **params):
    print(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}), file=lines, flush=True)
    return json.loads(lines.readline())

ask("session.authenticate", key=bajic["key"], client="my script")
print(ask("wave.value", signal="pipe.q", at="60ns"))
```
`command.list` describes the methods and their parameters. Each answer has a `revision`; a request that gives one is refused
if the design or the recording has changed since. Keep the connection open until the answer is there: closing it stops the
work. There can be four programs at a time, and an answer may take 30 seconds.

### Connect a language model

Launch a named local session on macOS or Linux. Install the optional server package in the same environment.

```bash
.venv/bin/python -m pip install -r requirements-mcp.txt
.venv/bin/python bajic.py tests/data/mix.sv --waves tests/data/mix.vcd --listen-local --name mix
```

The [MCP](https://modelcontextprotocol.io) client starts `bajic_mcp.py` locally. It connects to the named window using the connection file. Register it once with your client, substituting absolute paths.

**Claude Code**

```bash
claude mcp add bajic -- /path/to/Bajic/.venv/bin/python /path/to/Bajic/bajic_mcp.py --name mix
```

**Codex**

```bash
codex mcp add bajic -- /path/to/Bajic/.venv/bin/python /path/to/Bajic/bajic_mcp.py --name mix
```

Start a new conversation and ask

> Show `mix.v.q` in the diagram and source. What drove it at 25 ns?

Check the response against [mix.sv line 13](../tests/data/mix.sv#L13). The expected result is `8'b01100111` from `q <= d` in instance `mix.v`. A client can verify this using the trace result and source location. Bajic returns signal names, values, connectivity, file names and line numbers. It does not send the source text through these tools.

The listener accepts connections on this computer only. A client may send tool results to a remote model provider. Check your project's data-sharing rules before connecting. A browser-only model needs a local client or bridge.

Two windows cannot use the same name. Reopening a named window generates a new key and the server discovers it again. For an unnamed session use `--connection FILE` in place of `--name mix`. If a tool cannot connect, check the window name, listener status and connection path.

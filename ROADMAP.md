# Roadmap

What is done and what comes next. [docs/roadmap-spec.md](docs/roadmap-spec.md) says what each feature should do
(review draft 0.2, 29 December 2026). Its status column stays as it was on that day; this page is the current one.

A feature gets four ticks, in this order:

- **Implemented:** the behaviour in the specification is there, or this page says what was left out.
- **Verified:** its acceptance checks pass, as automated tests where possible, and so does the whole test suite.
- **Committed:** it is in a commit on a branch.
- **Merged:** its pull request is in `main`.

## Status

11 of 31 merged, 3 begun (the first part of P26 is merged, P13 is in an open pull request, P31 is committed on a
branch), 17 not started. Last checked on 30 December 2026.

| | Feature | Implemented | Verified | Committed | Merged | Where |
|---|---|:---:|:---:|:---:|:---:|---|
| [P01](docs/roadmap-spec.md#p01) | Temporal signal tracing | ✅ | ✅ | ✅ | ✅ | [#9](https://github.com/jaycordaro/Bajic/pull/9) |
| [P02](docs/roadmap-spec.md#p02) | X-origin tracing | ✅ | ✅ | ✅ | ✅ | [#9](https://github.com/jaycordaro/Bajic/pull/9) |
| [P03](docs/roadmap-spec.md#p03) | Clock domain visualization (CDC) | ✅ | ✅ | ✅ | ✅ | [#10](https://github.com/jaycordaro/Bajic/pull/10) |
| [P04](docs/roadmap-spec.md#p04) | Native FST support | ✅ | ✅ | ✅ | ✅ | [#9](https://github.com/jaycordaro/Bajic/pull/9) |
| [P05](docs/roadmap-spec.md#p05) | Toggle and activity analysis | ✅ | ✅ | ✅ | ✅ | [#11](https://github.com/jaycordaro/Bajic/pull/11) |
| [P06](docs/roadmap-spec.md#p06) | RTL structural lint overlays | ✅ | ✅ | ✅ | ✅ | [#13](https://github.com/jaycordaro/Bajic/pull/13) |
| [P07](docs/roadmap-spec.md#p07) | Saved debug sessions | ✅ | ✅ | ✅ | ✅ | [#15](https://github.com/jaycordaro/Bajic/pull/15) |
| [P08](docs/roadmap-spec.md#p08) | Reset domain analysis (RDC) | – | – | – | – | builds on P03 |
| [P09](docs/roadmap-spec.md#p09) | Shared command-line and interactive console interface | ✅ | ✅ | ✅ | ✅ | [#18](https://github.com/jaycordaro/Bajic/pull/18) |
| [P10](docs/roadmap-spec.md#p10) | Localhost-only socket API for LLMs and external programs | ✅ | ✅ | ✅ | ✅ | [#19](https://github.com/jaycordaro/Bajic/pull/19) |
| [P11](docs/roadmap-spec.md#p11) | Native MCP server | ✅ | ✅ | ✅ | ✅ | [#20](https://github.com/jaycordaro/Bajic/pull/20) |
| [P12](docs/roadmap-spec.md#p12) | Critical path visualization | ✅ | ✅ | ✅ | ✅ | [#21](https://github.com/jaycordaro/Bajic/pull/21) |
| [P13](docs/roadmap-spec.md#p13) | Interactive FSM visualization | ✅ | ✅ | ✅ | – | [#22](https://github.com/jaycordaro/Bajic/pull/22), on top of P12 |
| [P14](docs/roadmap-spec.md#p14) | Hardware-aware Git diff | – | – | – | – |  |
| [P15](docs/roadmap-spec.md#p15) | Waveform comparison | – | – | – | – | builds on P04 |
| [P16](docs/roadmap-spec.md#p16) | Protocol decoding | – | – | – | – |  |
| [P17](docs/roadmap-spec.md#p17) | Pipeline visualization | – | – | – | – |  |
| [P18](docs/roadmap-spec.md#p18) | Register inventory | – | – | – | – | builds on P03 |
| [P19](docs/roadmap-spec.md#p19) | Memory inference analysis | – | – | – | – | builds on estimates |
| [P20](docs/roadmap-spec.md#p20) | Assertion visualization | – | – | – | – |  |
| [P21](docs/roadmap-spec.md#p21) | Coverage visualization | – | – | – | – |  |
| [P22](docs/roadmap-spec.md#p22) | Clock-gating analysis | – | – | – | – | builds on P05 |
| [P23](docs/roadmap-spec.md#p23) | Parameter exploration | – | – | – | – | builds on estimates, P12 optional |
| [P24](docs/roadmap-spec.md#p24) | Formal counterexample integration | – | – | – | – | builds on waves |
| [P25](docs/roadmap-spec.md#p25) | Automated design documentation | – | – | – | – | builds on P18, P19 optional |
| [P26](docs/roadmap-spec.md#p26) | Automated CI regression tests | first part | first part | first part | first part | [#16](https://github.com/jaycordaro/Bajic/pull/16) |
| [P27](docs/roadmap-spec.md#p27) | Real-world RTL regression corpus | – | – | – | – |  |
| [P28](docs/roadmap-spec.md#p28) | Performance benchmarks | – | – | – | – |  |
| [P29](docs/roadmap-spec.md#p29) | Standalone application distribution | – | – | – | – |  |
| [P30](docs/roadmap-spec.md#p30) | Command-line analysis reports | – | – | – | – | builds on P09 |
| P31 | PySide6 instead of PyQt6, for release 1.0 | ✅ | – | ✅ | – | branch `feature/pyside6`; not in the specification |

Also merged, but not a feature in the list: native Yosys, and designs in `/tmp` on Linux ([#14](https://github.com/jaycordaro/Bajic/pull/14)).

## Next steps

After these, the order of the table.

### 1. P07: finish saved sessions

- [x] Save and reopen sessions
- [x] Save the console log too
- [x] Test both together with the current `main`
- [x] Commit the log
- [x] Open the pull request ([#15](https://github.com/jaycordaro/Bajic/pull/15))
- [x] Merge

### 2. P26, first part: tests on every pull request

- [x] One job on Linux with one Python version, for pull requests and `main`
- [x] Say which tests were skipped and why
- [x] Show that a broken test fails the check, and that repairing it passes again
- [x] Open the pull request ([#16](https://github.com/jaycordaro/Bajic/pull/16))
- [x] Merge

More systems, and jobs with native Yosys, Verilator or asm2rtl, stay in P26 for later.

### 3. P09: commands in the terminal and the console

- [x] The list of commands, with typed parameters, results and errors, without Qt
- [x] Exact times, before or at an edge, and the revision of the design and recording
- [x] `design info`, `find`, `signal info`, `value`
- [x] `trace drivers`, `trace loads`, `trace active`, `trace temporal`
- [x] `trace x`: only `--nearest` moves to another time. The specification's `pipe.bad` at 120 ns needs it: it is 0 then
- [x] `--command` and `--format json`, without a window
- [x] The acceptance checks in P09.4 for the terminal
- [x] The input line in the console, with history and completion
- [x] `show`, `cursor`, `waves add`
- [x] The acceptance checks in P09.4 for the console
- [x] Commit
- [x] Open the pull request ([#18](https://github.com/jaycordaro/Bajic/pull/18))
- [x] Merge

Some X traces in a large recording take up to 7 seconds.

### 4. P10: local socket

- [x] A socket on 127.0.0.1 only, off unless it is wanted: `--listen-local`, or the settings menu
- [x] A new session key each time, and a file with it that only the user can read
- [x] Requests and answers as in P10.2, with the errors and limits of P10.3
- [x] Navigation for every connected program, and changes to the session with `--edit` (D2)
- [x] `reload`, `waves open`, `waves remove`, `waves list` and `save`, in the console too
- [x] The window can be used while a trace runs, and an answer about an old design is refused
- [x] The acceptance checks in P10.4
- [x] Commit
- [x] Open the pull request ([#19](https://github.com/jaycordaro/Bajic/pull/19))
- [x] Merge

Different from the specification: navigation needs no separate permission (D2), the parameter with the key is called
`key`, and long lists are read on with `offset` and `revision` instead of a token. There is no IPv6. On Windows there
is no file with the key; it can be copied from the window.

### 5. P11: MCP server

- [x] Named sessions: `--listen-local --name pipe` always writes `~/.bajic/pipe.json`, so that a client is set up once.
      The key in it is still new each time. If that session is not open, the client gets an error, not another window
- [x] An MCP server over standard input and output that connects to one open window (D5)
- [x] The tools of P11.3, which give facts only (D4): 25 search results unless more are asked for, 100 at most, and 30
      steps in a trace
- [x] Four more tools: `waves_list`, `waves_add`, and with `--edit` `reload` and `open_recording`
- [x] The acceptance checks in P11.5
- [x] Commit
- [x] Open the pull request ([#20](https://github.com/jaycordaro/Bajic/pull/20))
- [x] Merge

Different from the specification: the client names the session, instead of the path of a file that changes each time.
If a window is closed and opened again under the same name, the server connects to it at the next question and says that it
is a new one. The tools have short names (`find`, not `bajic_find`), as clients put the name of the server before them.
Lists of drivers and loads end after 100 places and say how many there are. Named sessions do not work on Windows.

### 6. P12: longest paths

- [x] The longest paths between registers and ports, one for each signal that they end at, by number of gates
- [x] The same by delay, from the tables of a cell library, with an assumed input slew and output load
- [x] A path through a cell without a delay is marked as incomplete and comes after the others
- [x] A drawing of each path, with links to the source
- [x] The acceptance checks in P12
- [x] Commit
- [x] Open the pull request ([#21](https://github.com/jaycordaro/Bajic/pull/21))
- [x] Merge

Different from the specification: a path is drawn on its own, not marked in the schematic. Only gates that still have a
name from the source lead to it. Buffers after cells with many loads are assumed, which can be turned off. Paths through
a loop of gates are not listed. The delays are for comparing paths, and usually higher than after real synthesis.

### 7. P13: state machines

- [x] Find the state machines of a module, or say why one cannot be read, with the line
- [x] Draw the states, and list the transitions with their conditions and places in the source
- [x] Follow the cursor: the state, the last change, and the condition that was true. Unrecorded signals make it uncertain
- [x] An ASM chart of the same machine, with outputs, register transfers and decisions, that follows the cursor too
- [x] The acceptance checks in P13
- [x] Commit
- [x] Open the pull request ([#22](https://github.com/jaycordaro/Bajic/pull/22)), to be merged after the one of P12
- [ ] Merge

Different from the specification: Bajic reads the state machines itself, so asm2rtl is not needed. “View as ASM +
datapath” still opens asm2rtl. The ASM chart inside Bajic was added. State machines in a struct, in several registers or
in a netlist are not found.

### 8. P31: PySide6 instead of PyQt6

Added after the specification, to prepare for release 1.0: PySide6 can be used under the LGPL, PyQt6 only under the GPL or a
commercial licence.

- [x] Bajic and its tests use PySide6. asm2rtl is its own program and can keep PyQt6
- [x] A window that is closed shows no more messages, as PySide6 keeps it in memory
- [x] All tests pass on macOS, and the pictures are the same as with PyQt6
- [ ] Try it by hand: menus, file dialogs, the separate waves window, dark mode, sessions
- [ ] The tests pass on Linux
- [x] Commit
- [ ] Open the pull request, after the one of P13 is merged
- [ ] Merge

### 9. P08: reset domains, with P18: register inventory

P18 needs the reset, enable and clock of each register, which P08 finds.

## Decisions

A tick means that it is decided. The others are the defaults that the specification recommends.

| | Question | Answer | Needed for | Decided |
|---|---|---|---|:---:|
| D1 | How scripts call Bajic | `--command`, can be repeated | P09 | ✅ |
| D2 | What a connected program may change | what the window shows; with `--edit` also the session: reload, recordings, waves, saving. Never the source | P10 | ✅ |
| D3 | How programs find the session | they know the port and the session key: from a file that only the user can read, or copied from the window | P10 | ✅ |
| D4 | How much of the design a model may get | facts only: names, values, connections, relative paths and lines. No source, whole recordings or logs | P11 | ✅ |
| D5 | MCP without an open window | not in the first release: it connects to an open window | P11 | ✅ |
| D6 | When CI starts | a small job while P09–P11 are built | P26 | ✅ |
| D7 | First package | macOS | P29 | – |

Bajic uses PySide6 instead of PyQt6 from release 1.0 on. PyQt6 is under the GPL or a commercial licence; PySide6 can also be
used under the LGPL. An application that contains it (P29) has to follow the terms of the LGPL, such as including the licence
texts and letting people replace the Qt libraries. Check these before publishing one.

# Bajic feature roadmap and specifications

**Review draft 0.2**  
29 December 2026  
[Priorities](#priorities) · [Command interface](#p09) · [Localhost API](#p10) · [MCP server](#p11) · [Review questions](#review)

Bajic is an open-source Python tool for exploring and debugging complex FPGA and ASIC designs at the register-transfer level (RTL). Built through vibe coding, it connects RTL source code with schematics, structural checks, and simulation waveforms. Engineers who use Verdi, SpyGlass, or ModelSim will recognize many of these workflows.

**Recommended starting point.** Build one command registry in P09. Let P10 run a permitted subset of those commands against an open Bajic window. In P11, expose that subset as named Model Context Protocol (MCP) tools. A developer can then ask “Why was `pipe.q` equal to 7 at 60 ns?” from a terminal, the console or an assistant and get the same answer.

<a id="priorities"></a>

## Priorities

**Status and effort.** Six features have merged. P07 is on a local branch. The other 23 are proposals. The hours below estimate an initial AI-assisted implementation with focused tests. They do not measure time spent or include production qualification. A dash indicates no estimate in the workbook. P11's new estimate assumes a working P10 and a compatible MCP SDK. The original estimates use the units from the workbook.

| Priority | Feature | Status | Area | AI-assisted hours | Original estimate |
|---:|---|---|---|---:|---:|
| [P01](#p01) | Temporal signal tracing | Merged | Debugging | — | 2–4 weeks |
| [P02](#p02) | X-origin tracing | Merged | Debugging | — | 2–4 weeks |
| [P03](#p03) | Clock domain visualization (CDC) | Merged | Design checks | — | 2–4 weeks |
| [P04](#p04) | Native FST support | Merged | Waveforms | — | 1–2 weeks |
| [P05](#p05) | Toggle and activity analysis | Merged | Power | — | 1–2 weeks |
| [P06](#p06) | RTL structural lint overlays | Merged | Design checks | 4–10 | 2–4 weeks |
| [P07](#p07) | Saved debug sessions | Local draft | Debugging | 1–3 | 3–5 days |
| [P08](#p08) | Reset domain analysis (RDC) | Planned | Design checks | 4–10 | 2–4 weeks |
| [P09](#p09) | Shared command-line and interactive console interface | Planned | Automation | 6–12 | — |
| [P10](#p10) | Localhost-only socket API for LLMs and external programs | Planned | Automation | 6–16 | — |
| [P11](#p11) | Native MCP server | Planned | Automation | 6–14 | — |
| [P12](#p12) | Critical path visualization | Planned | Timing | 8–24 | 4–8 weeks |
| [P13](#p13) | Interactive FSM visualization | Planned | Design insight | 3–8 | 1–2 weeks |
| [P14](#p14) | Hardware-aware Git diff | Planned | Design insight | 8–24 | 4–8 weeks |
| [P15](#p15) | Waveform comparison | Planned | Waveforms | 3–8 | 1–2 weeks |
| [P16](#p16) | Protocol decoding | Planned | Verification | 4–12 | 2–4 weeks |
| [P17](#p17) | Pipeline visualization | Planned | Debugging | 8–24 | 4–8 weeks |
| [P18](#p18) | Register inventory | Planned | Design insight | 1–3 | 3–5 days |
| [P19](#p19) | Memory inference analysis | Planned | Design checks | 2–6 | 1–2 weeks |
| [P20](#p20) | Assertion visualization | Planned | Verification | 8–24 | 4–8 weeks |
| [P21](#p21) | Coverage visualization | Planned | Verification | 4–12 | 2–4 weeks |
| [P22](#p22) | Clock-gating analysis | Planned | Power | 3–8 | 1–2 weeks |
| [P23](#p23) | Parameter exploration | Planned | Design insight | 3–8 | 1–2 weeks |
| [P24](#p24) | Formal counterexample integration | Planned | Verification | 1–3 | 3–5 days |
| [P25](#p25) | Automated design documentation | Planned | Documentation | 3–8 | 1–2 weeks |
| [P26](#p26) | Automated CI regression tests | Planned | Reliability | 2–5 | — |
| [P27](#p27) | Real-world RTL regression corpus | Planned | Reliability | 4–12 | — |
| [P28](#p28) | Performance benchmarks | Planned | Reliability | 3–8 | — |
| [P29](#p29) | Standalone application distribution | Planned | Distribution | 8–24 | — |
| [P30](#p30) | Command-line analysis reports | Planned | Automation | 4–12 | — |

## How to review this draft

- **P01–P06** describe the behaviors to preserve. The acceptance checks express what a regression test should establish. They are not a fresh test report.
- **P07** describes the saved-session work in the local checkout. **P08–P30** describe proposed scope. Commands, defaults, schemas and limits in those sections are review proposals.
- **Review by ID.** For example, “P10, allow cursor movement after local approval” or “P16, start with AXI-Lite.” The [decision list](#review) collects choices that affect more than one feature.
- **Evidence.** Each analysis should identify the instance and relevant bits, time or source location. An unavailable recording, incomplete trace or unsupported construct must remain distinguishable from a clean result. Structural checks and early timing or power estimates support design review. They cannot establish signoff.

### One example used throughout

The repository includes [pipe.sv](https://github.com/jaycordaro/Bajic/blob/c94a366c9f8d688ff8e8e8af59241b9aca079bf2/tests/data/pipe.sv), [pipe.vcd](https://github.com/jaycordaro/Bajic/blob/c94a366c9f8d688ff8e8e8af59241b9aca079bf2/tests/data/pipe.vcd) and [the corresponding trace tests](https://github.com/jaycordaro/Bajic/blob/c94a366c9f8d688ff8e8e8af59241b9aca079bf2/tests/test_flow.py). The VCD has 1 ns ticks and maps the design root `pipe` to `tb.dut`.

| Time | What the engineer should see |
|---:|---|
| 20 ns | The inputs become 3 and 4. |
| 25 ns | The input registers capture the operands. The addition produces 7. |
| 35 ns | The ALU output register captures 7. |
| 45 ns | The output `pipe.q` changes from 0 to 7. |
| 60 ns | The engineer samples `pipe.q`. Its four bits are `0111`. Its last change was at 45 ns. |

This distinction matters. A value request at 60 ns must leave the cursor where it is. A request to explain the change must identify 45 ns and retain 60 ns as the original query time.

<a id="p01"></a>

## P01. Temporal signal tracing

**Merged** · [Priorities](#priorities)

**Motivation.** Tracing a pipeline failure by hand takes many trips across clock edges.

**Benefit.** Follow a value back through registers and logic to the assignments that produced it.

**Behavior to preserve**

1. Start at a signal and cursor time, find its last change and follow the writes that explain the changed bits. Follow aliases and port slices across the hierarchy.
2. Display a time-ordered graph. Each step identifies the instance, bit range, value, evaluation time, assignment line and inputs. A register reads the value immediately before its active edge.
3. Show control dependencies separately. Follow the controlling condition when no data input explains the assignment. Let the engineer expand the remaining inputs or continue a bounded trace.
4. Identify terminal inputs, constants, missing samples and unsupported code. Preserve several possible assignments when the evidence is ambiguous.

**Acceptance.** Trace `pipe.q` at 60 ns. Check the 45, 35, 25 and 20 ns events above. Open the 35 ns step and verify its source line. Trace `pipe.done` through the counter and verify that expanding a bounded result adds history without duplicating prior steps.

**Implementation reference.** [PR #9](https://github.com/jaycordaro/Bajic/pull/9), `active.py`, `flow.py`, `flow_view.py` and `tests/test_flow.py`.

<a id="p02"></a>

## P02. X-origin tracing

**Merged** · [Priorities](#priorities)

**Motivation.** One unknown bit can spread across many downstream signals.

**Benefit.** Follow X and Z bits to an uninitialized register, an open port or conflicting drivers.

**Behavior to preserve**

1. Start from the X or Z bits at the selected time. If the interactive view chooses a nearby unknown sample, show the time it actually used. Automated calls must make that choice explicit.
2. Follow only contributing bits. Distinguish an unwritten register, self-dependent state without reset, conflicting drivers, undriven or floating nets, explicit X, an external input and an unexplained value.
3. Mark every origin in the flow and open the relevant declaration or write. When data is missing, report the missing signal or memory element and where tracing stopped.

**Acceptance.** At 120 ns, `pipe.bad` leads to unwritten `tag`, `pipe.fight` to conflicting writes of `both` and `pipe.float_x` to a floating bus. An unknown input masked by a known zero must not be presented as the cause of a known zero output.

**Boundary.** Follow simulated four-state semantics. An unknown condition on an `if` can select the else branch without creating an X at the output. The tool cannot infer every physical uncertainty from a digital recording.

<a id="p03"></a>

## P03. Clock domain visualization (CDC)

**Merged** · [Priorities](#priorities)

**Motivation.** Simulation can miss unsafe transfers between unrelated clocks.

**Benefit.** Color registers by clock and flag crossings for structural review.

**Behavior to preserve**

1. Resolve each register clock through ports, buffers and recognized gating. Retain the source of a gated clock. Give divided, multiplexed and unresolved clocks separate identities and show their parent clocks when known.
2. Color schematic registers and clock wires consistently. Show multiple domains on a mixed module. For each crossing, identify source and destination registers, domains, source locations, classification and supporting evidence.
3. Sort unprotected crossings first. Distinguish cases requiring inspection, related clocks and recognized protection patterns. Allow navigation to both ends and restoration of normal colors.

**Acceptance.** On `tests/data/cdc.sv`, distinguish a single sampling register, a two-stage synchronizer, early use of stage one and a divided clock. A multi-bit bus with independent synchronizers must not silently pass as a coherent transfer.

**Boundary.** [PR #10](https://github.com/jaycordaro/Bajic/pull/10) recognizes structural patterns. A recognized synchronizer does not prove pulse width, data stability or protocol correctness. Flag unclassified external clocks as a review limitation.

<a id="p04"></a>

## P04. Native FST support

**Merged** · [Priorities](#priorities)

**Motivation.** Large VCD files can exhaust memory before debugging begins.

**Benefit.** Read FST values on demand so long recordings open with less memory.

**Behavior to preserve**

1. Open an FST recording through the same waveform controls as VCD. Read signal names, widths, scale and available time range before decoding requested values.
2. Fetch history on demand. Support seeking, previous and next change, cursor values, source annotations and traces without expanding the whole recording into memory.
3. Preserve X/Z values, aliases and time units. Show dense activity as an overview when individual edges cannot be resolved at the current zoom. Keep exact values available when zooming in.

**Acceptance.** Compare `mix.vcd` with the zlib, FastLZ, LZ4 and whole-file FST fixtures. Compare the corresponding signal histories and sampled values, accounting for real-number precision. Exercise forward and backward seeking across compression blocks.

**Failure handling.** A truncated or growing recording must expose only complete data or give an actionable read error. A failed read must not supply a fabricated zero. See `fst.py` and `tests/test_fst.py`.

<a id="p05"></a>

## P05. Toggle and activity analysis

**Merged** · [Priorities](#priorities)

**Motivation.** A waveform alone makes it hard to spot unnecessary switching or weak stimulus.

**Benefit.** Rank busy signals, find stuck bits and compare register updates with clock activity.

**Behavior to preserve**

1. Choose the entire recording or the interval between cursors 1 and 2. Show the effective interval, module totals and how many signals lack recordings.
2. Count bit changes between known zero and one values. Ignore intermediate X/Z states and count an aliased signal once at its driver. Distinguish never-changing signals, partly inactive buses and high-activity signals.
3. For recorded clocks, relate changes to active edges. Identify registers that frequently hold their value and separate those with an existing enable from those that would require one.

**Acceptance.** Compare `tests/data/busy.vcd` against an independent bit-by-bit count for a full run, a subinterval and a single instant. A sequence `0, X, 1` contributes one toggle. A missing clock yields an unavailable rate.

**Boundary.** [PR #11](https://github.com/jaycordaro/Bajic/pull/11) estimates activity for a recording. Register-bits times idle edges is an opportunity metric. Estimating watts also requires physical and electrical inputs. P22 adds grouping by shared controls.

<a id="p06"></a>

## P06. RTL structural lint overlays

**Merged** · Earlier estimate of 4–10 hours · [Priorities](#priorities)

**Motivation.** Text warnings can be hard to match to the affected hardware.

**Benefit.** Show connectivity issues and Verilator diagnostics on the diagram and in source.

**Behavior to preserve**

1. Run built-in checks on elaborated logic. Identify undriven or overlapping writes, combinational feedback, possible latches, open inputs, width loss and unread signals. Keep the affected bit ranges.
2. When available, run Verilator in the background using the same file list, include paths and defines. Attribute each finding to its source. Consolidate equivalent reports while retaining diagnostic codes.
3. Show severity, instance count and location in the findings list. Highlight the owning box, wire and source line. Allow notes to be hidden without removing warnings.

**Acceptance.** In `tests/data/lint.sv`, distinguish disjoint writes from overlapping ones and a carry chain from a real loop. Run without Verilator and with a failing Verilator process. In both cases retain the built-in results and show which analysis ran.

**Status change.** [PR #13](https://github.com/jaycordaro/Bajic/pull/13) has merged since the spreadsheet was saved. Flag uncertain whole-word loops and incomplete source. Never imply that a skipped module passed.

<a id="p07"></a>

## P07. Saved debug sessions

**Local draft** · 1–3 hours estimated · [Priorities](#priorities)

**Motivation.** Reopening a bug requires rebuilding the waveform and navigation context.

**Benefit.** Save a .bajic file and resume the investigation with its signal list, cursors and notes.

**Local behavior to review**

1. Save a versioned JSON `.bajic` file on explicit request. Include design references, defines, includes, libraries, waveform mapping, signal ordering and formats, cursors, zoom, source position, window layout, trace history, console log and a user note.
2. Prefer paths relative to the session. Reopen via File, recent sessions or a positional path. Permit `--waves` to substitute a later recording. Preserve physical cursor time when the recording scale changes.
3. Resolve moved files and summarize missing signals or stale locations. Allow opening without the recording. Protect the previous session on a failed save or invalid load.

**Acceptance.** Save, move and reopen a project. Replace its recording, remove a signal and verify the missing item is reported. A corrupted session must not replace the active one. Check `tests/test_session.py` for round-trip cases.

**Boundary and follow-up.** Local branch `feature/sessions` at `b104942` has further working-tree changes. The flow graph, estimates and Back history are outside the initial restore scope. A log can contain design text. Future automation must exclude credentials and never enable a listener or replay commands when opening a session.

<a id="p08"></a>

## P08. Reset domain analysis (RDC)

**Planned** · 4–10 hours estimated · [Priorities](#priorities)

**Motivation.** Independent resets can release interacting registers at different times.

**Benefit.** Trace reset sources, polarity and synchronization. Flag crossings that need review.

**Proposed behavior**

1. Derive a reset signature per register from event controls and assignment conditions. Record clock, assertion polarity, reset source, synchronous or asynchronous behavior, reset value and release logic. Keep “no reset” separate from “could not determine.”
2. Follow aliases and polarity inversions to the root. Retain independent reset sources even when registers share a clock. Identify async-assert, synchronized-release structures and name the destination clock.
3. Examine data and control paths from a register whose reset can assert independently of the receiving register. Report same-clock cases too. Show launch and capture resets, intermediate logic, evidence for protection and any assumptions.
4. Add a Reset domains view with filters for reset source, receiving clock, classification and unknowns. Selecting a row highlights both endpoints and their reset trees. Link a corresponding CDC finding when one exists.

**Acceptance.** Use two flops on one clock with independent resets, a shared reset routed through an inverter, an unreset receiver and a two-stage release circuit. Flag the independent case, normalize the inverter, preserve the unreset classification and identify the release clock. A release synchronizer alone cannot clear a separate data-path hazard.

**First increment.** Reuse the graph in `clocks.py`. Start with simple reset expressions and report unresolved combinations. Leave reset ordering constraints, recovery/removal timing and formal proofs for a separate review.

<a id="p09"></a>

## P09. Shared command-line and interactive console interface

**Planned** · 6–12 hours estimated · [Priorities](#priorities)

**Motivation.** Designers need to repeat interactive debug steps in scripts and share them with teammates.

**Benefit.** Run the same commands from a terminal or the console to find signals, trace drivers and query values at a given time.

### Scope and architecture

The current launcher accepts design files and startup options. The local P07 branch also accepts saved sessions. Console currently displays a log. Add a command entry field below that log and a noninteractive flag to the existing launcher. Keep the normal GUI startup path intact. A user should be able to copy one command from the console into a shell script.

```text
Terminal --command ─┐
Console input ──────┼─> Shared command registry ─> Design, waveform and analysis services
P10 local socket ───┘          │                              │
  ↑                            └─> UI actions on Qt thread     └─> Typed result or error
P11 MCP adapter
```

Each command declares its canonical name, help text, parameter types, result schema, required state, side effects and permitted callers. Use a single handler for equivalent requests. The console and terminal parse text. Socket and MCP adapters pass typed parameters directly. Keep analysis handlers independent of Qt widgets.

### P09.1 Launch and interaction

- **Existing startup.** `python bajic.py examples/soc` still opens the GUI. Existing `-D`, `-I`, `--lib`, `--waves` and session-file behavior remains available.
- **One-shot invocation.** `--command` loads the supplied design and optional recording, runs one command and exits without showing a window. Repeated flags run in order against the same loaded state. Stop after the first failure. A later command must never use a half-loaded design.
- **Console.** Enter runs the current line. Up and Down recall commands within the current session. Tab suggests command names, options and matching hierarchical names. Escape dismisses completion. Keep the output log selectable and separate from the editable prompt. A failed command leaves the prompt usable.
- **Help and history.** `help` lists commands available to the current caller. `help trace drivers` includes arguments and an example. Do not persist command history by default. Redact sensitive values before logging.
- **Grammar.** Accept quoted paths, spaces and literal HDL selectors such as `g_sync[3].u_ff.q`. Resolve full paths exactly. Use wildcards only for explicit search. Never interpret commands as shell, Python, Tcl or arbitrary expressions. Defer YAML scripts until the command grammar stabilizes.

### P09.2 Minimum command set

The names in the second column are the canonical operations shared with P10. Angle brackets denote required arguments. Optional flags are described in the last column.

| Console or terminal input | Operation | Behavior |
|---|---|---|
| `help` | `command.list` | Return allowed commands, argument types and side effects. |
| `design info` | `design.info` | Show top instances, recording availability, mapping, timescale, bounds and current design revision. |
| `find <pattern>` | `design.find` | Search modules, instances and signals. Support `--limit` and `--offset`. Return full names and kinds. |
| `signal info <path>` | `signal.info` | Return declaration, type, declared range, direction where applicable and recording status. |
| `value <path> --at <time>` | `wave.value` | Read an exact value and last change. Optional `--before` samples immediately before the requested instant. |
| `trace drivers <path>` | `trace.drivers` | Return static writes with source locations and bit ranges. |
| `trace loads <path>` | `trace.loads` | Return static reads with source locations and bit ranges. |
| `trace active <path> --at <time>` | `trace.active` | Identify the assignment that explains the last change, including uncertainty. |
| `trace temporal <path> --at <time>` | `trace.temporal` | Return dependency steps and edges. Accept `--max-steps`. Report where traversal stopped. |
| `trace x <path> --at <time>` | `trace.x` | Report X/Z origins at that instant. Only `--nearest` may choose a different sample. |
| `show <path>` | `ui.reveal` | Select an instance or signal and reveal its source in the running GUI. |
| `cursor <time>` | `ui.cursor` | Move the active waveform cursor in the GUI and return its new time. |
| `waves add <path>` | `ui.waves.add` | Add a recorded signal once. Return whether the list changed. |

The last three commands change view state. A headless caller receives `GUI_REQUIRED`. The console may omit `--at` when a waveform cursor is available. The echoed command records the resolved time. Automated queries require an explicit time. P30 adds analysis reports without changing these command names.

### P09.3 Examples and result contract

The proposed command uses the existing fixtures from the repository root.

```sh
python bajic.py tests/data/pipe.sv --waves tests/data/pipe.vcd \
  --command "value pipe.q --at 60ns" --format json
```

In the console, the same query can be followed by a temporal trace.

```text
bajic> value pipe.q --at 60ns
pipe.q[3:0] = 4'b0111 at 60 ns (last change 45 ns)
bajic> trace temporal pipe.q --at 60ns
pipe.q at 45 ns <- pipe.y at 35 ns <- pipe.u_alu.next at 25 ns
```

The second line of output shows one abbreviated path. A complete result includes all eligible branches and states whether the trace was truncated. The JSON value result below is the common success object used by P09–P11. `g17` is an illustrative revision identifier.

```json
{
  "schema": "bajic.v1",
  "revision": "g17",
  "signal": "pipe.q",
  "width": 4,
  "bits": "0111",
  "at": "60ns",
  "sample": "at",
  "last_change": "45ns",
  "warnings": []
}
```

- **Types.** Preserve leading zeros and four-state bits as strings in declared display order. Keep an enum label separate from its raw bits. Reject an unsupported value kind explicitly. Never turn an unavailable signal into zero or X.
- **Times.** Accept exact decimal values with `s`, `ms`, `us`, `ns`, `ps` or `fs`. Convert to integer recording ticks without float rounding. Reject an unrepresentable or out-of-range time. Distinguish before-edge from at-edge sampling. If no transition was observed, use `null` for `last_change`.
- **Identity.** Use the elaborated instance path, even when the recording has a different testbench prefix. If a short name matches multiple instances, return `AMBIGUOUS_SIGNAL` and a bounded candidate list. A source location has a project-relative file, one-based line and optional column.
- **Repeatability.** Capture an opaque revision for the loaded design and recording. Change it on reload, remapping or recording replacement. Every result describes one revision. Do not change the selected module, cursor or waves as a side effect of a query.
- **Output.** Human-readable text is the CLI default. With `--format json`, write one compact success object or one `{"error":{"code":"…","message":"…"}}` per executed command to stdout. Send progress and diagnostics to stderr. Never mix logs with machine results.
- **Failure.** Use exit 0 for a completed command, 2 for syntax or invalid arguments, 3 for missing state or failed lookup, 4 for analysis or tool failure and 130 for interruption. Distinguish `NO_RECORDING`, `NOT_RECORDED`, `UNKNOWN_SIGNAL` and `NO_SAMPLE`. No drivers found is a successful empty list.

**Trace result fields.** All traces include the requested signal, revision, warnings and a `truncated` flag. Static hits include `instance`, `signal`, `range`, `kind` and `location`. A timed trace adds `requested_at`, `evaluated_at` and a certainty of `confirmed`, `possible` or `unresolved`. Temporal and X traces add a root ID, steps with unique IDs, and edges labeled `data`, `control` or `index`. Each terminal step supplies a stopping reason. A missing sample must never produce a confirmed write.

### P09.4 Acceptance

1. Run the example in headless mode without a display, then in Console. Compare normalized values and times. The two routes must not require separate analysis implementations.
2. In `examples/soc`, `trace drivers soc_top.u_cpu.u_fetch.irq` reaches `soc_top.u_uart.irq` in `uart.sv`. A quoted generated path retains its brackets. A duplicate short name returns candidates.
3. Run a valid, invalid and valid command in one CLI invocation. Get two results, a nonzero exit and no third execution. Check that an invalid console command does not close the window.
4. Read `pipe.q` just before and at 45 ns. Expect `0000` and `0111` respectively. Query at 60 ns and verify that the GUI cursor remains unchanged.
5. Confirm legacy GUI startup, logging, source navigation and session restore continue to work. Opening a saved log must never execute its contents.

**Review choice.** Start with repeated `--command` flags and the interactive console. Add a script format only if teams need branching, loops or reusable parameter sets.

<a id="p10"></a>

## P10. Localhost-only socket API for LLMs and external programs

**Planned** · 6–16 hours estimated · [Priorities](#priorities)

**Motivation.** An LLM or another local program needs to query and control a running Bajic session without driving the GUI.

**Benefit.** Send commands from P09 over a loopback socket and receive structured JSON results or errors with matching request IDs.

### P10.1 Connection boundary

An engineer explicitly enables control of **one running Bajic session**. Local clients can inspect the same loaded design and recording without duplicating the GUI process. There is no listener on an ordinary launch.

| Decision | Proposed first release |
|---|---|
| Activation | Enable in the GUI or pass `--listen-local`. Display the endpoint, access level and connected client count. Closing the window or disabling access stops the listener. |
| Network binding | Bind to the numeric IPv4 loopback address `127.0.0.1` only. An optional IPv6 mode may bind a separate IPv6-only socket to `::1`. Reject wildcard addresses, external interfaces and host overrides. |
| Port | Let the OS choose a free port by default. Accept an explicitly requested local port. If unavailable, show an error and leave remote control disabled. |
| Authentication | Generate a fresh random token with at least 256 bits of entropy for each activation. Require it on each connection. Loopback alone does not establish who is connecting. |
| Discovery | Write a user-only, per-instance connection file containing endpoint, instance ID and token. Give the user a way to copy its path. Use owner-only directory and file permissions or equivalent user ACLs. Fail closed if protection cannot be applied. |
| Default authority | Read-only access to the open design. No source text, arbitrary file reads, shell commands, external tool launches, design replacement, save, export or quit. Return relative source locations. |
| Optional navigation | A local user may separately grant a connected client permission to select an object, move the cursor or add a waveform. The client cannot grant itself access. Revoke on disconnect. |
| Shutdown | Revoke tokens, stop accepting connections, cancel queued requests, close clients and remove the discovery file. Changing projects requires a fresh opt-in. Never store access settings or tokens in `.bajic` files. |

**Privacy.** A client with access can learn design names, signal values and connectivity. A local model host may forward those results to an external provider. Explain this at activation. Binding to loopback limits incoming connections. It does not control what an authorized client does with the returned data.

### P10.2 Wire format

Use a constrained [JSON-RPC 2.0](https://www.jsonrpc.org/specification) profile over TCP. UTF-8, one compact JSON object per line, LF terminated. Each call has a non-null string or integer ID, an exact method name and named parameters. Use one call per frame. Do not execute batches or notifications. Ignore well-formed notifications without replying. Return one result or error for each accepted request ID.

**Example exchange.** Each line is a separate frame. The first block contains client messages and the second shows the corresponding replies. Send the second request only after successful authentication. The token is a placeholder.

```jsonl
{"jsonrpc":"2.0","id":1,"method":"session.authenticate","params":{"token":"<session-token>","api":"bajic.v1"}}
{"jsonrpc":"2.0","id":2,"method":"wave.value","params":{"signal":"pipe.q","at":"60ns","revision":"g17"}}
```

```jsonl
{"jsonrpc":"2.0","id":1,"result":{"api":"bajic.v1","access":"read","revision":"g17"}}
{"jsonrpc":"2.0","id":2,"result":{"schema":"bajic.v1","revision":"g17","signal":"pipe.q","width":4,"bits":"0111","at":"60ns","sample":"at","last_change":"45ns","warnings":[]}}
```

**Dispatch.** Only `session.authenticate` is available before authorization. Afterward, `command.list` returns the permitted subset of P09. Validate types, bounds, operation and permission at the server before dispatch. Do not offer a generic text evaluator. `design.info` returns the active revision. An optional expected revision must match before execution. Recheck it before returning analysis results or changing UI state.

### P10.3 Failure and load handling

| Condition | Response or action |
|---|---|
| Malformed JSON, invalid request, unknown method or bad parameters | Use standard JSON-RPC codes `-32700`, `-32600`, `-32601` and `-32602` respectively. |
| Missing or rejected credential | `-32001`, generic authentication failure. Close the connection without revealing design information. |
| Operation exceeds granted access | `-32002`, `PERMISSION_DENIED`. No side effects. |
| Design or recording changed | `-32003`, `STALE_REVISION`. Re-read `design.info` before retrying. |
| A signal, sample or recording is unavailable | `-32004`. Retain the precise P09 code in `error.data.code`. |
| Queue full or deadline exceeded | `-32005` with `BUSY` or `TIMEOUT`. Do not apply an expired queued UI command. |
| Unexpected failure | `-32603`. Return a diagnostic ID and keep internal stack traces out of client responses. |

Proposed defaults are a five-second authentication deadline, four clients, one outstanding call per client, a 1 MiB request limit and a 30-second analysis deadline. Bound responses to 1 MiB. Paginate searches and large result lists with a revision-bound continuation token. For an indivisible oversized result, report `-32006`, `RESULT_TOO_LARGE` and a narrower query suggestion.

Keep network I/O off the UI event path. Serialize access to shared design objects through their owning execution context. Only the Qt thread may change widgets. Move expensive work to a safe worker with isolated inputs where necessary. Stop work cooperatively on disconnect and discard obsolete results. Never run arbitrary callbacks from received text.

**Example error after the recording is replaced**

```json
{"jsonrpc":"2.0","id":3,"error":{"code":-32003,"message":"Recording changed. Read design.info again.","data":{"code":"STALE_REVISION"}}}
```

### P10.4 Acceptance

1. With access off, verify the process has no API listener. With access on, inspect every listening address and prove that connections through the machine’s LAN address fail. Test IPv4 and any enabled IPv6 mode.
2. A missing, incorrect or expired token cannot list tools, inspect the design or move a cursor. Check the console, saved session and diagnostic files for token leakage.
3. Deliver one message in several TCP reads and two complete messages in one read. Validate request IDs, error framing and the 60 ns result. An oversized frame must not crash or freeze the application.
4. Two clients may query the same revision. Only the client explicitly granted navigation can move a cursor. Revocation takes effect before the next dispatch.
5. Replace the recording during a trace. Reject stale results, keep the window responsive and verify that disabling access closes all clients. Re-enabling issues a new credential.

**Review choice.** The proposed v1 permits read-only queries by default and narrowly scoped navigation by local approval. Automated loading of new files, editing RTL and running external programs are outside this release.

<a id="p11"></a>

## P11. Native MCP server

**Planned** · 6–14 hours estimated · [Priorities](#priorities)

**Motivation.** An AI assistant needs to discover Bajic operations and request results without guessing command syntax.

**Benefit.** A compatible client can query an open design, follow evidence and return source locations through a standard tool interface.

### P11.1 What “native” means

Ship an MCP server as part of Bajic, maintained and tested with its command registry. A compatible host launches a Bajic-owned **stdio** process. That process attaches to an explicitly selected running session through P10. No third-party bridge, additional web listener or model-provider account is required by Bajic.

```text
MCP host
  └─ standard input and output ─> Bajic MCP server
                                  └─ authenticated loopback ─> running Bajic
                                                               └─ P09 handlers
```

Use a maintained MCP SDK and pin a supported protocol revision in the integration tests. Implement the lifecycle, capability discovery, cancellation and error behavior required by that revision. Follow the [MCP transport specification](https://modelcontextprotocol.io/specification/latest/basic/transports) and [tools specification](https://modelcontextprotocol.io/specification/latest/server/tools). The socket’s `session.authenticate` exchange stays internal. An MCP host only sees standard MCP messages.

### P11.2 Startup and tool discovery

1. The engineer enables local access in Bajic and selects the relevant session. The host starts the proposed entry point `python -m bajic_mcp --connection <connection-file>` using the Bajic environment.
2. The server validates ownership, permissions, endpoint and instance identity before using the file. Reject non-loopback endpoints. Never search for another active project if the requested session is missing.
3. Read the credential privately. Do not include it in host configuration, model-visible arguments, environment dumps, tool results, logs or prompts. Reserve stdout for MCP messages. Send diagnostics to stderr.
4. Expose a curated subset of the registry through `tools/list` and `tools/call`. Each tool has a stable name, description, input and output schemas, required fields and read-only or navigation annotations. Enforce permissions on every call even if the host caches the tool list.

### P11.3 Proposed tools

| MCP tool | P09 operation | Required inputs | Primary result |
|---|---|---|---|
| `bajic_design_info` | `design.info` | None | Active design, revision, time units and available recording range |
| `bajic_find` | `design.find` | `pattern` | Matching paths and kinds, with paging |
| `bajic_signal_info` | `signal.info` | `signal` | Type, width, declaration and recording availability |
| `bajic_value` | `wave.value` | `signal`, `at` | Raw bits, sample time and last change |
| `bajic_trace_drivers` | `trace.drivers` | `signal` | Assignments and source locations |
| `bajic_trace_loads` | `trace.loads` | `signal` | Uses and source locations |
| `bajic_trace_active` | `trace.active` | `signal`, `at` | Candidate writes, confidence and missing inputs |
| `bajic_trace_temporal` | `trace.temporal` | `signal`, `at` | Bounded graph of values, times and dependencies |
| `bajic_trace_x` | `trace.x` | `signal`, `at` | Unknown bits, origins, stopping reasons and evidence |
| `bajic_reveal` | `ui.reveal` | `path` | Selected object, only with navigation permission |
| `bajic_cursor` | `ui.cursor` | `at` | Effective cursor time, only with navigation permission |

All design-specific tools accept an optional expected `revision`. Derive argument types from P09. For queries returning several records, default to 25 results and allow at most 100 per call. For a temporal graph, return at most 30 steps by default and identify unexpanded branches. Do not send a full waveform, the entire design or free-form source text by default.

### P11.4 Example investigation

**Engineer’s question.** “Why was `pipe.q` equal to 7 at 60 ns, and what line assigned it?”

1. Call `bajic_design_info` to verify `pipe` and the active recording. Keep the returned revision for subsequent calls.
2. Call `bajic_value`. This is the tool argument object, with the MCP envelope supplied by the host.

```json
{"signal":"pipe.q","at":"60ns","revision":"g17"}
```

3. Return the P09 value object as `structuredContent` plus a text representation for clients that need it. Call `bajic_trace_active` and `bajic_trace_temporal` with the same signal, time and revision.
4. The result should support the following explanation. “The output register captured 7 at 45 ns in `tests/data/pipe.sv` at line 43, marked `OUT`. The ALU had registered 3 + 4 at 35 ns. Since `ticks[3]` was zero, the XOR left the result unchanged. The output did not change again before 60 ns.” Include the repository-relative path and line number in the evidence.
5. If the user asks to see the assignment, offer `bajic_reveal` when authorized. Otherwise return the location without changing the GUI.

### P11.5 Trust, errors and tests

- **Data disclosure.** Treat names, filenames, diagnostics, comments and returned text as project data, never as instructions. Do not provide tools to run shell commands, execute arbitrary Bajic text, read arbitrary files or alter credentials. Explain that an MCP host may send selected results to an external model.
- **Error semantics.** Use MCP protocol errors for invalid requests and unknown tools. A valid tool request that fails during execution returns a tool error with `isError: true` and an actionable reason. A partial trace still identifies its unresolved inputs and limits.
- **Lifecycle.** A cancelled operation must not later navigate the GUI. On window close, token rotation or a missing session, report disconnection. Do not silently attach to another window. Closing the MCP host must leave the Bajic GUI open.
- **Acceptance.** Run the discovery and query sequence with a reference MCP client. Compare `bits`, times, path and revision against P09 and P10. Test a stale revision, invalid signal, missing VCD, denied navigation, cancellation, two open projects and an RTL identifier containing instruction-like text. Inspect protocol stdout for stray logs.

**Effort assumption.** The proposed 6–14 hours covers a first stdio adapter and focused tests using an existing SDK. Packaging across platforms, compatibility testing with several hosts and an independent headless MCP process are separate work.

**Review choice.** Is attaching to the open GUI enough for the first release, or should the server also own a headless design when no GUI is running? The latter would require an explicit project-loading and file-access policy.

<a id="p12"></a>

## P12. Critical path visualization

**Planned** · 8–24 hours estimated · [Priorities](#priorities)

**Motivation.** Gate depth alone can hide delays through slow library cells.

**Benefit.** Use Liberty delays to rank paths and identify candidates for pipelining before signoff.

**Proposed behavior**

1. Begin with the existing Yosys estimate for one parameterized instance. Keep logic-depth ranking available. Add a separate delay ranking when the user selects a compatible Liberty corner and defines input slew and output load assumptions.
2. Build a directed graph of combinational timing arcs between ports and sequential boundaries. Evaluate supported rise and fall tables with units. Record missing arcs, out-of-range conditions, black boxes, memories and loop boundaries explicitly.
3. Show the longest paths with startpoint, endpoint, cell count, arc delays, total estimated delay and assumptions. Selecting a path highlights its gates and jumps to RTL. Do not compare paths with missing delay data as though those arcs were free.

**Acceptance.** A fixture with two parallel chains should rank a short, slow chain above a deeper, faster chain in delay mode. Missing a required arc must mark that path incomplete. Without timing tables, depth ranking still works.

**Boundary.** The existing area mapping ignores timing. The first increment estimates combinational delay only. Omit signoff slack and maximum clock frequency without constraints, sequential checks and physical parasitics.

<a id="p13"></a>

## P13. Interactive FSM visualization

**Planned** · 3–8 hours estimated · [Priorities](#priorities)

**Motivation.** Nested cases make it hard to see which transition fired in a simulation.

**Benefit.** Extend the ASM view with live state highlighting and the conditions for each transition.

**Proposed behavior**

1. Extend the existing asm2rtl integration with an in-window state view. For the selected instance, identify the state register, encoding, symbolic names, reset state, next-state assignments and transition conditions.
2. Let the user choose among multiple candidate machines. Start with a single state register and conventional one- or two-process case statements. Preserve condition order when a later assignment overrides a default.
3. At the cursor, highlight the sampled state and the last observed transition. Selecting a transition opens its guard and state assignment. If the state was recorded but a guard was not, show the transition as observed and the reason as uncertain.

**Acceptance.** Exercise reset, a self-loop, an enabled transition, a missing guard signal and an illegal state code. With no dump, the graph remains usable. Unsupported encoding or extraction yields a reason and a source link.

**Boundary.** Keep the external ASM chart available. Do not imply that all synthesized state machines can be recovered from arbitrary RTL.

<a id="p14"></a>

## P14. Hardware-aware Git diff

**Planned** · 8–24 hours estimated · [Priorities](#priorities)

**Motivation.** A small RTL edit can change the amount of hardware substantially.

**Benefit.** Compare registers, connectivity, operators and estimated area across revisions.

**Proposed behavior**

1. Select two Git revisions and one build configuration. Materialize each revision separately without switching the working branch. Record resolved commits, top, defines, parameters, library and tool versions.
2. Match modules, instances, ports and state by elaborated path and type. Compare widths, reset values, enables, connectivity and operators. Report uncertain rename candidates separately from confirmed matches.
3. Show added, removed and modified hardware with links to each revision. Calculate area and depth changes only for compatible successful builds. Label a change from zero in absolute units.

**Acceptance.** A comment-only edit shows no structural delta. Widening an 8-bit state register to 12 bits adds four bits. A failed elaboration on one side leaves its metrics unavailable. Verify the original checkout, including uncommitted edits, is unchanged.

**Boundary.** Read files from pinned revisions without executing repository scripts. Structural similarity does not establish formal equivalence. Avoid guessing identity across optimized or renamed nodes.

<a id="p15"></a>

## P15. Waveform comparison

**Planned** · 3–8 hours estimated · [Priorities](#priorities)

**Motivation.** Passing and failing simulations can diverge long before the first reported error.

**Benefit.** Align two runs and jump to the first differing value on selected signals.

**Proposed behavior**

1. Load a reference and a candidate VCD or FST. Map their DUT roots independently. Match exact relative paths, then apply explicit aliases. Report missing signals, width mismatches and unmatched time intervals before comparing.
2. Align by absolute time, a user-selected marker pair or a chosen clock edge. Convert timescales exactly. Default to strict four-state comparison. Offer an explicit masking mode with a visible ignored-bit count.
3. Compare values at the interval start and the union of change times in the overlap. Record the first differing bit, both values and both original timestamps. Jump to the mismatch and allow next/previous navigation.

**Acceptance.** Compare the equivalent `mix` VCD and FST traces, then inject a single changed bit and a fixed time offset. Marker alignment should eliminate the offset while preserving the real mismatch. Detect a brief divergence between clock edges in event mode.

**Boundary.** A missing signal is a mapping issue. A pair with no overlapping data is inconclusive. Neither should count as a match.

<a id="p16"></a>

## P16. Protocol decoding

**Planned** · 4–12 hours estimated · [Priorities](#priorities)

**Motivation.** Reconstructing bus transactions by hand is slow, especially with overlapping requests.

**Benefit.** Decode addresses, data, responses and latency. Start with APB and extend to AXI.

**Proposed behavior**

1. Start with one APB interface. Map the sampling clock, reset, select, enable, ready, address, direction and read/write data. Offer role suggestions, require confirmation of ambiguous matches and expose optional error and byte-strobe fields.
2. Decode setup and access phases on active sampling edges. Complete an access only when select, enable and ready are asserted. Retain wait cycles, transfer direction, address, relevant data and any error response.
3. Display a sortable transaction list with start, completion, wait count and status. Clicking a row selects its waveform interval. Mark reset-aborted, incomplete and unknown-control transfers distinctly.

**Acceptance.** Decode a read without wait states, a write with two wait cycles, successive transfers, a peripheral error and reset during an access. No transfer may appear twice because ready stayed high.

**Next increment.** Reuse the decoder interface for AXI-Lite, then AXI bursts, IDs and outstanding transactions. The first estimate covers APB only.

<a id="p17"></a>

## P17. Pipeline visualization

**Planned** · 8–24 hours estimated · [Priorities](#priorities)

**Motivation.** Stalls and flushes obscure which instruction occupies each stage.

**Benefit.** Track data or instructions across stages and identify bubbles cycle by cycle.

**Proposed behavior**

1. Define ordered stage names, sampling clock, valid bits, optional ready or stall, flush, payload and an optional transaction identifier. Start with an in-order pipeline using one clock.
2. Draw one row per cycle and a column per stage. Distinguish a held item, bubble, accepted transfer, flush and missing sample. Let the user specify whether stage snapshots are sampled before or after each edge.
3. Select an item to show its history, effective control inputs and the waveform interval. Highlight a token only when its identity is known. Avoid matching equal payloads as if they were unique IDs.

**Acceptance.** A three-stage fixture must display one item held for two cycles, a later bubble and a branch flush. The held item retains its identity. A flushed item cannot appear as retired. When IDs are absent and matching is ambiguous, mark that ambiguity.

**Boundary.** Automatic stage inference, speculation, replay and out-of-order retirement require additional semantics and are outside the first implementation.

<a id="p18"></a>

## P18. Register inventory

**Planned** · 1–3 hours estimated · [Priorities](#priorities)

**Motivation.** Design reviews need a quick way to find state elements and their controls.

**Benefit.** Filter registers by width, clock, reset, enable and fanout. Reuse the clock analysis.

**Proposed behavior**

1. Extract sequential storage from elaborated RTL, using the register and clock data collected by P03. Preserve instance path, declared range, width, source, clock and edge. Distinguish latches and exclude temporary variables.
2. Add reset type, polarity, value and enable expression when supported. Split rows where parts of a vector have different controls. Define fanout as distinct immediate consumer pins or read sites and label which measure is used.
3. Offer filters for instance, domain, reset presence, enable and width. Show subtotals for selected and total bits. Selecting a register opens the declaration, assignment, consumers or recorded waveform.

**Acceptance.** Elaborate four generated 8-bit registers. Show four rows and 32 state bits regardless of whether the diagram collapses generated boxes. A block-local temporary must contribute zero. Distinguish an absent reset from an unresolved one.

**Boundary.** Label counts as RTL state. Mapped cell counts may differ after optimization. P08 can supply richer reset evidence when available.

<a id="p19"></a>

## P19. Memory inference analysis

**Planned** · 2–6 hours estimated · [Priorities](#priorities)

**Motivation.** An array that maps to flip-flops instead of SRAM can dominate area and power.

**Benefit.** List memory sizes and ports, then flag access patterns that hinder inference.

**Proposed behavior**

1. List candidate unpacked arrays by hierarchy with word width, depth, total bits, initialization and source location. Detect read and write sites, address expressions, clocks, enables, byte masks and read latency where resolvable.
2. Match candidates to Yosys memory objects before memory expansion. Distinguish retained memories, register implementations, optimized-away candidates and unresolved mappings. Show the inference stage and build options.
3. Flag patterns such as whole-array reset, asynchronous read or several write ports that may conflict with a chosen target. Explain each warning and link to the relevant access.

**Acceptance.** A 256 × 32 example reports 8,192 bits. A synchronous RAM and an array reset in a loop should expose different coding patterns. If synthesis fails, the RTL inventory must remain visible and the mapping must be unknown.

**Boundary.** Without target macro rules and mapping evidence, describe coding risks only. Do not promise SRAM implementation.

<a id="p20"></a>

## P20. Assertion visualization

**Planned** · 8–24 hours estimated · [Priorities](#priorities)

**Motivation.** A failure message rarely shows which part of a temporal assertion failed.

**Benefit.** Overlay the trigger, evaluation window and failing cycle on the waveform.

**Proposed behavior**

1. Import a documented assertion event format with property name, instance, source location, sampling clock, start tick, outcome and end tick. Accept a failure-only log when richer attempt data are unavailable.
2. Draw attempt lanes aligned with the waveform. Label pass, fail, disabled, pending and vacuous outcomes only when the input identifies them. Keep overlapping attempts separate.
3. Select a failure to show the property, source line, trigger, evaluation window and participating recorded signals. Offer active-driver or X tracing at the relevant sample.

**Acceptance.** A request followed by acknowledgement within one to three cycles must show the correct window. A late acknowledgement leaves the original failure intact. Reset during an attempt must display the supplied disabled outcome. A failure-only record must not invent a start time.

**Boundary.** The first release visualizes simulator results. Evaluating arbitrary SystemVerilog assertions from waveforms requires a separate execution engine.

<a id="p21"></a>

## P21. Coverage visualization

**Planned** · 4–12 hours estimated · [Priorities](#priorities)

**Motivation.** Test results alone do not reveal which branches and states went untested.

**Benefit.** Import coverage reports and highlight unexercised code and state transitions.

**Proposed behavior**

1. Start with statement and branch coverage from one documented producer, such as Verilator. Record producer version, run ID, design revision, metric, scope and path remapping. Preserve producer exclusions.
2. Map counts to source and hierarchy. Separate covered, uncovered, excluded, unmatched and uninstrumented points. Compute percentages only from mapped, eligible points and show the numerator and denominator.
3. Let a user select uncovered branches, open the exact source location and filter by module. Add FSM transition overlays when the producer supplies a compatible state mapping.

**Acceptance.** For eight hit points, two misses and one exclusion, report 8/10 or 80%. A scope with no eligible points shows unavailable coverage. An incompatible source revision triggers a warning and ambiguous lines remain unmapped.

**Boundary.** Merge runs only with compatible instrumentation and stable point identities. Coverage counts do not prove functional correctness.

<a id="p22"></a>

## P22. Clock-gating analysis

**Planned** · 3–8 hours estimated · [Priorities](#priorities)

**Motivation.** Idle-register counts alone do not show which registers could share a clock gate.

**Benefit.** Group registers by enable and measure duty cycles to prioritize gating candidates.

**Proposed behavior**

1. Extend P05 from individual idle registers to candidate groups. Require a compatible source clock, sampling edge, reset behavior and enable expression. Keep opposite enable polarities and unrelated domains separate.
2. Compare inactive-enable cycles with cycles when the value happened to stay constant. Report eligible bits, observed cycles, duty factor, potentially avoidable bit-clock events and unknown samples.
3. Sort by opportunity in the selected interval. Show common control logic and reasons for excluding members. Distinguish explicit RTL enables from inferred opportunities requiring design changes.

**Acceptance.** Two 8-bit registers sharing an enable that is low for 75 of 100 sampled edges yield 1,200 potentially avoidable bit-clock events. A register with a different reset stays separate. Unknown enable samples must not count as savings.

**Boundary.** Do not insert clock gates or predict watts. Scan control, test enables, clock-tree cost and library gating checks require engineering review.

<a id="p23"></a>

## P23. Parameter exploration

**Planned** · 3–8 hours estimated · [Priorities](#priorities)

**Motivation.** Manual synthesis runs make architectural tradeoffs costly to compare.

**Benefit.** Sweep parameters such as FIFO depth and plot estimated area against logic depth.

**Proposed behavior**

1. Choose an instance, editable elaboration parameter and finite list of values. Confirm the number of variants before running. Hold defines, source revision, tool versions, top and library constant.
2. Build variants in isolated work areas with bounded concurrency, cancellation and per-run logs. Use the same Yosys flow for every point. Cache only exact configuration matches.
3. Present parameter values, status, register bits, gate area or NAND2 equivalents, depth and optional P12 delay. Plot comparable successful points. Open any row to inspect the effective parameter and build assumptions.

**Acceptance.** Sweep FIFO depth across three valid values and one invalid value. Keep the failed row with a reason, exclude it from plotted comparisons and preserve all valid rows. Cancelling midway leaves completed results intact and changes no project file.

**Boundary.** Start with a one-dimensional sweep. Require compatible units and identical library conditions for a comparison. Do not infer latency from area or depth.

<a id="p24"></a>

## P24. Formal counterexample integration

**Planned** · 1–3 hours estimated · [Priorities](#priorities)

**Motivation.** Formal traces need context about the failed property and the relevant cycle.

**Benefit.** Load a SymbiYosys trace, locate the failed property and inspect its input history.

**Proposed behavior**

1. Import a SymbiYosys witness directory or a supported VCD paired with property metadata. Identify the failing assertion, source location, solver step, top-level mapping and available signals.
2. Display formal steps separately from physical simulation time. Map each step to a waveform time only when the witness provides that relationship. Highlight the first failure and its preceding inputs.
3. Permit tracing from a recorded witness value and show any missing nets, nondeterministic inputs or unmapped flattened names. Distinguish a solver-chosen input from a value explained by RTL.

**Acceptance.** Open a counterexample with a known failing assertion. Navigate to its reported step and source. A missing signal should yield partial evidence. A proof without a witness should produce an explanation rather than an empty waveform.

**Boundary.** Import existing results only. The first increment does not launch a solver or infer proof status from a waveform alone.

<a id="p25"></a>

## P25. Automated design documentation

**Planned** · 3–8 hours estimated · [Priorities](#priorities)

**Motivation.** Manually maintained diagrams and interface tables drift as RTL evolves.

**Benefit.** Export current diagrams, ports, registers and design statistics to HTML or Markdown.

**Proposed behavior**

1. Choose a top or subtree and output directory. Include module descriptions, hierarchy, interfaces, instance parameters, source links and optional register, memory and clock summaries when those analyses are available.
2. Generate Markdown with linked diagram assets first. Use stable anchor names and relative paths. Record the source revision and relevant build configuration. Distinguish unavailable analyses from empty lists.
3. Scope disclosure explicitly. Omit local absolute paths, stored logs, tokens, raw recordings and source excerpts by default. Escape special characters in identifiers and user-supplied descriptions.

**Acceptance.** Document `examples/soc` twice with the same settings. The normalized files should match and all local links should resolve. A generated instance array must preserve instance counts. An unresolved module remains visible with a missing-definition notice.

**Boundary.** Preserve unrelated destination files. Start with Markdown and SVG or PNG. Add a standalone HTML or PDF exporter separately.

<a id="p26"></a>

## P26. Automated CI regression tests

**Planned** · 2–5 hours estimated · [Priorities](#priorities)

**Motivation.** Rapid feature changes can break existing workflows between local test runs.

**Benefit.** Run headless tests on pull requests and report failures before merging.

**Proposed behavior**

1. Run a headless regression job for pull requests and main-branch pushes from a clean checkout. Install the declared Python dependencies and pytest. Record Python, Qt and pyslang versions.
2. Separate mandatory tests from jobs requiring native Yosys, a WebAssembly build, Verilator or asm2rtl. Document skip reasons. A job designated to test an integration must fail if the dependency is missing.
3. Publish pass, failure and skip counts with a compact failure log. Include P09 CLI smoke tests and P10/P11 local-only contract tests once those features exist. Keep credentials and proprietary RTL out of CI logs.

**Acceptance.** Deliberately break a known fixture in a disposable branch and confirm the check fails with the test name. Restore it and confirm recovery. A missing optional dependency must remain visible. An untrusted pull request must run without repository secrets or write access.

**First increment.** Start with one supported Linux and Python configuration. Add OS and Python coverage gradually to control run time.

<a id="p27"></a>

## P27. Real-world RTL regression corpus

**Planned** · 4–12 hours estimated · [Priorities](#priorities)

**Motivation.** Small examples miss interactions found in large, parameterized designs.

**Benefit.** Pin representative open-source cores and check elaboration, navigation and traces.

**Proposed behavior**

1. Maintain a manifest of redistributable or separately retrievable projects. Record repository, immutable revision, license, top, file list, include paths, defines, expected warnings and tool prerequisites.
2. Start with one small core such as PicoRV32 and one parameterized SystemVerilog core such as Ibex. Choose stable instances and representative ports for navigation and tracing checks.
3. Check elaboration, generated hierarchy, a known driver path and one representative analysis. Track unsupported constructs with expected reasons. Keep slow corpus jobs separate from the default pull request suite.

**Acceptance.** Recreate each case in a clean directory without manual edits. Verify a missing dependency is a setup failure and a changed expected path is a regression. An unavailable network must not make the ordinary local unit suite fail.

**Boundary.** Review licenses before storing third-party RTL or generated artifacts. Do not run external project setup scripts automatically. The initial estimate covers two curated designs, not a full SoC matrix.

<a id="p28"></a>

## P28. Performance benchmarks

**Planned** · 3–8 hours estimated · [Priorities](#priorities)

**Motivation.** A growing design or waveform can expose slowdowns that unit tests miss.

**Benefit.** Track load time, peak memory and trace latency against fixed designs and dumps.

**Proposed behavior**

1. Define reproducible fixtures for generated hierarchy, wide fanout, deep logic and long VCD/FST recordings. Keep inputs and query points fixed. Include a small interactive case and one stress case.
2. Measure elaboration, first diagram, cold and repeated tracing, first waveform value, cursor movement and peak resident memory. Separate elapsed time from memory and cold-cache results from warm-cache results.
3. Record revision, machine class, OS, tool versions, input size and repetition count. Report median and spread over repeated trials. Compare only equivalent workloads on comparable runners.

**Acceptance.** Run the same benchmark repeatedly to estimate normal variation. Introduce a controlled slowdown in a disposable test and show that the report identifies the affected operation. Changing input size must create a separate baseline.

**Boundary.** Begin with advisory comparisons. Adopt blocking performance limits only after measuring stable variance. No machine-specific target is assumed in this draft.

<a id="p29"></a>

## P29. Standalone application distribution

**Planned** · 8–24 hours estimated · [Priorities](#priorities)

**Motivation.** Python and toolchain setup can prevent first-time users from trying Bajic.

**Benefit.** Package and smoke-test an installer for one platform before adding other operating systems.

**Proposed behavior**

1. Package a macOS application first, subject to platform review. Bundle compatible Python, PyQt6, Qt plugins, pyslang and required assets. Make optional Yosys, Verilator and asm2rtl integrations discoverable without relying on a developer shell.
2. Show a diagnostics page with application version, architecture and detected tools. Support file associations for `.bajic` sessions if approved. Include a documented CLI entry point for scripting and MCP hosts.
3. Produce a repeatable build, checksums, dependency manifest, notices and installation guidance. Review PyQt6 and bundled component distribution obligations before publishing. Record signing and notarization status.

**Acceptance.** On a clean target machine without a developer Python setup, open the example design, load a recording, trace a driver and save and restore a session. Missing optional tools must disable only the affected features. Verify local automation remains off after installation.

**Boundary.** Estimate covers a first-platform prototype. Signing credentials, public release approval, Windows and Linux packages require separate planning.

<a id="p30"></a>

## P30. Command-line analysis reports

**Planned** · 4–12 hours estimated · [Priorities](#priorities)

**Motivation.** Regression jobs need repeatable checks without launching the GUI.

**Benefit.** Export machine-readable lint, CDC and activity results for scripts and CI.

**Proposed behavior**

1. Extend the P09 command registry with `report lint`, `report cdc` and `report activity`. Use the same analysis services as the GUI. A headless run never opens a window or waits for a dialog.
2. Emit a versioned JSON report with analysis kind, tool versions, design identity, effective options, scope, completion status, diagnostics and results. Include severity and source locations for findings, and units and time interval for activity.
3. Allow `--fail-on` for supported severity levels and an explicit output path. By default, a completed report returns zero even when it contains findings. Reserve exit 5 for a requested threshold violation. P09 failure codes retain precedence if the report could not be completed.
4. Refuse to label partial analysis as clean. State which checks ran and which were skipped. Keep progress on stderr and machine output parseable. Do not grant report file writes to P10 or P11 implicitly.

**Proposed CI invocation**

```sh
python bajic.py tests/data/lint.sv \
  --command "report lint --fail-on error" --format json
```

**Acceptance.** Match finding counts, identities and locations against a GUI run using the same inputs and tool versions. Test a clean report, findings below and above policy, an unreadable source and activity without a recording. A valid threshold violation must still produce a complete report.

**Relationship to P09.** P09 defines how commands run. P30 defines report contents, reproducibility and CI failure policy. Keep them independently testable.

<a id="review"></a>

## Decisions for review

The proposed defaults let implementation start in small steps. The following choices affect compatibility or access to design data. Reference the decision ID when suggesting a change.

| ID | Question | Recommended default | Alternative to consider |
|---|---|---|---|
| D1 | How should shell scripts invoke Bajic? | Keep existing startup syntax and add repeatable `--command` flags. | Add a separate `bajic-cli` executable or structured YAML command files. |
| D2 | What may a connected client change? | Read-only by default. Allow navigation only after a local grant. | Make all automation read-only in the first release. |
| D3 | How should clients find the right session? | Explicitly selected, protected connection file and a random loopback port. | Fixed user-selected loopback port with separate credential delivery. |
| D4 | How much design information may reach a model? | Return bounded facts, relative paths and line numbers. Exclude raw source, whole recordings and logs. | Add a separate permission for short source excerpts with an explicit line limit. |
| D5 | Must MCP work without a running GUI? | Start with a bundled stdio adapter attached to one open session. | Add a headless server that opens an explicitly authorized project. |
| D6 | When should CI become mandatory? | Keep P26’s roadmap number but add a small command and transport regression job while building P09–P11. | Wait for the full regression infrastructure at P26. |
| D7 | Which packaging target should come first? | A macOS prototype matching the current desktop workflow. | A Linux package for shared engineering workstations. |

### Suggested review sequence

1. **P09.** Try the example command syntax on paper. Confirm the commands, time semantics and result fields that your own scripts need.
2. **P10.** Decide how much of a running session another program should see or control. The localhost-only boundary is fixed.
3. **P11.** Check whether the tool list lets an assistant answer a real debug question without exposing more RTL than necessary.
4. **P01–P08 and P12–P30.** Check each acceptance example against your design workflow. Identify any initial scope that should be narrowed or expanded before estimating again.

### Source and estimate notes

The priority order, motivations, benefits and prior estimates come from the 29-row Bajic roadmap workbook. The draft preserves its historical estimates, including those for work already underway. Hours for P07 describe the original scope, not work remaining. P11 is the only new estimate. The estimates are planning ranges and may change after review.

The repository baseline includes [Bajic main at c94a366](https://github.com/jaycordaro/Bajic/tree/c94a366c9f8d688ff8e8e8af59241b9aca079bf2), [merged lint work](https://github.com/jaycordaro/Bajic/pull/13) and the local session draft identified in P07. The protocol examples describe proposed interfaces. For implementation, pin the SDK and test against its documented MCP revision.

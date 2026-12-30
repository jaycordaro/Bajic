# Resume a debug session

[Bajic](../README.md) · [Setup](setup.md) · Run examples from the repository root.

Repeat the [two-cursor example](waveforms.md#measure-a-clock-period). Use **File → Save Session** to create `registers.bajic`. Add a note, save again, then reopen it with **File → Open Session** or **Recent Sessions**.

[![Reopened session with the comparison note, both cursors and four signals.](images/session.png)](images/session.png)

Read `mix.u.q` at 15 ns and `mix.v.q` at 25 ns to verify the one-cycle delay.

## What does the file contain?

| Saved | Contents |
| --- | --- |
| Design | the files or folders, `-D` and `-I`, the cell library |
| Recording | the file, and the place of the design in it |
| Waves | the signals with their order, number format and curves, the cursors, and the part in view |
| Place | the module, what is highlighted, the file and line in the source |
| View | the colours of Lint, Clock domains or Activity, the options in the toolbar, the open tab, the sizes of the panels, and whether the waves have their own window |
| Traces | the list in the Trace tab |
| Log | the console, with times; new messages go below it, and a line with the date starts each other day |

Save explicitly with Cmd+S on macOS or Ctrl+S on Linux. Bajic prompts before discarding an edited note.

## Share or replay a session

```bash
.venv/bin/python bajic.py registers.bajic
.venv/bin/python bajic.py registers.bajic --waves tests/data/mix_whole.fst
```

- The source and the recording are not in the file, only where they are, relative to the session file. A project folder
  can be moved or shared with its sessions. If a file is not found, Bajic asks where it is.
- If the source has changed, modules, signals and lines are found by their names and text. One message lists what is gone.
- After a new simulation the cursors stay at their times.
- A schematic opens as the block diagram of its module. The Flow tab, estimates and navigation history are not saved; every
  flow is in the list of traces.
- The file is text (JSON), so it can go into git. It has names and lines of code from your design, and the log has
  the folders you opened (`~` stands for your home folder): think of that before you share it. "Clear" in the console
  before saving leaves the old log out.

To reproduce a result in a script, [query a saved session](automation.md#commands-in-the-terminal).

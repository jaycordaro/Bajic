# Review clock crossings, lint and switching activity

[Bajic](../README.md) · [Setup](setup.md) · Run examples from the repository root.

## Clock domains

Open `.venv/bin/python bajic.py tests/data/cdc.sv`, choose **Clock domains** and select `bare` in **Clocks**.

[![Clocks lists the crossing from word to the four-bit register bare.](images/crossing.png)](images/crossing.png)

The destination samples four bits directly. Review how the source holds them stable. Compare `ONE` and `TWO` in [cdc.sv](../tests/data/cdc.sv). One stage exposes its output immediately. Two stages give the first register a cycle to settle.

"Clock domains" in the toolbar (Cmd+Shift+K) colours every box by the clock of the registers in it: one colour for
one clock, stripes for several, grey for none. In a schematic each register has the colour of its clock. Clock wires
have it too, and a legend names the clocks. "Back to standard colours" in the legend, or the same button again, turns
it off.

A clock is followed back through ports, buffers and clock gates to where it starts, so a gated clock is still the
same clock. The output of a divider, of a clock mux or of an instance without source is a clock of its own, and the
list says what it is made from.

The Clocks tab lists every place where a register samples a signal from another clock, the ones to look at first:

| Mark | Meaning | Found |
| --- | --- | --- |
| ✕ | Nothing protects it | no synchronizer, only one register, the first stage of a synchronizer used early |
| ! | Look at it | several bits synchronized one by one, logic before a synchronizer, the same bit synchronized twice, a reset released by another clock |
| ≈ | Related clocks | one clock is made from the other, so timing tools can check it |
| ✓ | Protected | synchronizers of two or more registers, Gray code, held data taken with a synchronized signal, asynchronous FIFO memories, reset synchronizers |

### What does a check mark establish?

Click a line to go to the register that samples the signal, or its first column for where the signal comes from.
Inputs of the design that go through a synchronizer are listed as well.

This looks at the structure only, so it helps in a review but does not replace a CDC sign-off tool:

- ✓ means that the parts are there. Whether data is held long enough, or a pulse is wide enough, is not checked.
- Inputs of the design have no clock, so one that is sampled without a synchronizer is not reported. The same goes
  for a reset that comes from an input.
- Different clock inputs count as unrelated, even if they come from the same source outside.
- Paths that can never happen are listed too, for example through a mux that is always set the other way.
- Crossings to or from code in a testbench (a top module without ports) are counted, but not listed.

## Lint

Open `.venv/bin/python bajic.py tests/data/lint.sv`, select **Lint** and click the loop finding.

[![Lint highlights a combinational loop in the example design.](images/loop.png)](images/loop.png)

Follow the feedback path through `l1` and `l2`. No register breaks the loop. The screenshot uses the built-in checks.

"Lint" in the toolbar (Cmd+Shift+L) checks the structure of the design. Boxes with findings inside get a colour, and a
number at the corner that counts the most serious ones; the tooltip names them. Wires are marked as well. Open a blue
box to follow the numbers down to the code. "Back to standard colours" in the legend, or the same button again, turns
it off.

| Mark | Meaning | Found |
| --- | --- | --- |
| ✕ | Wrong | signals or bits that are used but never driven, two drivers for the same bits, combinational loops, latches in `always_comb` |
| ! | Look at it | latches in a plain `always`, inputs of an instance left open, values cut to fewer bits, ports of another width, names that are not declared, `=` for a register and `<=` for logic, memories with two write ports |
| · | Note | signals, inputs or bits that are never read |

With [Verilator](https://verilator.org) 5 installed (for example `brew install verilator`), its lint runs too, in the
background: `verilator --lint-only -Wall` on the same files. "Found by" says who reports a finding, and what both report
is listed once. Click a finding for a link to Verilator's page about the warning. `lint_off` comments in the source count
for Verilator only. `$VERILATOR` can name another program. Without Verilator, only the checks in the table are made.

The Lint tab lists the findings. Click one to go to its code and the signal; the line below the list says what it means.
"Without notes" leaves out what is never read.

### What can lint miss?

- Bits are looked at one by one, also in loops with constant bounds, so a carry chain is not a combinational loop.
- A loop that goes through an adder or another whole-word operation is listed as "perhaps": it may be that no single
  bit depends on itself.
- Loops through `inout` ports, unpacked structs, `always_latch` and modules without source are not found.
- Identical instances give one finding, with the number of instances.
- A signal with `unused` in its name is not reported as never read. Drivers that can give Z may share a wire.
- An `always` block that is meant to be a latch is listed too. `always_latch` says that it is meant.
- What the constants and parameters of this design switch off is not checked.
- Where the source has errors, what is never driven or read is not listed for that module. The code of a testbench (a
  top module without ports) is left out.
- `cnt + 1` cut to the width of `cnt` is not reported. Verilator covers more, but this does not
  replace a sign-off lint tool.

## Activity

```bash
.venv/bin/python bajic.py tests/data/busy.sv --waves tests/data/busy.vcd
```

"Activity" in the toolbar (Cmd+Shift+A) reads how much every signal changes in the open recording. It colours the
diagram from grey, where nothing changes, to dark purple; "Back to standard colours" in the legend, or the same
button again, turns that off. The Activity tab lists the instances, the ones with the most
toggles first; click one to see only its signals.

### Never change

[![Never change groups static signals by potential cause.](images/stuck.png)](images/stuck.png)

Start with the root causes. In the [dead module](../tests/data/busy.sv#L11), `ready` and `run` both start low and each waits for the other.

- **Never change**: signals that never go from 0 to 1 or back, and the value they have. "Look at these first" are
  those where it starts: an input that the testbench leaves alone, a signal that nothing drives, a select that is
  never on, state machines that wait for each other. Those that only follow from others are in a group of their own,
  and so are constants, and buses of which some bits never change.

### Busiest

[![Busiest ranks signals by switching activity.](images/busy.png)](images/busy.png)

Compare the rate per bit and cycle to avoid mistaking a wide bus for a particularly active signal.

- **Busiest**: the signals with the most toggles. The rate is per bit and clock cycle. Orange means that the signal
  changes more than once in a clock cycle.

### Clock gating

[![Clock gating lists clocked bits whose values stayed constant.](images/gating.png)](images/gating.png)

Check whether an enable already exists before proposing an RTL change. Repeat over a representative workload.

- **Clock gating**: registers that were clocked while their value stayed the same, those that waste the most first.
  "Under a condition" means that the code has an enable, from which synthesis can make a clock gate. "Every cycle"
  means that it has none, so an enable must be added first.

"Clocking used" is the part of the clock edges that changed a register. If it is low for a whole instance, one clock gate
for all of it may be better than many small ones.

Click a signal to go to its code. Right-click it to add it to the waves or to trace it. To leave out the reset, or to look at
one operation, place Cursor 1 and Cursor 2 in the waves around it, tick "Between cursors 1 and 2" and press "Update".

### What does this recording leave out?

- It is about one recording: a signal that never changes in it may do so in another test.
- "Could save" counts clock edges times register bits. It is not power: that also depends on cells, wires and the
  clock tree.
- X and Z do not count as toggles, only going from 0 to 1 or back. Several changes at one time count as one, so
  glitches in the logic are not seen in an RTL simulation.
- A signal that goes through ports counts once, where it is driven, so a module whose inputs change while nothing
  happens inside counts as inactive. Clocks are left out of the toggles.
- Memories are not included. Signals that were not recorded are counted in the title.
- The reasons come from the structure of the code. "What decides whether it changes stays the same" names conditions
  that never change, and one of them may not be the real reason.
- A clock whose signal was not recorded has no cycles, so its registers have no rate and are not in the last list.

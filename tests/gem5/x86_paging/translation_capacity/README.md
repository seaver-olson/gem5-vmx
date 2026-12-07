# x86 TLB capacity study

This preserves the dependent-load sweep first recorded on `f1889a6b38`
with the banked Skylake-client model. It keeps the archived `m5out` evidence
untouched and does not alter the ordinary 4,096-load paging regression.

From the gem5 root, with a built X86 gem5, Python 3.11+, GNU patch, make, a
C toolchain and nm:

```sh
sweep=tests/gem5/x86_paging/translation_capacity
out=$(mktemp -d)
python3 "$sweep/run.py" --anchors --out "$out/small"
python3 "$sweep/run.py" --anchors --large-guest --out "$out/large"
```

The anchors compare combined and hybrid at 896 data regions (4 KiB guest
leaves) and 2,048 data regions (2 MiB guest leaves); EPT stays at 4 KiB.
Omit `--anchors` and choose different new output paths for the full
141- and 40-case sweeps. To plot both completed full sweeps, with Matplotlib:

```sh
python3 "$sweep/plot.py" --small "$out/small-full/measurements.csv"   --large "$out/large-full/measurements.csv" --out "$out/capacity-sweep.png"
```

`run.py` stages only the needed paging fixture sources in the fresh run
directory and applies `sweep-fixture.patch` there before building. The
patch captures the larger working set, stable link address, optional
large guest leaves and coherent 8,192-load contract without duplicating
the surrounding VMX/test setup. It must apply cleanly with no fuzz;
review the patch if the upstream fixture changes.

Per-case output records the simulator config, stats, console and returned
work signature. The manifest ties the run to a checkout revision, runner,
fixture patch, binary and guest ELF; record the compiler version when
comparing builds. Absolute source paths in the ELF debug info can change
the ELF hash even when the loadable code is identical. The timing preset
is illustrative, not a hardware calibration. Descriptor counters count
accepted requests, not DRAM misses.

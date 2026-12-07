# Calibrating x86 translation timing

This experiment runs one Linux executable on a physical core, in a
single-vCPU KVM guest on that core, in native gem5 Linux, and in gem5 Linux
under EPT. It measures how dependent-load latency changes with translation
working-set size. The first simulator configuration is a reference point
for calibration. A claim about Skylake timing needs the paired physical
measurements and a check on workloads held out of calibration.

## Build the workload once

Run from the repository root on x86-64 Linux. The image builder needs a
static C library, a clean Linux 5.4.49 source tree, and the kernel build
tools. The study used GCC 13 for Linux and PID 1. Keep the resulting
executable, kernel images, and manifest together. Copy these artifacts
to the measurement machine so all four runs use the same executable bytes.

```sh
cal=tests/gem5/x86_paging/calibration
img=m5out/calibration
python3 "$cal/build_image.py" --linux /path/to/linux-5.4.49 \
    --cc gcc-13 --out "$img" --jobs 8
make -C "$cal/monitor"
scons -Q build/X86/gem5.opt -j4
```

The SHA-256 of the Linux 5.4.49 source archive used for this study was
`55d89b636a07240ef57d04e840e9386f5aa18d957999bd077315042c9cd4573c`.
The manifest records the hashes of the benchmark, PID 1, resolved kernel
configuration, Linux ELF and compressed boot image. QEMU boots the compressed
image. Both simulator arms load the ELF from that build.
[Linux 5.4.49 source](https://cdn.kernel.org/pub/linux/kernel/v5.x/linux-5.4.49.tar.xz)

## Run gem5

```sh
build/X86/gem5.opt -d "$img/o3-native" "$cal/gem5_linux.py" \
    --kernel "$img/vmlinux" --cpu o3 --sweep
build/X86/gem5.opt -d "$img/o3-ept" "$cal/gem5_linux.py" \
    --kernel "$img/vmlinux" --monitor "$cal/monitor/monitor.elf" \
    --combined-entries 64 --cpu o3 --sweep
```

Each sweep runs 48 processes in one Linux boot. For a short run, replace
`--sweep` with `--pages 32 --layout page --seed 1`. For parallel runs,
partition the sizes with `--sweep --pages 16 32 64` and give each gem5
process its own output directory. Pass all of the JSONL paths for the
corresponding arm to the report, with each adjacent to its original
`config.ini`. Use the same page groups and order in both arms. Keep the raw `guest.log`, `stats.txt` and `config.ini`.
The guest verifies its checksum and exports its output after measurement.

The reference system has one 3 GHz X86O3CPU, 32 KiB L1I and L1D caches, a
256 KiB L2, 256 MiB RAM, and separate 64-entry guest ITB and DTB objects.
The EPT configuration adds 64 combined entries to each TLB. The monitor
enters VMX non-root mode with four-level EPT and 4 KiB leaves for guest RAM.
The driver checks for user-mode data translations under EPT during **every**
measured guest interval. Both arms reserve the same physical memory range
for the monitor. Combined lookups occur inline and add zero explicit cycles.
A translation miss sends descriptor requests through the modeled memory
system. gem5 boots with its default x86 CPUID signature. The simulator
counters are collected directly from its CPU and MMU. A Skylake STLB and
dedicated paging-structure caches are outside this reference configuration.

## Run the physical reference

Choose a bare-metal Linux boot of the target i7. Record its exact CPUID and
pick a logical CPU with an idle SMT sibling. The CPU number below is an
example. A dedicated core and stable frequency policy improve repeatability.
The runner records frequency, topology and sibling activity. QEMU must support
KVM and QMP KVM statistics, and the user must have access to KVM and core PMU
events. The guest must expose programmable counters through the virtual PMU.

```sh
python3 "$cal/hardware.py" --cpu 2 --probe
python3 "$cal/hardware.py" --image "$img" --cpu 2 --out "$img/i7-study"
```

The default study collects 20 pairs per case and alternates which arm runs
first. The runner pins the process or vCPU, checks 4 KiB mappings, records
KVM leaf counts around the guest task and rejects unscheduled counter groups.
It runs positive PMU controls before collection. Inspect raw per-trial logs
and host activity alongside the medians. For a functional check on a Linux
host with KVM, add `--smoke --pages 32 --repetitions 1` and choose a fresh
output directory. Smoke records carry `qualified=false` and no PMU counts.

The Skylake client event group uses unhalted core cycles, instructions,
completed 4 KiB demand-load walks (raw 0208), second-level TLB hits (2008),
and retired loads missing L1D (08d1). The hardware counts userspace events
while the benchmark task is scheduled. The KVM exit and page-size snapshots
cover the larger guest task including setup and reporting. Hardware walk
events can count a faulting walk. The benchmark rejects a measured region
with a Linux page fault.
[Intel's Skylake event definitions](https://github.com/intel/perfmon/blob/main/SKL/events/skylake_core.json)

## Interpret the comparisons

Each seed generates a shuffled cycle through 16 to 4,096 nodes. The page
layout puts one node on each 4 KiB page and rotates cache-line offsets across
pages. The compact control visits the same number of distinct cache lines in
the same logical order while packing them into far fewer pages. Each process
prefaults its data, checks its mapping in Linux, traverses four warmup laps,
then performs 65,536 dependent loads. The checksum covers the sequence of
loaded offsets. It can differ between layouts. The permutation fingerprint
compares their logical order. Translation and cache state stay warm across
the measurement boundary.

The simulator brackets the assembly loop with work markers. Core cycles and
successful DTB read translations involving a walk come from that interval.
Speculation and kernel interrupts can contribute to simulator counts.
Data-side and instruction-side descriptor reads are reported separately.
The hardware counter-enable and counter-disable calls bracket the same loop
and include a small userspace wrapper. These differences in counting scope
matter especially when the walk count is near zero.

```sh
python3 "$cal/report.py" --hardware "$img/i7-study/hardware.jsonl" \
    --native "$img/o3-native/results.jsonl" \
    --ept "$img/o3-ept/results.jsonl" --out "$img/comparison"
```

Use Python with Matplotlib for the report. Compare cycles per load and
completed read walks per 1,000 loads, the paired EPT-minus-native deltas,
and the page-versus-compact response. The preselected holdouts are 96, 768
and 3,072 nodes and seed 2. Fit any future parameters on seed 1 at the other
sizes, freeze the values, then score the holdouts. A difference in cycles per
load includes data-cache behavior, the CPU pipeline and translation. Dividing
that difference by a small change in counted walks does not identify a
hardware page walk's latency.

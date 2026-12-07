# Diskless VMX/EPT demo

This boots a small Linux system in gem5, runs a tiny virtual machine, and
checks that its memory protection works. There is no disk image, network,
login prompt, or nested Linux guest. The terminal shows gem5's messages,
Linux's boot messages, and the test's own output without filtering.

The flow is:

`run_all.sh → gem5 → Linux + initramfs → module → guest → VM exits`

## Build

Run these commands from the repository root. Use the normal gem5 build
dependencies, plus the kernel tools below. The scripts assume an x86-64
Linux build machine; they do not require hardware virtualization or root.

```sh
sudo apt install build-essential gcc-13 flex bison bc libelf-dev curl xz-utils
scons build/X86/gem5.opt -j4
cd neil_diskless_test
./build.sh
```

`build.sh` downloads Linux 5.4.49, checks its SHA-256, and builds a minimal
kernel and matching module. This is the kernel version already used by
the repository's Linux VMX tests. It then builds a small static `/init`
program and puts it and the module into an initramfs. It does not patch
module versions or change gem5. Allow several minutes for a first build.
Internet access is only needed for the first source download.
Build/archive timestamps are fixed; identical rebuilds still require the
same compiler and other build tools.

`JOBS=2 ./build.sh` limits build parallelism. `CC=gcc-13` selects the compiler.
Optionally, `KERNEL_SOURCE=/path/to/pristine/linux-5.4.49 ./build.sh` uses
an existing **clean, unbuilt** source tree. Do not point it at a configured
in-tree kernel build.

The files produced in `images/` are:

- `bzImage`: the normal compressed x86 Linux boot image.
- `vmlinux`: the same kernel as an uncompressed ELF executable. gem5's x86
  loader uses this file, rather than the compressed `bzImage` format.
- `initramfs.cpio.gz`: a compressed archive containing the initial files
  Linux needs: `/init`, the module, and three device nodes. It is also embedded
  in both kernel images by Linux's normal build system. Linux unpacks it
  into RAM at boot, so there is nothing to mount from a disk.
- `kernel.config` and `SHA256SUMS`: the kernel settings and image checksums.

To package the built demo for another laptop, copy this directory with
`images/` and use a `gem5.opt` built from this repository revision. The
ignored `build/` directory is not needed to run it. `gem5.opt` is the
optimized gem5 simulator executable, not a guest program or a VM image.
It must match the laptop's host operating system and architecture.

## Run

From this directory:

```sh
./run_all.sh                 # atomic, then timing, then o3
./run_all.sh atomic          # just AtomicSimpleCPU
./run_all.sh timing          # just TimingSimpleCPU
./run_all.sh o3              # just DerivO3CPU
./run_all.sh timing o3       # selected models, in this order
./run_all.sh --trace atomic  # optional VMX transition/exit trace
```

The script uses `../build/X86/gem5.opt` by default. Override it with
`GEM5=/absolute/path/to/gem5.opt ./run_all.sh atomic` if needed.
Raw stdout, stderr, and guest serial output appear directly in the terminal
and are copied to `logs/atomic.log`, `logs/timing.log`, or `logs/o3.log`.
Simulator configuration and statistics go into the matching `logs/<cpu>/`
directory. Trace mode additionally writes `logs/<cpu>/trace.log`, including
VM transitions and the EPT exit. Repeating a run replaces that model's
console log and simulator statistics; its trace is replaced in trace mode.
A failing run stops the script with a nonzero status.

`config.py` describes the simulated computer: one x86 CPU, 128 MiB of RAM,
small instruction/data caches, a serial console, and our Linux kernel.
`--cpu` selects the CPU and its required memory mode. Everything else,
including the kernel, module, input readings, memory mappings, and guest
instructions, stays the same. There is no KVM fast-forward or CPU switch.

AtomicSimpleCPU is a simple fast functional model with atomic memory
accesses. TimingSimpleCPU waits for memory responses. DerivO3CPU models
out-of-order execution. Passing all three checks that the same virtualization
behavior survives these different execution and memory paths. Their run
times and tick counts need not match; this is not a calibrated Skylake
performance benchmark. In particular, O3's Linux boot can be much slower
than Atomic's. The simulation has a 30-second *simulated-time* limit, not
a 30-second wall-clock limit.

## What the guest does

VMX is Intel's CPU support for running a virtual machine and returning
control to its monitor. EPT is an additional set of memory mappings that
lets that monitor decide which real memory the guest can use, and whether
it can read, write, or execute each page.

Linux boots normally and runs `/init`, which loads `neil_vmx.ko`.
The module is a very small monitor, not another implementation of gem5's
VMX/EPT logic. It executes the real VMX instructions supplied by this
repository. **VMX root** is where the monitor runs; **VMX non-root** is where
the guest runs under the monitor's controls. These are separate from the
ordinary user/kernel privilege levels: this tiny guest runs at kernel
privilege, but EPT still restricts it.

The module enables VMX with `VMXON`, selects a VMCS with `VMPTRLD`, and
fills in the VMCS. The VMCS is the CPU's record of the guest's starting
state and where to return in the monitor. It also points to our EPT tables.
`VMLAUNCH` starts that VMCS's guest for the first time.

The guest sums eight sensor readings: `3 7 11 19 23 31 43 59`. It writes
the sum, **196**, and the number processed, **8**, into its permitted data
page. This resembles a tiny isolated data-processing worker: receive a
batch, compute a result, and report to the monitor. The computation needs
only a few instructions and no guest operating system.

The guest's code, input/output data, and protected page have different
permissions. Guest addresses, intermediate guest-physical addresses, and
actual RAM addresses deliberately differ. Fetches, loads, stores, and page
table accessed/dirty updates go through the existing MMU/EPT machinery;
the Python config does not calculate results or fake exits.

The guest reports using `VMCALL`, causing exit reason **18**. The monitor
checks the result and saved instruction address, advances past `VMCALL`,
then uses `VMRESUME` to continue the same guest. The guest records that it
resumed and attempts to overwrite a private, read-only page. EPT blocks
that store and returns control with exit reason **48**. The monitor checks
the exit reason, access/permission metadata, guest addresses, and faulting
instruction address. It also checks that the private value is unchanged,
the result is intact, and EPT's accessed/dirty bits reflect the allowed
writes. Finally it executes `VMXOFF`, releases its pages, and returns to
`/init`, which asks gem5 to stop.

The intentional violation is the isolation demonstration, not a test
failure: a worker can process its own data but cannot overwrite the
monitor's protected page. This is a small end-to-end example, not a
general-purpose VMM or a claim that every VMX feature is covered.

## Expected output

After the real Linux boot messages, expect lines like these (actual RAM
addresses vary):

```text
Linux /init: loading the VMX/EPT sensor-sum demo.
neil_vmx: eight sensor readings: 3 7 11 19 23 31 43 59
neil_vmx: data GVA=0x401000 -> GPA=0x80001000 -> HPA=...
neil_vmx: VMXON
neil_vmx: VMPTRLD, VMCS/EPT ready; VMLAUNCH
neil_vmx: VMCALL exit reason=18, processed=8, sum=196
neil_vmx: VMRESUME; guest will try to write the private page
neil_vmx: exit reason=48 qualification=0x18a GPA=0x80002000 GLA=0x402000 RIP=…
neil_vmx: EPT blocked the write; private value is still 0xdecafbad
neil_vmx: VMXOFF
*** VMX/EPT TEST COMPLETED SUCCESSFULLY ***
Linux /init: module returned successfully; stopping gem5.
gem5: m5_exit instruction encountered (code 0, tick ...)
```

Linux will report an out-of-tree module and gem5 may warn about `fninit`
or `fwait`. Those messages remain visible; this integer-only workload does
not rely on those floating-point operations.

Only the module prints the success message, after its architectural checks
and cleanup succeed. The launcher never invents a PASS result. An error
loading the module or a failed architectural check ends gem5 unsuccessfully;
a boot hang eventually reaches the simulated-time limit. Keep the raw log
when investigating a failure.

The source is deliberately local and small: `vmx_demo.c` sets up and checks
the VM; `payload.S` contains the guest and entry/exit assembly; `init.c`
loads the module. VMCS setup follows `tests/gem5/vmx/vmx_transition.c` and
the nonidentity EPT mapping follows `tests/gem5/x86_paging/vmresume.c`.
The existing simulator implementation is used without modification.

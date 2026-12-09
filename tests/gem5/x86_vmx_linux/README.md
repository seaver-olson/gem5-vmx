# Booting an x86 Linux disk with VMX

The example boots the same Linux ELF and Ubuntu IDE disk on one simulated
x86 CPU in either mode. With `--monitor`, a freestanding program enters VMX
root operation, builds EPT and launches the Linux entry point in non-root
operation. Linux drives the PC's console, interrupt controllers and disk.

## Reproduce the test

Start with a clean checkout of the integration branch, based on
`16360cb951147c84cf6ab2a4fdd8911b1fbeb446`. To clone a local copy, set
`integration` to the absolute path to the checkout containing the commits.

```sh
git clone --no-local -b x86-vmx-linux-fs "$integration" gem5-vmx-check
cd gem5-vmx-check
git status --short --branch
git rev-parse HEAD
scons -Q build/X86/gem5.opt -j4
make -C util/x86-vmx-monitor
cd tests
./main.py list gem5/x86_vmx_linux --isa=X86 --variant=opt --length=long \
    --suites -q
timeout --kill-after=1m 180m ./main.py run gem5/x86_vmx_linux \
    --isa=X86 --variant=opt --length=long --skip-build -t 2
```

The two suite names start with `x86-linux-disk-native` and
`x86-linux-disk-vmx`. Both run TimingSimpleCPU from reset through systemd
and the disk's autologin script. The monitor builds with a native x86-64
C compiler, the GNU assembler/linker and Linux userspace headers. TestLib
also builds the monitor as a fixture. The simulator limit is 30 trillion
ticks per boot. The CI workflow gives the parallel pair 180 wall minutes
and checks each suite's execution and verifier status in `results.xml`.

The stdlib downloads and verifies both version-1.0.0 resources. Add
`--bin-path /absolute/cache` to the TestLib run to reuse a resource cache.
The verifier also checks SHA-256 of the actual files in `config.ini`.

| Resource | SHA-256 of uncompressed input |
| --- | --- |
| `x86-linux-kernel-5.4.49` | `da3d5e7dbf696b977f635d1123e06b324af873183d90111101ced005dc64e174` |
| `x86-ubuntu-18.04-img` | `00aed79a5b91fbd97885944c3f70511e19756d4f6ae9e13e15322ab9c8759905` |

For an individual run from the repository root, use the public example.
Omit `--monitor ...` to boot natively. `--cpu o3` selects a second timing
model. `--init early` runs the disk's existing `/root/gem5_init.sh` as init
and executes the same script from the mounted root filesystem.

```sh
cfg=configs/example/gem5_library/x86-vmx-linux.py
testdir=tests/gem5/x86_vmx_linux
monitor=util/x86-vmx-monitor/monitor.elf
build/X86/gem5.opt -d m5out/native -re --debug-flags=VMX \
    --debug-file=vmx.log.gz "$cfg" --readfile "$testdir/guest.sh"
python3 "$testdir/verify_boot.py" m5out/native native
build/X86/gem5.opt -d m5out/vmx -re --debug-flags=VMX \
    --debug-file=vmx.log.gz "$cfg" --monitor "$monitor" \
    --readfile "$testdir/guest.sh"
python3 "$testdir/verify_boot.py" m5out/vmx vmx
timeout --kill-after=1m 180m build/X86/gem5.opt -d m5out/o3 -re \
    --debug-flags=VMX --debug-file=vmx.log.gz "$cfg" --monitor "$monitor" \
    --cpu o3 --init early --readfile "$testdir/guest.sh"
python3 "$testdir/verify_boot.py" m5out/o3 vmx --cpu o3 --init early
```

## Inspecting the evidence

TestLib stores each run and verifier's files under
`tests/testing-results/SuiteUID-x86-linux-disk-*/TestUID-*/`.
In `config.ini`, the core type is `BaseTimingSimpleCPU` and the board's
`mem_mode` is `timing`. The native MMU has 64-entry ITB and DTB objects
and `stlb=Null`. The monitor example selects the existing `alder-lake-p`
profile, `illustrative` latencies and `combined` nested mode.

| Level | Sets × ways per bank (page shifts) | Lookup cycles |
| --- | --- | --- |
| ITB | 32 × 8 (12), 4 × 8 (21, 22) | 1 |
| DTB | 16 × 4 (12), 8 × 4 (21, 22), 1 × 8 (30) | 1 |
| Shared STLB | 128 × 8 (12, 21, 22), 128 × 8 (12, 30) | 8 |

Both L1 TLBs point to that STLB. Its overlapping banks use VPN bit 7.
`vmx.log.gz` must contain one successful VMLAUNCH to the pinned Linux
entry point. In `stats.txt`, look under `board.processor.cores.core.mmu`
for positive `dtb.walker.traffic.eptReads` and `dtb.combined.userEptReads`.
The latter counts CPL3 data-read probes while EPT is active. Native Linux
must have zero for both counters.

Both boots receive byte-identical readfile contents. The script checks an
ext4 root, the kernel release, and a checksum of the disk's
`/etc/os-release`. Linux exposes the monitor's CPUID brand in
`/proc/cpuinfo`. That selects the `VMX_GUEST_USERSPACE_OK` line on the serial
port. Native Linux produces `NATIVE_USERSPACE_OK`. The verifier requires the
expected line exactly once, the absence of the other marker, and an ordinary
`m5_exit` with code zero. The systemd gate also checks PID 1's startup line.

## The boot handoff

The stock example in `configs/example/gem5_library/x86-ubuntu-run.py`
and the boot test in `tests/gem5/x86_boot_tests/configs/x86_boot_exit_run.py`
set a board workload and call `Simulator.run()`. The quick TimingSimpleCPU
test ends at a tick limit. In `tests/gem5/vmx/config.py`, Linux is the host
and its readfile installs a VMX test module. The calibration monitor's
`configuration.py` instead substitutes a monitor as the kernel and puts the
real kernel and a handoff record in workload extras. The paper SQLite
runner layers an initramfs and Linux boot-header writes onto that path.

The board now honors the existing `bootloader=` resource at workload
construction. `X86FsLinux` still loads Linux, writes its normal boot
parameters and leaves their pointer in RSI. A bootloader receives the
original Linux entry in RDI. Its static x86-64 ELF segments and entry use
physical link addresses in RAM in the bootstrap identity mapping between
1 MiB and 4 GiB. The loader checks overlap with the relocated kernel and
other workload images before writing bootloader bytes. With no bootloader
the board starts at the kernel as usual. A firmware boot via a reset ROM and
a disk bootloader would replace this direct-entry ABI.

The example monitor targets one trusted guest, one CPU and the 256 MiB PC
in this configuration. It reserves the top 2 MiB in the supplied E820 map
and excludes that range from EPT. It uses 4 KiB leaves, write-back RAM,
and uncached legacy and device pages. It switches to private root page and
descriptor tables before VM entry. CPUID and MSR exits are handled by the
monitor. Other modeled MSRs can be delegated to the simulated CPU, with
faults reinjected into the guest. Hardware isolation for untrusted guests,
device assignment, SMP and a general-purpose hypervisor require additional
work. A VMM ported to this machine could replace the example monitor.

## Walker cache dependency

The baseline's `classic/walker_ports.py` selects separate 8 KiB walker
caches by ISA. Ordinary x86 private-L1, private-L1/private-L2 and
private-L1/shared-L2 configurations inherit them. The native case exercises
the shared-L2 default, visible as `x86_iwalker_cache0` and
`x86_dwalker_cache0`. The VMX case explicitly selects the stdlib
`PrivateL1SharedL2WalkCacheHierarchy`, visible as `iptw_caches` and
`dptw_caches`. Both sets of ports feed the L2 bus.

The x86 walker conditionally updates an observed page-table descriptor's
accessed/dirty bits with `SwapReq` (`src/arch/x86/pagetable_walker.cc`).
A classic cache obtains writable ownership and runs the update on the
current line (`src/mem/cache/base.cc`). A raw swap on a coherent bus can
snoop a CPU cache holding a modified PTE. The crossbar explicitly rejects
that transaction (`src/mem/coherent_xbar.cc`). This affects native paging
as well as nested translation. Run the native PAE comparison from the
repository root.

```sh
make -C tests/gem5/x86_paging pae.elf
cfg=tests/gem5/x86_paging/config.py
build/X86/gem5.opt -d m5out/pae "$cfg" --cpu timing --guest pae --caches
build/X86/gem5.opt -d m5out/pae-direct "$cfg" --cpu timing --guest pae \
    --caches --direct-walker
```

The fixture reports success with `PAGING RESULT: m5_fail instruction
encountered code=0`. The direct variant fails at the crossbar. Decoupling
coherent descriptor updates from walker-cache allocation is a separate
transport change. It needs a coherent conditional-update transaction that
preserves concurrently changed PTE bits, tests with dirty CPU-owned lines
and concurrent writers, and a timing comparison for ordinary x86.

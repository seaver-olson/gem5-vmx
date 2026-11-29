# Disk-free x86 paging regression

This freestanding ELF runs privileged paging tests through actual CPU and
walker ports. It needs a host C compiler and gem5, but no Linux image, KVM,
network download, or guest module build.

Run the CPU/memory/checkpoint/takeover matrix with
`python3 tests/gem5/x86_paging/run.py`. It retains commands, statuses, logs,
and simulator statistics under `m5out-paging-matrix`. CI runs this job without
`continue-on-error`; it is independent of the Linux boot job.

## Split L1 TLBs and a core-shared STLB

Pass `--tlb-profile skylake-client` to `config.py` for separate instruction
and data L1 TLBs. Both look up the same STLB. A miss there starts the
originating L1's page walker. Each core gets its own hierarchy.

| Bank | Page sizes | Sets × ways | Entries |
| --- | --- | ---: | ---: |
| L1 instruction | 4 KiB | 16 × 8 | 128 |
| L1 instruction | 2 and 4 MiB | 1 × 8 | 8 per logical thread |
| L1 data | 4 KiB | 16 × 4 | 64 |
| L1 data | 2 and 4 MiB | 8 × 4 | 32 |
| L1 data | 1 GiB | 1 × 4 | 4 |
| STLB | 4 KiB, 2 MiB and 4 MiB together | 128 × 12 | 1,536 |
| STLB | 1 GiB | 4 × 4 | 16 |

Intel publishes the capacity and SMT sharing of these banks. The model
implements fixed sharing as equal ways per set. The 4 KiB instruction bank
shares its ways dynamically. Intel leaves associativity blank for the large
instruction bank, so the model gives each logical thread one private set.
Instruction fetches from a 1 GiB page use the STLB. [Intel Optimization
Reference Manual, Table 2-17, revision 050](https://cdrdv2-public.intel.com/821613/355308-Optimization-Reference-Manual-050-Changes-Doc.pdf)

Each bank uses one replacement pool for the mappings that fit it. Native
execution caches final native translations. Under EPT, `--nested-tlb`
selects `combined` (the profile default), `stage1`, `hybrid`, or `uncached`.
The stage-one experiment retains the guest result and still walks final EPT.
Hybrid checks for a final mapping at either level before using a guest
result. These nested policies are experimental.

The default timing preset, `geometry`, charges zero lookup cycles.
`--tlb-timing illustrative` charges one L1 cycle and eight additional STLB
cycles on both hits and misses. Candidate sizes and kinds are probed in
parallel at each level. Atomic execution uses the same fills and replacement
synchronously. Functional translation bypasses both levels. Hardware
calibration, lookup bandwidth, and contention inside a bank remain open.

The defaults are VPN low-bit indexing, LRU, eager fills of both levels, and
independent retention. LRU updates on insertion and on selection of a
usable resident translation. Use `--tlb-index xor`, `--tlb-replacement fifo` or
`random`, `--tlb-seed`, `--tlb-fill stlb_first`, and
`--tlb-inclusion inclusive` to vary them. An STLB-first fill promotes on the
next usable STLB hit. Inclusive replacement removes matching entries from
both L1s. Architectural invalidation reaches all three levels in either
retention mode. Custom Python configurations can change each bank's sets,
ways, page sizes, indexing, replacement, and SMT sharing. The harness also
accepts overrides such as `--tlb-bank stlbCommon 128 6` and
`--tlb-cycles 1 1 6`.

Run the focused tests and matched dependent-load experiments with

```sh
scons -Q -j4 build/X86/arch/x86/tlb_bank.test.opt build/X86/gem5.opt
build/X86/arch/x86/tlb_bank.test.opt
python3 tests/gem5/x86_paging/hierarchy_tests.py
```

The runner saves resolved bank geometry, commands, checksums, descriptor
reads, and simulated ticks in `m5out/hierarchy-tests/manifest.json`.
Data and instruction-fetch hits are reported separately. Each benchmark
starts after a drain and TLB flush and preserves translation state for
4,096 dependent loads. Counter groups named `hierarchy` count physical
probes, per-kind tag matches and selected hits. Each walker's `traffic`
group distinguishes guest descriptors, EPT for guest tables, and final EPT.
Rejected sends and A/D updates have their own counters.

## Legacy paging matrix

The 59-case matrix includes cached and uncached MinorCPU IA-32e paging runs.
They check cold and warm NX at each level, nonpresent and reserved-entry
fetch faults, CR2 and error codes, and return from the exception handler.
A cached MinorCPU run also exercises legacy PAE with early memory issue
enabled. Its first load after enabling paging reads linear `0x40000000`
from physical `0x00400000` and checks for `0x12345678`.
Regenerate measurement baselines for this test set. The ordered load before
the host-side functional export also changes guest counters.

For a reproducible no-EPT baseline, build the simulator and guests, capture
provenance into a fresh output directory, run the matrix, and record its
signature before further architectural changes:

```
make -C tests/gem5/x86_paging
python3 tests/gem5/x86_paging/baseline.py capture --results-dir m5out-paging-matrix
python3 tests/gem5/x86_paging/run.py --outdir m5out-paging-matrix
python3 tests/gem5/x86_paging/baseline.py record --results-dir m5out-paging-matrix --baseline m5out-paging-baseline.json
python3 tests/gem5/x86_paging/baseline.py capture --results-dir m5out-paging-candidate
python3 tests/gem5/x86_paging/run.py --outdir m5out-paging-candidate
python3 tests/gem5/x86_paging/baseline.py compare --results-dir m5out-paging-candidate --baseline m5out-paging-baseline.json
```

The comparison requires the same passing test set and exact simulated tick,
instruction/operation (where emitted), and TLB access/miss counts. Host speed
is excluded. The separate `capture` command records the source revision,
working-tree digest and simulator/guest binary hashes. Run it after building
and immediately before executing tests, without changing the source or
binaries between capture and execution. `source.tar.gz` retains `HEAD`, the
binary-capable tracked patch and
untracked source files (including executable modes). To reconstruct the source,
check out the recorded HEAD in a separate checkout, apply `tracked.patch`, and
copy the archive's `untracked/` contents into that checkout. Preserve this
archive with `provenance.json`, configuration files, logs and statistics.
Behavioral tests run without Git metadata or provenance capture. CI captures
provenance in a separate step before the tests and checks capture succeeded
before recording the signature, after the behavioral regressions have run.
`capture` refuses to overwrite existing evidence. A signature recorded without
capture explicitly marks its source provenance as missing.
If a container cannot access checkout Git metadata, CI instead records
`source_state: github-sha-only; worktree changes unverified` and archives only
the GitHub checkout SHA. That evidence identifies the requested revision but
does not prove that the built working tree was unchanged; do not use it as a
fully reconstructible source snapshot.
This checks behavior
against the corrected simulator baseline, not timing fidelity against hardware.
Intentional bug fixes may require a reviewed new baseline. Future EPT-disabled
runs should preserve it; EPT-enabled runs will have their own expected costs.

```
make -C tests/gem5/x86_paging
scons build/X86/gem5.opt build/X86/arch/x86/paging.test.opt -j6
build/X86/arch/x86/paging.test.opt
build/X86/gem5.opt --outdir=m5out-paging-atomic tests/gem5/x86_paging/config.py --cpu atomic
build/X86/gem5.opt --outdir=m5out-paging-timing tests/gem5/x86_paging/config.py --cpu timing
build/X86/gem5.opt --outdir=m5out-paging-o3 tests/gem5/x86_paging/config.py --cpu o3
```

A complete pass reports `PAGING RESULT: m5_fail instruction encountered code=0`.
The fail pseudo-operation is deliberately used to transmit a numeric result;
the Python harness rejects every nonzero result and simulation timeout.
A shared I/D TLB ensures data fills test cached execute permissions. Memory
requests use a Classic crossbar and SimpleMemory. Add `--caches` to exercise
coherent CPU and walker caches. The standard-library configurations use
independent I/D TLBs:

```
build/X86/gem5.opt --outdir=m5out-paging-ruby tests/gem5/x86_paging/ruby.py --cpu timing
build/X86/gem5.opt --outdir=m5out-paging-classic tests/gem5/x86_paging/ruby.py --cpu o3 --classic private-l2
```

Ruby uses MESI Two Level; Classic accepts `l1`, `private-l2`, or `shared-l2`.
`ruby.py` accepts `atomic`, `timing`, `minor`, and `o3` (except Atomic with
Ruby). Ordinary paging guests remain single-core; the peer fixture and
`vmx_migrate` guest explicitly select two cores.

`ruby.py --cpu timing --classic l1 --guest vmx_migrate` starts the second CPU
through INIT/SIPI. CPU 0 launches and clears a VMCS; CPU 1 loads the same
physical region, checks retained fields and clear launch state, launches it,
then clears it for migration back to CPU 0. CPU 1's VMXOFF must not release
CPU 0's separate active VMCS. The EPT suite runs this on all four CPUs with
Classic L1 and on Timing with private/shared L2 and MESI Two Level. Add
`--vmx-root-checkpoint` to save between migrations, then `--restore PATH` to
verify that both cleared and active VMCS records survive. CPU 1 quiesces
across that checkpoint; its scheduled System wakeup must still fire on restore.
Components are
stored once per System; current pointers and VMX execution remain per CPU.
The entry regression separately switches Atomic→Timing, Timing→O3 and
O3→Atomic at its root-mode marker to check same-logical-CPU ownership.
As before, the VMCS body is opaque simulator state accessed through VMREAD/
VMWRITE, not a guest-readable byte layout. This does not implement ordinary
RAM copying of opaque VMCS bodies or active-EPT checkpointing.

Add `--guest legacy` to either configuration for 32-bit non-PAE/PSE positive
translation tests: 4 KiB indexing, 4 MiB upper-half offsets, and A/D updates.
Legacy error-code exception delivery is unimplemented in gem5, so this guest
does not claim negative permission/reserved-fault coverage.

`--guest pae` exercises retained legacy PAE PDPTE registers: all four slots,
same-value CR3 reloads, CR0.PG/CD/NW and CR4.PAE/PGE/PSE transitions, legal
ignored bits, and retaining the old root after its backing memory changes.
CR0.WP changes and INVLPG must not reload the registers. The runner also
checkpoints, restores, and switches CPUs at a marker where the retained values
deliberately differ from memory. Use `--guest pae --pae-checkpoint` to save at
that marker, or `--guest pae --switch-to o3 --caches` to switch there.
Invalid present PDPTEs are checked through the real ISA installation function
and pure validation tests, including validation of all four entries before
changing state. Architectural legacy #GP delivery remains unsupported, so
these checks inspect returned faults rather than executing their handlers.
Old checkpoints active in legacy PAE without retained PDPTE state are rejected.

`--fixture` instead suspends the CPU and drives its real MMU and walker ports.
It checks returned faults without invoking them, covering user/supervisor
restrictions in long, PAE, non-PAE, and PSE modes; PAT; functional no-side-effect
behavior; cache-clean callbacks; and PCID tags. A port interposer injects
descriptor replacements, retries, and invalidation during outstanding work.
Use `--cpu atomic` or `--cpu timing`; `ruby.py --cpu timing --fixture` selects
the Ruby transport. This fixture complements the CPU-executed guests.

`ruby.py --cpu timing --fixture-peers` adds a second CPU walker. The fixture
holds one walker's leaf update while the other walker sets A/D through its
own coherent port, then verifies that the old conditional update fails and
rewalks without losing dirty or software bits. Add `--classic l1`,
`--classic private-l2`, or `--classic shared-l2` for Classic coherence.

The shared transport and lifecycle extensions run separately from the
CPU/paging measurement set:

```
python3 tests/gem5/x86_paging/run.py --transport-only --outdir m5out-paging-transport
```

This runs uncached/cached Classic, the three standard Classic hierarchies,
and Ruby MESI Two Level. `--transport` on either configuration enables the
additional cases. They exercise independently admitted physical clients on
the same endpoint, callback reentry, cancelled conditional updates, functional
translation while requests are queued, acceptance-time register/request/APIC
snapshots, and ten-request squash batches at read/update rejection and response
boundaries. Standard-library fixtures have independent I/D walkers. Drain must
retain requests until their callbacks/responses retire. These tests exercise
the physical transport interface; actual nested EPT continuations remain EPT
implementation work.

The memory-backed EPT walker has an isolated atomic/functional/timing fixture:

```
python3 tests/gem5/x86_paging/run.py --ept-only --outdir /tmp/ept-walker-tests
```

It runs with and without a Classic walker cache, in atomic and timing system
configurations. Atomic configurations compare atomic and functional results
for all maintained scenarios; timing configurations replay the same
scenarios asynchronously and compare against their functional results.
Functional lookups must leave simulated time and table contents unchanged.
Tables are initialized by the fixture, then every EPT entry is read as an
eight-byte physical request through the existing `PagingPort` and memory
hierarchy. Tests cover four- and
five-level walks, 4 KiB/2 MiB/1 GiB leaves, permission accumulation, violation
versus misconfiguration ordering, leaf attributes, UC/WB requests, unchanged
tables, physical read errors, and exact accumulated atomic memory latency.
Invalid inputs, including EPT A/D without its capability bit, fail before
any memory request.
Legal 52-bit GPAs outside a four-level EPT's range return EPT violation with
zero permissions and no memory requests, including with A/D enabled. Separate
`--physical-bits 52 --guest ept_entry` CPU runs check read, write and fetch
exit delivery for GPA bits 48 through 51 on all four CPU models.

The same suite runs `vmx_address` at MAXPHYADDR 32/40/48/52 on all four
CPUs. It checks ignored CR3 low bits, MOV CR3/exit/resume, correct early
host versus late guest failures, and reserved VMX region addresses. The
52-bit configuration adds real high RAM: CPU stores initialize its VMX
regions and page-table roots through a low virtual alias, then actual VMX
instructions and host/guest walks use their high HPAs. Root-mode checkpoint
restore preserves these addresses; narrowing MAXPHYADDR explicitly rejects
the incompatible saved pointers. No functional-memory initialization or
address remapper substitutes for high RAM. Minor honors non-speculative
memory micro-ops at its early-issue boundary, so a rejected VMX pointer cannot
issue its physical header read before the validation branch commits.
Returned HPAs deliberately lie outside fixture RAM to verify that the walker
does not access translated data. Additional timing cases exercise retries,
cancellation before admission, at rejection and after issue (including a
failed response), functional lookup while a timing read is queued, independent
EPT roots with different UC/WB attributes, and callback reentry. They verify
one outstanding read per lookup, exactly-once completion, unchanged tables,
response-driven completion time and release of callback-held state after
retirement. Cancellation of an issued read waits for its response; it does
not withdraw the packet from memory.

Focused EPT A/D cases enable EPTP bit 6 and issue real eight-byte conditional
updates at the entry HPAs through `PagingPort`. They check accessed bits at
every used valid level and dirty bits only on allowed leaf writes, including
large pages and five-level walks. Exact word comparisons check that addresses,
permissions, software and ignored bits survive. A changed entry fails its
compare and restarts at the captured root; replacement cases also revoke root
write permission to detect stale accumulated rights. Tests cover already-set
bits, absent/malformed/denied entries, failed updates, retry and cancellation.
An issued update can commit despite cancellation or an error response;
rejected cancelled updates cannot. Functional walks remain read-only.

The `ept_entry` guest runs dirty and clean-resident host-written tables with
guest and EPT A/D initially clear. It compares complete descriptors after
updates, including software bits. Standard Classic hierarchies use their
existing coherent MMU caches; MESI Two Level uses its sequencer endpoints.
Two-context EPT fixtures replace observed descriptors using coherent peer
`WriteReq`s before the conditional update retries. This checks real coherent
replacement, not a concurrently retiring second CPU store.

Raw `SwapReq` traffic cannot be forwarded to Classic cache snoop ports.
Connect walkers to the CPU side of a coherent cache, as the standard x86
hierarchies already do. The crossbar rejects incompatible atomic and timing
requests with `unsupported raw SwapReq snoop`, before forwarding. Direct
uncached-memory paths with no snoop destinations remain valid. UC requests
retain their attributes. Typed uncached RAM updates through coherent caches
acquire the authoritative line without allocating it, preserve neighboring
bytes, and complete after a real memory write acknowledgement. Classic does
this at the point of coherency; MESI Two Level uses its existing L1/directory
path. Paired locked reads retain ownership until their matching writes, even
for failed CMPXCHG. Typed uncached accesses explicitly reject other Ruby
protocols and LL/SC instead of falling back to cacheable transactions.
The focused suite includes filtered and broadcast negative-topology tests;
only the specific diagnostic counts as the expected failure.

EPT final accesses combine captured CR0.CD, EPT leaf type/ignore-PAT and the
guest PAT selector. Each guest descriptor access resolves its own PWT/PCD
attributes; raw EPT accesses use captured CD and EPTP. Requests retain the
exact UC/WC/WT/WP/WB type. UC/WC bypass caches; WT/WP writes use invalidating
write-around. Tests perform real final reads/writes and coherent readback,
raw and conditional swaps, and a paired uncached RMW with a blocked peer and
an independent A/D update. The native guest repeats with both live CD values
and executes locked ADD and successful/failed CMPXCHG. The transition guest
checks all PAT byte positions reject reserved encodings with #GP(0), without
changing PAT, and accepts each legal encoding. These are correctness checks,
not a calibrated WC-combining, non-WB throughput or bus-lock timing model.
Accepted locked reads require matching writes; arbitrary mid-instruction
checkpoint or abort is not a supported boundary. The corrected Ruby L1
indexing also changes measurement baselines: a 64-byte line starts set
indexing at address bit 6, not bit 64.

The same suite runs `vmx_nmi`, built from the existing VM-entry guest helpers:

```
build/X86/gem5.opt --outdir=/tmp/vmx-nmi tests/gem5/x86_paging/config.py --cpu o3 --guest vmx_nmi --caches
```

AtomicSimple, TimingSimple, Minor and O3 execute native APIC self-NMIs and
VM-entry NMI injection, blocked second NMIs, a fixed interrupt passing a
blocked NMI, successful IRET, intercepted memory #PF/non-memory #GP, and
accepted #GP delivery. Runs repeat without EPT, with EPT, and with EPT A/D.
EPT-denied IRET stack reads check saved NMI blocking and qualification bit 12;
misconfiguration, ordinary loads and pre-IRET fetch faults check that the bit
is not fabricated. A branch around IRET guards wrong-path state changes;
this alone is not proof that a particular predictor speculated that path.
The guest supplies accessed GDT descriptors instead of relying on missing
segment accessed-bit emulation. NMI exiting remains unadvertised and its
rejection is checked explicitly; virtual NMIs remain unsupported.
IRET's added lifecycle micro-op and ordering can change measurement counters;
capture fresh provenance and regenerate affected no-EPT signatures.

The same suite also calls the public MMU atomic, functional and timing APIs
with a suspended CPU and a captured EPT configuration. Guest virtual addresses,
guest physical addresses and backing host physical addresses all differ.
Guest table pages use separate 4 KiB EPT mappings; the final data page uses
a 2 MiB EPT mapping. Successful translations are followed by real byte reads
or writes through `PagingPort`, including execute-mode instruction-byte reads.
Cold and warm I/D TLB cases verify that cached entries retain GPAs and still
apply EPT permissions and HPA remapping on each final access. Functional cases
must preserve guest A/D bits, EPT tables and simulated time.
With EPT A/D enabled, normal guest page-table reads require EPT write
permission and dirty their EPT leaf even when guest A/D bits are already set.
The tests check both read/write qualification bits on denial, combined guest
and EPT A/D updates, and a warm-TLB final write setting the EPT data leaf's D
bit without rewalking guest tables.

Fault cases inspect the VM-exit fault's reason, qualification, GPA and GLA,
including table reads and A/D writes at each guest paging level, a separate
dirty-bit update after a read-filled TLB entry, inherited EPT restrictions,
read-modify-write access, and guest page-fault priority. A replaced guest leaf
must fail its conditional update and rewalk without losing D or software bits.
Timing cases inject retry, squash and invalidation during nested table reads,
A/D lookups, conditional writes and final lookups on cold and warm TLB paths.
They check exactly-once completion and drain ownership, including cancellation
before admission and cancellation racing a failed memory response. An issued
conditional write may update memory before cancellation; a rejected write must
not. Retry cases also change the live EPT state and capabilities to verify that
in-flight work uses its captured context.

The suspended-CPU fixture seeds private EPT state and restores it and the
capability MSR after each test. It isolates MMU faults and lifecycle behavior;
it does not replace architectural VM entry/exit coverage.

The same `--ept-only` suite also runs `ept_entry.elf` on AtomicSimple,
TimingSimple, Minor and O3 with Classic caches. This is a second build of the
existing VM-entry guest, not a new fixture: real VMLAUNCH/VMRESUME captures
EPTP, real guest fetches/loads/stores use distinct GVAs/GPAs/HPAs, and VMREAD
checks exits 48/49, qualification, GPA, valid GLA and saved guest RIP. It
rejects an invalid EPTP before launch, repairs mappings and resumes faulting
instructions, checks guest paging A/D update failures, then verifies successful
VMCALL exits. It repeats with EPT A/D off/on and different roots, checks actual
guest/EPT A/D changes and untouched neighboring data, and finally disables EPT
on resume. No test-side capability override or private-state seeding is used
by this guest.

Entry/exit instructions squash younger work after the transition so O3 cannot
reuse bytes fetched with the previous host/guest translation context, even
when its branch-target prediction was correct. The existing VM-entry trace
also checks this flag without changing the configured execution latencies.
O3 discards its virtual-address-tagged byte buffer on traps and squash-after
redirects; ordinary branch redirects retain it. Refetch may change total cycle
counts even though the instruction's configured `opLat` is unchanged.

The advertised profile is deliberately limited to four-level WB EPT tables,
4 KiB EPT leaves and optional A/D updates, with IA-32e guests and 64-bit hosts.
INVEPT, VPID, five-level/large-page EPT advertisement, active-EPT checkpoints,
event-vectoring fault coverage and a Linux/KVM boot remain outside this patch.

The native VMX operand guest runs independently of VM entry/exit and EPT:

```
python3 tests/gem5/x86_paging/run.py --vmx-operands-only --outdir m5out-vmx-operands
```

It covers VMXON, VMCLEAR, VMPTRLD, VMPTRST, VMREAD and VMWRITE with actual
register/memory operands on AtomicSimple, TimingSimple and O3, plus timing/O3
Ruby MESI Two Level. Checks include indexed/RIP-relative addressing, high
64-bit field values, split-page success/faults, unchanged flags on operand
faults, unsupported/read-only fields, and precheck-versus-operand fault
priority. Advertised EPTP, secondary controls and guest-physical exit fields
are accessible even while EPT is disabled. This is operand execution coverage;
the separate entry guests cover VM entry/exit.

The VMX MSR-transition regression runs separately:

```
python3 tests/gem5/x86_paging/run.py --vmx-msrs-only --outdir /tmp/vmx-msrs
```

It exercises entry-load, exit-store, and exit-load lists with real guest
memory on Atomic, TimingSimple, Minor, and O3, plus timing/O3 under Ruby.
Checks include zero counts, alignment/address-range failures, ordered
duplicate MSRs, preserved store headers, entry failure at later items,
partial progress, guest-state and launch-state preservation, and host-list
recovery without guest stores after late entry failure. The same guest also
checks 512-entry lists, TSC side effects, EFER.LMA preservation, legal FS/GS
stores, and host-physical list access independent of EPT permissions.

Abort cases reuse the existing INIT/SIPI bootstrap. A second CPU verifies
indicator 1 for exit-store failure and 4 for exit-load failure, including
host-list failure during late VM-entry recovery. It checks earlier/later
store values and proves that NMI, INIT, SIPI, SMI, and fixed interrupts cannot
restart the aborted CPU. Other CPUs continue; an abort does not terminate
the simulator. The observer repeats those wakeups across drain/resume;
the harness records CPU 0's instruction count before draining and checks
that it stays unchanged afterward. Store-abort and load-abort cases also
checkpoint and restore on all four CPU models.

Checkpoint cases leave a timed-quiesce event pending by waking CPU 0 early
with a fixed interrupt before inducing the abort. The harness checks that
the original timer is still pending in the checkpoint, runs beyond its
deadline in both the source and restored simulations, and verifies that
CPU 0 remains stopped. This covers a simulator wakeup path separate from
the local APIC. These 42 cases use one hardware thread per CPU.

Real hardware requires RESET to recover from a VMX abort. Complete CPU and
local APIC RESET recovery is unsupported here. gem5 represents abort
shutdown with its halted thread status and a persistent VMX-abort flag;
the tests cover shutdown, drain, and checkpoint persistence, not recovery.
INIT is not used as a substitute for RESET.

`VmxState::serialize()` writes `vmxAborted` alongside VMX operation and
current-VMCS state; `unserialize()` restores it (older checkpoints without
the field default to false). The CPU separately checkpoints its halted
thread status. Active EPT guest checkpointing remains unsupported; a VMX
abort clears the active EPT context before entering shutdown.

The implementation follows Intel SDM September 2026 rev. 093, Volume 3C
29.2.1.2-3 (29-5/29-6), 29.4 (29-19/29-20), 29.8 (29-28/29-29), 30.4
(30-29), 30.6 (30-33/30-34), and 30.7 (30-34/30-35), plus Volume 3D A.6
(A-7). `IA32_VMX_MISC[27:25]=0` recommends 512 entries per area; it does not
disable lists or impose an architectural 512-entry count check. List memory
uses coherent functional host-physical requests at the serialized VMX
transition, not guest paging or EPT; list-access latency is not modeled.

The focused VM entry regression adds a minimal no-EPT launch/resume/VMCALL
round trip, plus #UD, VMfailInvalid and VMfailValid checks for both entry
instructions:

```
python3 tests/gem5/x86_paging/vmresume.py --outdir /tmp/vmresume-tests
```

It checks architectural behavior on AtomicSimple, TimingSimple and MinorCPU,
then O3 with its production defaults and independent synthetic launch/resume
`opLat` values of 1, 21 and 41. The O3 trace checks both operation classes,
existing serialization/control flags, exact issue-to-execution intervals,
two successful launches and four successful resumes. The guest checks exit reason,
saved RIP and instruction length, and a guest-memory counter detects skipped
or repeated execution. A failed second launch must preserve launch state so
subsequent resumes still succeed. After the ordinary round trips, a second launch
injects #UD and a resume injects #GP with an error code. The handlers verify the
saved guest RIP, status flags and error code and exit directly through VMCALL;
the normal guest entry must not run before either handler. Clearing injection
then exercises ordinary resume again. This guards O3's executing-instruction
PC redirect as well as the shared ROM delivery path. These focused injection
checks do not cover IRET, all event types or EPT.

The same runner also executes `vmx_transition.elf`, a separate build of the
shared VM-entry setup, on all four CPU models with Classic caches. It ports
the Linux VMX modules' distinct coverage: different host/guest mappings,
non-exiting guest CR3 changes, guest-stack use, CR0 masks/read shadows and
CLTS interception, CR3-load exit metadata, intercepted #PF with unchanged
CR2, GETSEC/XSETBV #UD priority, early-entry failure atomicity and late-entry
failure field/launch-state preservation. It checks VMCS revision handling,
the advertised VMX/EPT capability MSRs and rejected writes to read-only MSRs.
It does not change the latency guest's fixed instruction counts.

Secondary-control and EPT/VPID capability MSRs are now mapped for real RDMSR
accesses and reject WRMSR with #GP. Intercepted control-register operations
return the existing VM-exit fault: the CPU squashes younger guest work before
switching to host execution, rather than letting guest instructions run after
an execute-time context change. CLTS and CR3-load cases guard this on O3 too.

The timing transition case checkpoints at an explicit guest marker while VMX
root operation and a current VMCS are active, then completes normally. A fresh
simulator restores that checkpoint and repeats the remaining checks, including
the current VMCS pointer, a full-width saved field and successful VM entry.
This is root-mode checkpoint coverage, not active-EPT checkpoint support.
For a focused manual run, use `config.py --guest vmx_transition --cpu timing
--caches --vmx-root-checkpoint`, then `--restore <outdir>/checkpoint` instead
of `--vmx-root-checkpoint`. Failure codes 200--219 identify capability/MSR
checks; 220--254 identify transition, revision and checkpoint checks.

The Linux harness in `tests/gem5/vmx` is retained until its replacement
coverage has been reviewed; it is not removed by this coverage-port patch.

CI builds the disk-free guests before compiling gem5, so guest C/assembly
errors fail early rather than preventing every regression after a long build.

All four CPU models run the same guest, including the pre-VMXON #UD checks
for VMRESUME, VMLAUNCH, VMCALL and VMXOFF, plus a UD2 macro-op fault. Minor's
trace checks that each VMX opcode faults exactly once, guarding against
reexecuting it instead of dispatching exception-ROM microcode. The guest
checks the delivered vector, return to the probe and preserved status flags.
This is focused exception coverage, not a complete VMX exception suite.
Minor also dispatches ROM after an instruction-fetch #PF, without requiring
bytes from the faulting PC. A byte-free continuation uses the normal pipeline
buffers and backpressure; ROM completion redirects normal instruction fetch
to the handler. The handler's code/data accesses still use the real MMU and
memory ports. The two Minor paging matrix cases guard this path.

The configurable latencies target O3. Its default x86 `VmxResumeUnit` and
`VmxLaunchUnit` are separate non-pipelined units with **uncalibrated** one-cycle
`opLat` defaults. The two `opLat=1` lines marked `Skylake` in
`src/cpu/o3/FuncUnitConfig.py` are the calibration points. Replace those values
with calibrated execution costs in simulated CPU cycles, excluding measurement
overhead and costs already modeled by gem5. Do not change the synthetic test
values; the default-case checks read back the configured production latencies.

This config exposes `--vmresume-latency N` and `--vmlaunch-latency N` for
per-run O3 overrides. MinorCPU's default miscellaneous unit recognizes both
operation classes at its existing one-cycle latency; this is compatibility,
not a Skylake timing model. Custom functional-unit pools must support both
classes. AtomicSimple and TimingSimple do not use these O3 latencies.
Each opcode currently has one execution latency for all outcomes, including
failures; VMCALL timing is unchanged. These settings reuse O3's existing
scheduler. Hardware calibration and outcome-dependent timing remain future work.

The separate debugger test sends real GDB remote-protocol packets over a local
Unix socket. It checks nonidentity data, successful cross-page reads, a missing
second page, an inaccessible interior between mapped endpoints, overflowing
ranges, and unchanged A/D bits after debugger reads:

```
python3 tests/gem5/x86_paging/gdb.py --cpu timing
```

It also accepts `atomic` and `o3`. The required CI job runs all three.

An optional Linux/Intel host differential probe checks page-fault read/write
and fetch classification:

```
make -C tests/gem5/x86_paging host_faults
tests/gem5/x86_paging/host_faults
```

It skips non-Intel hosts (status 77) and does not require root. It deliberately
does not compare the present bit for `PROT_NONE`, whose PTE encoding is chosen
by the host kernel. This is limited fault-classification evidence, not a
hardware differential EPT suite.

To drain during execution, checkpoint, continue, and restore independently:

```
build/X86/gem5.opt --outdir=m5out-paging-drain tests/gem5/x86_paging/config.py --cpu timing --caches --checkpoint-at 6025000
build/X86/gem5.opt --outdir=m5out-paging-restore tests/gem5/x86_paging/config.py --cpu timing --caches --restore m5out-paging-drain/checkpoint
```

Use the same ELF and configuration for restore. New walker caches change the
SimObject graph of the three standard Classic configurations; an old checkpoint
without those caches is not directly interchangeable with the new topology.

The runner also switches AtomicSimple to TimingSimple, TimingSimple to O3,
and O3 to AtomicSimple. Use `--switch-to` and `--switch-at` with `config.py`
to select a switch explicitly. `--pcid` enables a test-only CPUID profile for
PCIDE transition and CR3 no-flush operand checks; the default profile is unchanged.

Failure codes: 10–23 cold NX; 30–43 NX data read; 50–63 warm NX; 70–79 read and
A; 80–89 D; 100–113 address width; 120 large-page alignment; 121–122 restrictive
PDE/write and D; 123–125 NXE/reserved and nonpresent priority; 126 canonicality;
130–134 functional nonidentity read/write with no A/D changes; 135 ordered
source load before functional export; 140–143 INVLPG
permission and PFN replacement; 150–151 EFER.NXE changes; 160 unsupported
PCIDE; 161–176 CR3 reserved address bits; 177 ignored low bits; 178–181 PCIDE
transition and no-flush operand semantics; 182 clearing PG in 64-bit code;
190–195 global-page invalidation through CR3, INVLPG, and CR4.PGE; 200–207
CR0.WP changes on warm translations. Code 255 means an unexpected exception.

Successful runs also verify the bytes in `functional.bin`. Failed checks write
`failure.bin` containing seven little-endian 64-bit words: check number, fault
error code, vector, PML4E, PDPTE, PDE, and PTE. Checkpoints and traces belong in
the output directory, not in the source tree.

The baseline at `cfda3cfabe` fails code 50. See
[the audit and remaining release gates](../../../docs/x86-paging-ept-status.md)
for coverage limits. This is a prerequisite paging suite; it does not claim
EPT coverage.

`se.py` runs two O3 SMT processes whose IDs differ by 4096 and whose ELF
virtual layouts match. Each must observe its own code/data and produce its
own expected output. The pre-repair cache reduced both IDs to the same PCID;
the regression reproduced incorrect data in both processes. This is SE SMT
coverage; full-system O3 currently rejects multiple hardware threads.

## Combined guest and EPT translation measurements

```sh
scons build/X86/gem5.opt build/X86/arch/x86/combined_tlb.test.opt -j5
build/X86/arch/x86/combined_tlb.test.opt
python3 tests/gem5/x86_paging/run.py --combined-only --outdir m5out-combined
```

`--combined-entries N` sets the number of fully associative LRU entries
per x86 TLB object. The default is zero. `config.py` shares one object
between instruction fetches and data accesses. A usable hit completes inline
by default. `--combined-hit-cycles N` delays a timing hit by N CPU cycles.
Misses and
permission or dirty fallbacks start their usual paths immediately. Atomic
and functional translation keep their synchronous behavior. Architectural
invalidations conservatively discard combined translations. The benchmark
keeps EPT mappings static while the guest runs. Its research reset drains
the machine and invokes `flushTLBs()` on the participating CPU. Apply this
flush to every participating CPU if extending the experiment to more cores.

The atomic and timing fixtures compare accepted descriptor packets with
independent port observations and check the byte returned by the final
load. With A/D preset and four-level, 4 KiB EPT mappings throughout, a
cold 4 KiB guest load reads 4 guest and 20 EPT descriptors. Repeating it
with only the guest TLB warm requires 0 and 4. A usable combined entry
requires 0 and 0. A cold 2 MiB guest mapping requires 3 and 16. Separate
VM-entry runs execute a split two-byte load, revoke access to the second
subpage, and compare the bytes, faulting GPA and exit qualification at zero
and 64 entries.

The TimingSimple benchmark runs the same 4,096 dependent loads for each
configuration. The seeded shuffle visits 16, 32, 63, 64, 65 or 128 data
pages. The loop also needs an instruction translation in the shared TLB.
The 63- and 64-page cases straddle the 64-entry combined cache's effective
data capacity. Split-load guests check the returned bytes and exit metadata
on AtomicSimple, TimingSimple, Minor and O3.

For the original comparison, keep the guest TLB at 64 entries and add zero
or 64 combined entries. For a fixed budget of 128 translation entries,
compare `native-128` and `ept-0-128` (128 guest entries) with `ept-64`
(64 guest and 64 combined). These budgets count entries. The two entry
formats store different fields and may occupy different silicon areas.
`ept-64-delay2` repeats the latter configuration with two extra CPU cycles
per usable timing hit as a sensitivity check.

The guest verifies the links before measurement and checks a rolling
checksum afterward.
The harness drains at the start marker and flushes translations once.
Memory caches retain their warm-up state, and all later laps retain
translation state. Register-only instructions at the markers allow the
CPU to drain without consuming a loop load or a result store.

`measurements.json` records simulated ticks, both capacities, their sum, hit
cycles, loop fingerprints and counters from the measured interval. `combined.readHits`
counts data reads and `combined.executeHits` counts fetches. Guest TLB hits
count accesses that reach the guest TLB. Descriptor reads, capacity
evictions and timing-walk totals include instruction and data translations.
A/D update requests and rejected sends have separate counters. Per-case
simulator commands, logs and full statistics are in the same output tree.

### What happens at the 64-entry boundary

These TimingSimple runs at `fd1bf322a4` used a shared instruction/data TLB,
a 2 GHz CPU and 4,096 dependent loads. Each size produced the same checksum
across all six configurations. All three tick columns below use EPT and a
budget of 128 translation entries.

| Data pages | Combined data hits¹ | Guest data hits¹ | Ticks, 128 guest | Ticks, 64+64¹ | Ticks, 64+64 with 2-cycle hits |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 63 | 4,033 | 0 | 94,345,000 | 36,710,500 | 65,322,500 |
| 64 | 0 | 4,032 | 94,510,000 | 44,935,000 | 69,514,000 |
| 65 | 0 | 0 | 96,552,000 | 514,692,000 | 539,271,000 |

¹ The 64+64 configuration has 64 guest and 64 combined entries. These hit
counts come from its zero-delay run. At 63 data pages the loop's code page
and all data pages fit in the combined cache. At 64, combined data hits
disappear, but the guest TLB still serves 4,032 data reads. At 65, both
levels miss on every data read, and the 128-guest-entry control is faster.
The delay applies to instruction hits too. At 64 pages the 24,579 combined
instruction hits account for all 24,579,000 extra simulated ticks.

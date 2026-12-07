# VMX research checkout consolidation

The local source was inspected against the published default and the
published hierarchy on December 7, 2026. No checkout or result archive was
removed. The shared ancestor of this integration is the fork's
ept-bootstrap starting revision 03054e886a; the banked hierarchy is based
on f1889a6b38, whose local tip differs from the published ff34dc85f9
only in the paging README and ignore file.

## Included

- Four hierarchy commits: configurable banks, native STLB, guest-stage
  reuse under EPT, final-translation cache.
- The LTR, SYSCALL/SYSRET and descriptor-table-width fixes used for the
  separately verified stock Ubuntu boot on the banked configuration, with
  VMREAD/VMRESUME segment-state regression source.
- User-mode EPT data-read probe and successful data-read walk counters.
  The banked walk counter excludes hits that produced no page-table walk;
  existing legacy completion and aggregate timing counters keep their prior
  scope.
- Linux/VMX calibration source, capacity-sweep replay source, and diskless
  monitor demo. Generated images, logs, results and binaries remain out of
  Git. Historical results identify their original executable and config.

## Kept separate

- The published reset thread (61f5678818) is based on a different upstream
  revision and intentionally tests an unsupported local APIC RESET panic.
  Do not wholesale merge its CPU reset hook into the VMX reset/abort
  path. The older dirty reset prototype is preserved in its own checkout.
- The older develop-sync walker change is formatting-only. The legacy
  VMCALL fault-priority fix 8d24a798d0 is already in the default ancestry.
- The local Alder Lake profile and hardware measurements are an i9-only
  calibration target, not the default VMX timing. The draft locality sweep,
  machine/editor settings, manuscript, and experiment outputs stay local.
- S64, learn-gem5 and VT-x-timing are separate projects; not merged.

## Baseline labels

Use reproducibility tags for frozen checkpoints, not a branch per runtime
configuration. Suggested historical source tags after review: vmx-no-ept
(candidate c44525870f, locally retained), vmx-ept-cacheless, and
vmx-ept-caches-v1. When the same source supports both cache modes, share
one source tag and record each runtime configuration, flags and outputs
separately. Keep published branches until their tips are backed up and
their disposition is approved.

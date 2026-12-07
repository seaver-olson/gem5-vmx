# Alder Lake P-core profile

Base: seaver-olson/gem5-vmx `x86-tlb-hierarchy` at
`ff34dc85f93743a1db299156e76a6d7a6777fa55`. The existing default and
Skylake profile retain their geometry. No VMX instruction, capability, EPT
walk, or exit changes. This is one active Golden Cove thread, not a model
of the E-cores or of two active SMT siblings.

Source: [i9-12900K hardware dump](https://instlatx64.github.io/InstLatx64/GenuineIntel/GenuineIntel0090672_AlderLake_01_LC_BC_CPUID.txt),
logical CPU 0, leaf 1AH core type 40H and leaf 18H subleaves 1–8.
[Intel's CPUID field definitions](https://cdrdv2-public.intel.com/843860/architecture-instruction-set-extensions-programming-reference-dec-24.pdf).
These are same-model data; confirming the owner's CPU requires a native,
P-core-pinned CPUID dump.

| Structure | Sets x ways | Page sizes |
|---|---:|---|
| L1I | 32 x 8 | 4 KiB |
| L1I | 4 x 8 | 2 MiB / 4 MiB |
| L1D | 16 x 4 | 4 KiB |
| L1D | 8 x 4 | 2 MiB / 4 MiB |
| L1D | 1 x 8 | 1 GiB |
| Unified STLB A | 128 x 8 | 4 KiB / 2 MiB / 4 MiB |
| Unified STLB B | 128 x 8 | 4 KiB / 1 GiB |

Both STLB structures accept 4 KiB. This profile selects a single home using
4 KiB VPN bit 7: for default VPN indexing, consecutive pages stripe in
128-page chunks across the two 128-set banks. An existing entry refreshes
in its home and only its home is touched for replacement. Larger pages
have one eligible home. Bank placement, LRU, and all latencies are model
choices, not Intel disclosures. A 2,048-entry physical budget does not
guarantee 2,048 usable entries for every address stream or mixed page size.
The existing DTB also serves writes: the CPUID load-bank geometry is
modeled, but the separate 16-entry store-only structure is not.

`--caches` sets 32 KiB/8-way L1I, 48 KiB/12-way L1D, and 1,280 KiB/10-way
private L2; lines are 64 bytes. The walkers connect to the L2 input by
default with this cache profile, not to a claimed Intel paging-structure
cache. Memory, latency, and cache pipeline/MSHR settings remain illustrative.
No EPT cache geometry is inferred from CPUID.

## Smoke test and evidence

From the repository root with a built X86 binary:

```sh
make -C tests/gem5/x86_paging translation_study.elf
out=$(mktemp -d)
build/X86/gem5.fast -d "$out" tests/gem5/x86_paging/config.py \
  --tlb-profile alder-lake-p --cpu timing --caches \
  --guest translation_study --benchmark-pages 64
python3 tests/gem5/x86_paging/alder_lake/verify_geometry.py "$out/config.ini" --caches
```

Use a second fresh outdir and add `--benchmark-native` for the native arm.
These checks compare emitted gem5 geometry to raw CPUID entries. They
do not demonstrate calibrated hit/walk latency, or reproduce a high-capacity
knee: the existing embedded pointer-chase fixture is limited to 128 pages.

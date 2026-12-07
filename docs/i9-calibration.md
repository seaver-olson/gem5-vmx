# i9 calibration worktree

This is a single Golden Cove P-core calibration candidate, not a calibrated
12900K model. The default VMX behavior and original measurements are unchanged.

Local inputs are under .calibration-inputs and are intentionally untracked.
i9_reference.py verifies each hardware summary against its bundle manifest.
The optional STLB starting point is seven simulated CPU cycles per STLB probe:
the round-to-nearest difference of 12.006447 vs. 5.003319 native core cycles
per dependent load. Nearly every 128-page load hit the STLB and the 64-page
case rarely did; median completed walk count was zero in both. That
difference is only a starting guess. It includes any remaining pipeline
and cache effects and is not a direct measurement of a TLB probe.
Use the zero-delay geometry as a control. Do not use KVM exits, mixed EPT,
or guest-PMU-unavailable counts as hardware instruction latencies.

The experiment uses the original hash-checked kernel and embedded ELF,
64/65 and 128-page cases plus larger holdouts, seed 1, and 65,536 dependent
loads. The hardware timing run used the same loop with an extra timer
wrapper, so that ELF is not byte-identical to the original gem5 one.
The i9 option uses the single-thread P-core TLB geometry and private
32 KiB L1I, 48 KiB L1D, and 1280 KiB L2. It does not yet calibrate LLC,
DRAM timings, CPU frequency, or standalone VMX operations.

After a fresh X86 build, run both arms. Use separate output paths for
the geometry and timing-seed runs. Start with 64/128 to establish paths
before examining the 65-page case or the larger holdouts.

    cal=tests/gem5/x86_paging/calibration
    inp=.calibration-inputs
    make -C "$cal/monitor"
    eval_set="--pages 64 65 128 --loads 65536 --seed 1"
    build/X86/gem5.opt -d results/i9-native "$cal/gem5_linux.py" \
        --cpu o3 --tlb-profile alder-lake-p --kernel "$inp/vmlinux" \
        --i9-reference "$inp/i9-reference.json" \
        --seed-stlb-from-reference $eval_set
    build/X86/gem5.opt -d results/i9-ept "$cal/gem5_linux.py" \
        --cpu o3 --tlb-profile alder-lake-p --kernel "$inp/vmlinux" \
        --i9-reference "$inp/i9-reference.json" \
        --monitor "$cal/monitor/monitor.elf" \
        --seed-stlb-from-reference $eval_set
    python3 "$cal/compare_i9.py" --reference "$inp/i9-reference.json" \
        --native results/i9-native/results.jsonl \
        --nested results/i9-ept/results.jsonl

The 64-page path gate expects a near-L1-hit-only native result. The 128-page
gate expects many STLB hits and few walks. The initial gate thresholds
(seen in compare_i9.py) are tolerances, not Intel specifications. Do not tune
latency before matching those paths, and do not fit to the holdouts.
Fit native cycles first; only then assess EPT-minus-native in ns at an
explicit simulated clock. By default, the existing 3 GHz simulation clock
is retained and must not be interpreted as the measured turbo frequency.

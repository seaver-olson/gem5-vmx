# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause
"""Measure warm Linux dependent loads on one simulated x86 core."""

import argparse
import hashlib
import itertools
import json
import re
from pathlib import Path

from monitor.configuration import (
    configure_ept,
    reserve_monitor_memory,
)

import m5
from m5.objects import NULL

from gem5.components.boards.x86_board import X86Board
from gem5.components.cachehierarchies.classic.private_l1_private_l2_cache_hierarchy import (
    PrivateL1PrivateL2CacheHierarchy,
)
from gem5.components.memory import SingleChannelDDR3_1600
from gem5.components.processors.cpu_types import CPUTypes
from gem5.components.processors.simple_processor import SimpleProcessor
from gem5.isas import ISA


class AlderLakeCalibrationCaches(PrivateL1PrivateL2CacheHierarchy):
    """Single-core geometry; timing is a model starting point, not fitted."""

    def __init__(self):
        super().__init__(l1i_size="32KiB", l1d_size="48KiB", l2_size="1280KiB")

    def incorporate_cache(self, board):
        super().incorporate_cache(board)

        def set_ways(node, level):
            if node.name.startswith("l1d-cache-"):
                node.cache.assoc = 12
            elif node.name.startswith("l2-cache-"):
                node.cache.assoc = 10
            if node.cache is not None:
                # Shuffle-first dependent loads should not train a stride
                # prefetcher. Model prefetching separately.
                node.cache.prefetcher = NULL

        self.traverse(self._root, set_ways)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            value.update(block)
    return value.hexdigest()


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--kernel", type=Path, required=True)
parser.add_argument("--monitor", type=Path)
parser.add_argument("--pages", type=int, nargs="+", help="Page counts to run")
parser.add_argument("--loads", type=int, default=65536)
parser.add_argument("--seed", type=int, default=1)
parser.add_argument("--layout", choices=["page", "compact"], default="page")
parser.add_argument(
    "--sweep",
    action="store_true",
    help="Run all page counts, layouts and seeds in one boot",
)
parser.add_argument("--cpu", choices=["atomic", "timing", "o3"], default="o3")
parser.add_argument("--combined-entries", type=int, default=64)
parser.add_argument("--frequency", default="3GHz")
parser.add_argument(
    "--limit",
    type=int,
    default=3_000_000_000_000,
    help="Maximum ticks to reach each guest marker",
)
parser.add_argument(
    "--tlb-profile", choices=["legacy", "alder-lake-p"], default="legacy"
)
parser.add_argument(
    "--lookup-cycles",
    nargs=3,
    type=int,
    metavar=("ITLB", "DTLB", "STLB"),
    help="Explicit illustrative or fitted per-probe lookup cycles",
)
parser.add_argument("--i9-reference", type=Path)
parser.add_argument(
    "--seed-stlb-from-reference",
    action="store_true",
    help="Opt in to the native differential starting point, not a fitted model",
)
parser.add_argument(
    "--nested-mode",
    choices=["uncached", "stage1", "combined", "hybrid"],
    default="combined",
)
args = parser.parse_args()
alder = args.tlb_profile == "alder-lake-p"
lookup_cycles = args.lookup_cycles
reference = (
    json.loads(args.i9_reference.read_text()) if args.i9_reference else None
)
if not alder and (
    lookup_cycles is not None
    or reference is not None
    or args.seed_stlb_from_reference
    or args.nested_mode != "combined"
):
    parser.error("i9 options require --tlb-profile alder-lake-p")
if args.seed_stlb_from_reference:
    if reference is None or reference.get("schema") != 1 or lookup_cycles:
        parser.error(
            "the STLB seed needs a verified reference and no override"
        )
    seed_cycles = reference.get("stlb_seed_cycles")
    if type(seed_cycles) is not int or not 0 < seed_cycles <= 30:
        parser.error("invalid i9 STLB seed")
    lookup_cycles = [0, 0, seed_cycles]
if lookup_cycles is not None and any(v < 0 for v in lookup_cycles):
    parser.error("lookup cycles must be nonnegative")
if args.cpu == "atomic" and lookup_cycles and any(lookup_cycles):
    parser.error("TLB lookup timing needs a timing or O3 CPU")
pages = args.pages or [32]
layouts = [args.layout]
seeds = [args.seed]
if args.sweep:
    pages = args.pages or [
        16,
        32,
        64,
        96,
        128,
        256,
        512,
        768,
        1024,
        2048,
        3072,
        4096,
    ]
    layouts = ["page", "compact"]
    seeds = [1, 2]
if min(pages) < 1 or max(pages) > min(4096, args.loads) or min(seeds) < 1:
    parser.error("Each case requires at least one lap and a positive seed")
out = Path(m5.options.outdir)
kernel = args.kernel.resolve(strict=True)
manifest = json.loads((kernel.parent / "manifest.json").read_text())["sha256"]
if digest(kernel) != manifest["vmlinux"]:
    parser.error("Kernel differs from the image manifest")
if reference is not None and (
    reference.get("kernel_sha256") != manifest["vmlinux"]
    or reference.get("binary_sha256") != manifest["page-chase"]
    or reference.get("loads") != args.loads
):
    parser.error("hardware reference workload or kernel does not match")
processor = SimpleProcessor(
    cpu_type=CPUTypes[args.cpu.upper()],
    isa=ISA.X86,
    num_cores=1,
    clk_freq=args.frequency,
)
cpu = processor.get_cores()[0].get_simobject()
if alder:
    cpu.mmu.configureHierarchy(
        profile="alder-lake-p",
        threads=1,
        cycles=lookup_cycles,
        nested=args.nested_mode,
    )
else:
    for tlb in (cpu.mmu.itb, cpu.mmu.dtb):
        tlb.combined_entries = args.combined_entries if args.monitor else 0
board = X86Board(
    clk_freq=args.frequency,
    processor=processor,
    memory=SingleChannelDDR3_1600(size="256MiB"),
    cache_hierarchy=(
        AlderLakeCalibrationCaches()
        if alder
        else PrivateL1PrivateL2CacheHierarchy(
            l1i_size="32KiB", l1d_size="32KiB", l2_size="256KiB"
        )
    ),
)
board._set_fullsystem(True)
board.workload.object_file = str(kernel)
board.workload.command_line = (
    "console=ttyS0,115200 earlyprintk=ttyS0 rdinit=/init "
    "nokaslr nopti nosmp noapic nolapic_timer norandmaps lpj=1000000 "
    "tsc=reliable clocksource=tsc clearcpuid=59 panic=-1 calibration.mode=gem5 "
    f"calibration.pages={','.join(map(str, pages))} "
    f"calibration.layout={','.join(layouts)} "
    f"calibration.seed={','.join(map(str, seeds))} "
    f"calibration.loads={args.loads}"
)
board.pc.com_1.device.outfile = "file"
board.exit_on_work_items = True
monitor_hash = digest(args.monitor) if args.monitor else None
if args.monitor:
    configure_ept(board, kernel, args.monitor.resolve(strict=True))
else:
    reserve_monitor_memory(board)
root = board._pre_instantiate()
m5.instantiate()
board._post_instantiate()


def expect(cause):
    event = m5.simulate(args.limit)
    if event.getCause() != cause or event.getCode() != 0:
        raise RuntimeError(
            f"Expected {cause}, got {event.getCause()} "
            f"(code {event.getCode()}, tick {m5.curTick()})"
        )


cases = list(itertools.product(pages, layouts, seeds))
intervals = []
for _ in cases:
    expect("workbegin")
    start = m5.curTick()
    m5.stats.reset()
    expect("workend")
    intervals.append(m5.curTick() - start)
    m5.stats.dump()
expect("m5_exit instruction encountered")
guest_log = (out / "guest.log").read_text()
payloads = [
    json.loads(line.strip())
    for line in guest_log.splitlines()
    if line.strip().startswith('{"')
]
stats = (out / "stats.txt").read_text()
windows = re.findall(
    r"Begin Simulation Statistics -+(.*?)^-+ End Simulation Statistics",
    stats,
    re.M | re.S,
)
if (
    len(payloads) != len(cases)
    or len(windows) != len(cases)
    or "CALIBRATION_STATUS=0" not in guest_log
):
    raise RuntimeError("Missing guest results, statistics, or PID 1 status")
simulator_hash = digest(Path("/proc/self/exe"))
for case, ticks, stats, row in zip(cases, intervals, windows, payloads):
    if (
        row["cpu"] != 0
        or tuple(row[k] for k in ("pages", "layout", "seed")) != case
        or (row["loads"] != args.loads or row["mode"] != "gem5")
    ):
        raise RuntimeError(f"Guest work differs from requested case {case}")
    values = dict(re.findall(r"^(\S+)\s+(\d+)\s", stats, re.M))
    dtb = cpu.mmu.dtb.path()
    itb = cpu.mmu.itb.path()
    probes = int(values[dtb + ".combined.userEptReads"])
    if bool(probes) != bool(args.monitor) or int(values["simTicks"]) != ticks:
        raise RuntimeError("Wrong EPT mode or statistics interval")
    row.update(
        arm="gem5-ept" if args.monitor else "gem5-native",
        guest_cpu=row["cpu"],
        cpu=args.cpu,
        frequency=args.frequency,
        sim_ticks=ticks,
        sim_ns_per_load=ticks * 1e9 / m5.ticks.fromSeconds(1.0) / args.loads,
        tlb_profile=args.tlb_profile,
        lookup_cycles=lookup_cycles or [0, 0, 0],
        nested_tlb=args.nested_mode if alder else "legacy",
        i9_reference_sha256=(
            digest(args.i9_reference) if args.i9_reference else None
        ),
        binary_sha256=manifest["page-chase"],
        kernel_sha256=manifest["vmlinux"],
        user_ept_reads=probes,
        simulator_sha256=simulator_hash,
        monitor_sha256=monitor_hash,
        guest_entries=int(cpu.mmu.dtb.size),
        combined_entries=int(cpu.mmu.dtb.combined_entries),
        data_combined_read_hits=(
            int(values.get(dtb + ".hierarchy.hits::combinedRead", 0))
            + int(
                values.get(
                    cpu.mmu.stlb.path() + ".hierarchy.hits::combinedRead", 0
                )
            )
            if alder
            else int(values[dtb + ".combined.readHits"])
        ),
    )
    if alder:
        stlb = cpu.mmu.stlb.path()
        row["stlb_final_read_hits"] = int(
            values.get(stlb + ".hierarchy.hits::combinedRead", 0)
        )
        row["stlb_stage_read_hits"] = sum(
            int(values.get(stlb + f".hierarchy.hits::{kind}Read", 0))
            for kind in ("native", "guest")
        )
    for side, name in (("data", dtb), ("inst", itb)):
        for stage in ("guest", "ept"):
            key = name + ".walker.traffic." + stage + "Reads"
            row[f"{side}_{stage}_descriptor_reads"] = int(values[key])
    if args.cpu != "atomic":
        cycles = int(values[cpu.path() + ".numCycles"])
        walks = int(values[dtb + ".combined.readTimingCompletions"])
        row.update(
            cycles=cycles,
            completed_read_walks=walks,
            cycles_per_load=cycles / args.loads,
            read_walks_per_1000=1000 * walks / args.loads,
        )
(out / "results.jsonl").write_text(
    "".join(json.dumps(row) + "\n" for row in payloads)
)
if len(cases) == 1:
    (out / "result.json").write_text(json.dumps(payloads[0], indent=2) + "\n")

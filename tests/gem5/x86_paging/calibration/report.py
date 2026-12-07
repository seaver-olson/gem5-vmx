# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause
"""Compare the locked O3 model with paired bare-metal and KVM measurements."""

import argparse
import configparser
import csv
import hashlib
import itertools
import json
import random
import re
from collections import defaultdict
from pathlib import Path
from statistics import median

from hardware import (
    HOLDOUT,
    SKL_EVENTS,
    SKL_MODELS,
    TRAIN,
)

PAGES = sorted(TRAIN + HOLDOUT)
LAYOUTS = ("page", "compact")
SEEDS = (1, 2)
CASES = list(itertools.product(PAGES, LAYOUTS, SEEDS))
ARMS = ("hardware-native", "hardware-ept", "gem5-native", "gem5-ept")
METRICS = ("cycles_per_load", "read_walks_per_1000")
BOOTSTRAPS = 4000


def split(pages, layout, seed):
    return "holdout" if pages in HOLDOUT or seed == 2 else "train"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def count(record, name, minimum=0):
    value = record[name]
    require(type(value) is int and value >= minimum, f"Invalid {name}")
    return value


def model_config(path, combined):
    with path.open() as stream:
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.optionxform = str
        cfg.read_file(stream)
    core = "board.processor.cores.core"
    require(cfg[core]["type"] == "BaseO3CPU", f"Expected O3 in {path}")
    for side in ("itb", "dtb"):
        tlb = cfg[f"{core}.mmu.{side}"]
        require(
            tlb.pop("combined_entries") == str(combined)
            and tlb["size"] == "64",
            f"Wrong {side} capacity in {path}",
        )
    # Only these boot inputs differ between native Linux and Linux behind the
    # monitor. Keep the command line, memory map and all timing parameters.
    for key in ("extras", "extras_addrs", "object_file"):
        del cfg["board.workload"][key]
    # Shards can boot with different page lists. Keep their order to check
    # that the two arms ran the same sequence in each Linux boot.
    workload = cfg["board.workload"]
    page_arg = re.search(
        r"(?<=\bcalibration\.pages=)[0-9,]+(?=\s|$)", workload["command_line"]
    )
    require(page_arg is not None, f"Missing study page counts in {path}")
    pages = tuple(int(v) for v in page_arg.group().split(","))
    line = workload["command_line"]
    workload["command_line"] = (
        line[: page_arg.start()] + line[page_arg.end() :]
    )
    return {section: dict(cfg[section]) for section in cfg.sections()}, pages


def load_records(args):
    hostpath = args.hardware.with_name("host.json")
    metadata = json.loads(hostpath.read_text())
    host = metadata["host"]
    require(
        metadata["smoke"] is False
        and host["hypervisor"] is False
        and host["vendor"] == "GenuineIntel"
        and host["family"] == 6
        and host["model"] in SKL_MODELS
        and host["kvm_intel"]["ept"] in ("1", "Y")
        and metadata["events"] == SKL_EVENTS,
        "A qualified bare-metal Skylake PMU run is required",
    )
    repetitions = count(metadata, "repetitions", 20)
    loads = count(metadata, "loads", max(PAGES))
    hashes = metadata["sha256"]
    for name in ("page-chase", "vmlinux", "bzImage"):
        require(
            re.fullmatch("[0-9a-f]{64}", hashes[name]), f"Invalid {name} hash"
        )
    file_hashes = {
        str(hostpath): hashlib.sha256(hostpath.read_bytes()).hexdigest()
    }
    inputs = [(args.hardware, ARMS[:2], None)]
    reference = None
    sequences = {}
    for paths, arm, capacity in (
        (args.native, ARMS[2], 0),
        (args.ept, ARMS[3], 64),
    ):
        batches = []
        for path in paths:
            ini = path.with_name("config.ini")
            system, pages = model_config(ini, capacity)
            if reference is None:
                reference = system
            require(system == reference, f"Simulated system differs in {ini}")
            inputs.append((path, (arm,), pages))
            file_hashes[str(ini)] = hashlib.sha256(
                ini.read_bytes()
            ).hexdigest()
            batches.append(pages)
        sequences[arm] = sorted(batches)
    require(
        sequences[ARMS[2]] == sequences[ARMS[3]],
        "The two simulated arms used different Linux boot batches",
    )
    signatures = {}
    orders = {}
    table = defaultdict(dict)
    config = set()
    monitors = set()
    for path, allowed, pages in inputs:
        raw = path.read_bytes()
        file_hashes[str(path)] = hashlib.sha256(raw).hexdigest()
        for lineno, line in enumerate(raw.splitlines(), 1):
            where = f"{path} line {lineno}"
            row = json.loads(line)
            arm = row["arm"]
            case = (row["pages"], row["layout"], row["seed"])
            require(
                case in CASES
                and arm in allowed
                and (pages is None or row["pages"] in pages),
                f"Unexpected case or arm at {where}",
            )
            require(
                row["loads"] == loads
                and row["page_size"] == 4096
                and row["binary_sha256"] == hashes["page-chase"],
                f"Workload or executable mismatch at {where}",
            )
            if arm != ARMS[0]:
                require(
                    row["kernel_sha256"] == hashes["vmlinux"],
                    f"Kernel mismatch at {where}",
                )
            signature = (row["checksum"], row["fingerprint"])
            require(
                all(re.fullmatch("0x[0-9a-f]{16}", v) for v in signature),
                f"Invalid workload signature at {where}",
            )
            require(
                signatures.setdefault(case, signature) == signature,
                f"Different bytes or order across runs at {where}",
            )
            order_key = (row["pages"], row["seed"])
            require(
                orders.setdefault(order_key, signature[1]) == signature[1],
                f"Page and compact layouts use different orders at {where}",
            )
            if arm in ARMS[:2]:
                require(
                    row["qualified"] is True
                    and row["mode"] == "perf"
                    and row["split"] == split(*case),
                    f"Unqualified hardware sample at {where}",
                )
                rep = count(row, "rep")
                require(rep < repetitions, f"Unexpected repetition at {where}")
                if arm == "hardware-ept":
                    require(
                        row["bzimage_sha256"] == hashes["bzImage"]
                        and row["all_leaves_4k"] is True,
                        f"KVM image or page-size mismatch at {where}",
                    )
                values = row["counters"]
                cycles = count(values, "cycles", 1)
                count(values, "instructions", 1)
                walks = count(values, "walks_4k")
            else:
                require(
                    row["mode"] == "gem5" and row["cpu"] == "o3",
                    f"Expected an O3 Linux sample at {where}",
                )
                require(
                    count(row, "combined_entries")
                    == (64 if arm == ARMS[3] else 0)
                    and bool(count(row, "user_ept_reads")) == (arm == ARMS[3]),
                    f"Unexpected EPT configuration at {where}",
                )
                sim_hash = row["simulator_sha256"]
                require(
                    re.fullmatch("[0-9a-f]{64}", sim_hash),
                    f"Invalid gem5 executable hash at {where}",
                )
                monitor_hash = row["monitor_sha256"]
                if arm == ARMS[3]:
                    require(
                        re.fullmatch("[0-9a-f]{64}", monitor_hash),
                        f"Missing monitor hash at {where}",
                    )
                    monitors.add(monitor_hash)
                else:
                    require(
                        monitor_hash is None,
                        f"Unexpected native monitor at {where}",
                    )
                config.add(
                    (
                        row["frequency"],
                        count(row, "guest_entries", 1),
                        sim_hash,
                    )
                )
                require(
                    row["guest_cpu"] == 0,
                    f"Unexpected simulated CPU at {where}",
                )
                rep = None
                cycles = count(row, "cycles", 1)
                walks = count(row, "completed_read_walks")
            sample = table[case, rep]
            require(arm not in sample, f"Duplicate {arm} at {where}")
            sample[arm] = (cycles / loads, walks * 1000 / loads)

    for case in CASES:
        for rep in range(repetitions):
            arms = tuple(table[case, rep])
            expected = ARMS[:2] if rep % 2 == 0 else ARMS[1::-1]
            require(
                arms == expected,
                f"Missing or misordered hardware pair for {case} rep {rep}",
            )
        require(
            set(table[case, None]) == set(ARMS[2:]),
            f"Missing O3 run for {case}",
        )
    require(
        len(config) == 1,
        "O3 clock, TLB capacity or simulator build varies across runs",
    )
    require(len(monitors) == 1, "Multiple monitor builds in simulated study")
    frequency, capacity, simulator = config.pop()
    model = dict(
        frequency=frequency,
        guest_tlb_entries=capacity,
        combined_entries=64,
        simulator_sha256=simulator,
        monitor_sha256=monitors.pop(),
    )
    return table, metadata, model, file_hashes


def interval(values, sampler):
    # A paired delta is formed before resampling repetition IDs. Resample the
    # complete pair to preserve the covariance between the two hardware arms.
    n = len(values)
    estimates = sorted(
        median(sampler.choices(values, k=n)) for _ in range(BOOTSTRAPS)
    )
    # Nearest-rank endpoints of the central 95% interval.
    tail = BOOTSTRAPS // 40
    return dict(
        median=median(values),
        low=estimates[tail - 1],
        high=estimates[-tail - 1],
    )


def summarize(table, repetitions):
    sampler = random.Random(1753)
    rows = []
    for case in CASES:
        for i, metric in enumerate(METRICS):
            item = dict(zip(("pages", "layout", "seed"), case))
            item.update(metric=metric, split=split(*case), pairs=repetitions)
            paired = [table[case, rep] for rep in range(repetitions)]
            n = [pair[ARMS[0]][i] for pair in paired]
            e = [pair[ARMS[1]][i] for pair in paired]
            delta = [y - x for x, y in zip(n, e)]
            for name, values in zip(
                (*ARMS[:2], "hardware-delta"), (n, e, delta)
            ):
                for key, estimate in interval(values, sampler).items():
                    item[f"{name}_{key}"] = estimate
            for arm in ARMS[2:]:
                item[arm] = table[case, None][arm][i]
            item["gem5-delta"] = item[ARMS[3]] - item[ARMS[2]]
            for target in ("native", "ept", "delta"):
                item[target + "_error"] = (
                    item["gem5-" + target]
                    - item["hardware-" + target + "_median"]
                )
            rows.append(item)
    return rows


def heldout_errors(rows):
    summary = []
    for metric, target in itertools.product(
        METRICS, ("native", "ept", "delta")
    ):
        heldout = [
            r
            for r in rows
            if r["metric"] == metric and r["split"] == "holdout"
        ]
        error = target + "_error"
        worst = max(heldout, key=lambda r: abs(r[error]))
        summary.append(
            dict(
                metric=metric,
                comparison=target,
                cells=len(heldout),
                median_absolute_error=median(abs(r[error]) for r in heldout),
                worst_absolute_error=abs(worst[error]),
                worst_signed_error=worst[error],
                worst_case={k: worst[k] for k in ("pages", "layout", "seed")},
            )
        )
    return summary


def plot(rows, path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages

    colors = ("#205493", "#a84713", "#205493", "#a84713")
    labels = ("Hardware native", "Hardware EPT", "gem5 native", "gem5 EPT+64")
    units = (
        "Core cycles per dependent load",
        "Completed read walks per 1,000 loads",
    )
    with PdfPages(path) as pdf:
        for seed in SEEDS:
            fig, axes = plt.subplots(
                2, 2, figsize=(10, 7), layout="constrained"
            )
            for i, metric in enumerate(METRICS):
                for j, layout in enumerate(LAYOUTS):
                    ax = axes[i, j]
                    cells = [
                        r
                        for r in rows
                        if r["metric"] == metric
                        and r["layout"] == layout
                        and r["seed"] == seed
                    ]
                    for arm, color, label in zip(ARMS, colors, labels):
                        hardware = arm in ARMS[:2]
                        field = arm + "_median" if hardware else arm
                        ax.plot(
                            PAGES,
                            [r[field] for r in cells],
                            color=color,
                            label=label,
                            linestyle="-" if hardware else "--",
                            marker="o" if hardware else "x",
                            markersize=4,
                        )
                        if hardware:
                            ax.fill_between(
                                PAGES,
                                [r[arm + "_low"] for r in cells],
                                [r[arm + "_high"] for r in cells],
                                color=color,
                                alpha=0.15,
                            )
                    ax.set_xscale("log", base=2)
                    ax.set_xticks(
                        [16, 64, 256, 1024, 4096],
                        ["16", "64", "256", "1024", "4096"],
                    )
                    ax.set_xlabel("Cycle length (cache lines)")
                    ax.set_ylabel(units[i])
                    ax.set_title(
                        "One line per 4 KiB page"
                        if j == 0
                        else "Packed cache lines"
                    )
                    ax.grid(alpha=0.2)
            axes[0, 0].legend(fontsize="small")
            fig.suptitle(f"Dependent-load calibration, shuffle seed {seed}")
            pdf.savefig(fig)
            plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("native", "ept"):
        parser.add_argument(
            "--" + name,
            required=True,
            type=Path,
            nargs="+",
            help="One or more gem5 results.jsonl files",
        )
    for name in ("hardware", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    table, host, model, hashes = load_records(args)
    rows = summarize(table, host["repetitions"])
    summary = dict(
        model=model,
        scope=(
            "Hardware cycles and 4 KiB completed load walks are user-mode "
            "perf counts around the chase call. gem5 counts whole-core cycles "
            "and successful data-read timing translations involving a walk "
            "between work markers, including any intervening kernel activity."
        ),
        uncertainty=(
            "Hardware median and pointwise 95% percentile intervals from "
            f"{BOOTSTRAPS} bootstrap resamples of repetitions per cell. "
            "EPT differences are medians of paired EPT minus native counts "
            "after normalization by dependent loads. Errors are gem5 minus "
            "hardware, in the displayed units."
        ),
        holdout="Every seed-2 case and all cases with 96, 768 or 3072 nodes",
        model_errors=heldout_errors(rows),
        host_model=host["host"]["model_name"],
        sha256=host["sha256"],
        results_sha256=hashes,
    )
    args.out.mkdir(parents=True, exist_ok=False)
    plot(rows, args.out / "curves.pdf")
    with (args.out / "metrics.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "heldout.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, ImportError) as exc:
        raise SystemExit(str(exc))

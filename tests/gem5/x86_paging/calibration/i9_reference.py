"""Build a provenance-checked i9 fit target, not a claimed calibrated model."""

import argparse
import csv
import hashlib
import json
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(root, rel):
    lines = (root / "SHA256SUMS.txt").read_text().splitlines()
    hashes = dict(reversed(line.split("  ", 1)) for line in lines)
    path = root / rel
    actual = sha(path)
    if hashes.get(rel) != actual:
        raise ValueError(f"Verified bundle digest does not match: {path}")
    with path.open(newline="") as file:
        return actual, list(csv.DictReader(file))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--vmx", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    native_hash, native = rows(
        args.native, "results/native-pcore0/summary.csv"
    )
    vmx_hash, vmx = rows(args.vmx, "translation-summary.csv")
    anchors = {
        int(r["nodes"]): r
        for r in native
        if r["layout"] == "page" and int(r["nodes"]) in (64, 128)
    }
    if (
        set(anchors) != {64, 128}
        or float(anchors[64]["median_stlb_hits_per_1000_loads"]) > 10
        or float(anchors[128]["median_stlb_hits_per_1000_loads"]) < 950
        or any(
            float(r["median_completed_4k_walks_per_1000_loads"]) != 0
            for r in anchors.values()
        )
    ):
        raise ValueError("Native data does not isolate an STLB-heavy anchor")
    delta = float(anchors[128]["median_cycles_per_load"]) - float(
        anchors[64]["median_cycles_per_load"]
    )
    if not 0 < delta <= 30:
        raise ValueError("Unexpected STLB anchor difference")
    targets = [
        r
        for r in vmx
        if r["group"] == "time-paired"
        and r["guest_page_bytes"] == "4096"
        and r["ept_mode"] == "4KiB only"
        and int(r["pairs"]) == 12
    ]
    if {(int(r["nodes"]), r["layout"]) for r in targets} != {
        (n, layout)
        for n in (64, 65, 128, 512, 1536, 2048, 4096)
        for layout in ("page", "compact")
    }:
        raise ValueError("Missing matched 4 KiB reference cases")
    source = json.loads(
        (args.native / "provenance/original-image-manifest.json").read_text()
    )["sha256"]
    payload = {
        "schema": 1,
        "hardware": "i9-12900K Alder Lake P-core, one active thread",
        "clock_note": "Hardware nanoseconds and core cycles are separate data",
        "status": "measurement-derived starting point, not calibrated",
        "native_summary_sha256": native_hash,
        "timed_summary_sha256": vmx_hash,
        "binary_sha256": source["page-chase"],
        "kernel_sha256": source["vmlinux"],
        "loads": 65536,
        "stlb_seed_cycles": round(delta),
        "stlb_anchor_delta_cycles_per_load": delta,
        "native_anchors": anchors,
        "timing_targets": targets,
        "excluded": [
            "unisolated KVM VM entry/exit and invalidation round trips",
            "mixed EPT leaves, guest PMU unavailable",
        ],
    }
    with args.out.open("x") as out:
        json.dump(payload, out, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()

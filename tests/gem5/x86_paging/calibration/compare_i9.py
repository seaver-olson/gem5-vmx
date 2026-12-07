"""Compare matched simulated responses to the qualified i9 reference."""

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path


def load_arm(path, arm, ref, ref_hash):
    found = {}
    for line in path.read_text().splitlines():
        r = json.loads(line)
        key = (r["pages"], r["layout"], r["seed"])
        if (
            r.get("arm") != arm
            or r.get("tlb_profile") != "alder-lake-p"
            or r.get("cpu") != "o3"
            or r.get("page_size") != 4096
            or r.get("loads") != ref["loads"]
            or r.get("binary_sha256") != ref["binary_sha256"]
            or r.get("kernel_sha256") != ref["kernel_sha256"]
            or r.get("i9_reference_sha256") != ref_hash
            or key in found
        ):
            raise ValueError(f"Unexpected or duplicate {arm} case: {key}")
        found[key] = r
    if not found:
        raise ValueError(f"No {arm} results")
    return found


def compare(ref, native, nested):
    rows = {
        (int(r["nodes"]), r["layout"], int(r["seed"])): r
        for r in ref["timing_targets"]
    }
    if set(native) != set(nested) or not set(native) <= set(rows):
        raise ValueError(
            "The same hardware-backed cases must appear in both arms"
        )
    for key, n in sorted(native.items()):
        v = nested[key]
        h = rows[key]
        if any(
            n[k] != v[k]
            for k in (
                "frequency",
                "lookup_cycles",
                "nested_tlb",
                "fingerprint",
                "checksum",
                "simulator_sha256",
            )
        ):
            raise ValueError(f"Unmatched simulation run at {key}")
        if n["user_ept_reads"] or not v["user_ept_reads"]:
            raise ValueError(f"VMX mode was not exercised as labeled at {key}")
        loads = n["loads"]
        walk_rate = 1000 * n["completed_read_walks"] / loads
        stlb_rate = 1000 * n["stlb_stage_read_hits"] / loads
        anchor = key[1:] == ("page", 1) and key[0] in (64, 128)
        path = "not-an-anchor"
        if anchor:
            expected_way = (
                stlb_rate <= 10 if key[0] == 64 else stlb_rate >= 900
            )
            path = "pass" if walk_rate <= 10 and expected_way else "fail"
        sim_delta = v["sim_ns_per_load"] - n["sim_ns_per_load"]
        hw_delta = float(h["median_paired_delta_ns_per_load"])
        yield [
            *key,
            n["frequency"],
            *n["lookup_cycles"],
            path,
            f"{walk_rate:.6f}",
            f"{stlb_rate:.6f}",
            f"{sim_delta:.6f}",
            f"{hw_delta:.6f}",
            f"{sim_delta - hw_delta:.6f}",
        ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--nested", type=Path, required=True)
    args = parser.parse_args()
    raw = args.reference.read_bytes()
    ref = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    native = load_arm(args.native, "gem5-native", ref, digest)
    nested = load_arm(args.nested, "gem5-ept", ref, digest)
    result = list(compare(ref, native, nested))
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        [
            "pages",
            "layout",
            "seed",
            "sim_clock",
            "itlb_cycles",
            "dtlb_cycles",
            "stlb_cycles",
            "native_path_gate",
            "sim_native_walks_per_1000",
            "sim_native_stlb_hits_per_1000",
            "sim_ept_minus_native_ns_per_load",
            "hardware_paired_delta_ns_per_load",
            "sim_minus_hardware_delta_ns_per_load",
        ]
    )
    out.writerows(result)


if __name__ == "__main__":
    main()

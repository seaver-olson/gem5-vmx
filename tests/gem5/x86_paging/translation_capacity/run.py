"""Reproduce the banked TLB capacity sweep without using archived outputs."""

import argparse
import concurrent.futures
import csv
import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SUITE = ROOT.parent
REPO = SUITE.parents[2]
ARCHIVE = REPO / "m5out"
FIXTURE_FILES = (
    "Makefile",
    "config.py",
    "hierarchy_tests.py",
    "translation_study.c",
    "translation_study.S",
    "link.ld",
    "entry.S",
    "vmresume.c",
    "vmresume.S",
    "vmx_operands.S",
)


def prepare_fixture(output):
    fixture = output / "fixture"
    fixture.mkdir()
    for name in FIXTURE_FILES:
        shutil.copyfile(SUITE / name, fixture / name)
    subprocess.run(
        [
            "patch",
            "--batch",
            "--forward",
            "--fuzz=0",
            "-p1",
            "-i",
            str(ROOT / "sweep-fixture.patch"),
        ],
        cwd=fixture,
        check=True,
    )
    return fixture


PAGES = (
    16,
    31,
    32,
    33,
    47,
    48,
    63,
    64,
    65,
    79,
    80,
    96,
    128,
    256,
    512,
    640,
    767,
    768,
    769,
    800,
    832,
    895,
    896,
    897,
    1024,
    1408,
    1535,
    1536,
    1537,
    1600,
    1663,
    1664,
    1792,
    2048,
)
ARMS = ("native", "stage1", "combined", "hybrid")
CONTROLS = (32, 65, 768, 1536, 2048)


def simulate(job):
    n, arm = job
    out = OUTPUT / "runs" / f"{n}-{arm}"
    out.mkdir(parents=True)
    cmd = [
        str(SIM),
        "-d",
        str(out),
        str(FIX / "config.py"),
        "--tlb-profile",
        "skylake-client",
        "--cpu",
        "timing",
        "--caches",
        "--guest",
        "translation_study",
        "--benchmark-pages",
        str(n),
        "--tlb-timing",
        "illustrative",
    ]
    if LARGE:
        cmd.append("--sweep-large-guest")
    cmd += ["--benchmark-native"] if arm == "native" else ["--nested-tlb", arm]
    with (out / "console.log").open("w") as log:
        subprocess.run(
            cmd, check=True, timeout=300, stdout=log, stderr=subprocess.STDOUT
        )
    s = stats(out)
    checksum, expected = reference(n, BASE, CODE)
    words = struct.unpack("<4Q", (out / "study.bin").read_bytes())
    assert words == checksum, (job, words, checksum)
    assert (
        int(
            re.search(
                r"TRANSLATION ROI ticks=(\d+)",
                (out / "console.log").read_text(),
            )[1]
        )
        == s["simTicks"]
    )
    row = dict(
        pages=n,
        arm=arm,
        loads=words[1],
        fingerprint=hex(words[2]),
        checksum=hex(words[3]),
        ticks=s["simTicks"],
        cycles_per_load=s["simTicks"] / (500 * words[1]),
    )
    for level in ("dtb", "stlb", "itb"):
        base = f"system.cpu.mmu.{level}."
        for kind in ("native", "guest", "combined"):
            for side in (
                ("Read", "Fetch")
                if level == "stlb"
                else ("Fetch",) if level == "itb" else ("Read",)
            ):
                row[f"{level}_{kind}_{side}"] = s[
                    base + "hierarchy.hits::" + kind + side
                ]
        row[level + "_evictions"] = s[base + "hierarchy.evictions"]
        if level != "stlb":
            for k in (
                "guestReads",
                "eptReads",
                "reads::eptTable",
                "reads::eptFinal",
                "starts::guest",
            ):
                row[level + "_" + k] = s[base + "walker.traffic." + k]
    d, l = (
        sum(
            row[f"{level}_{kind}_Read"]
            for kind in ("native", "guest", "combined")
        )
        for level in ("dtb", "stlb")
    )
    walks = row["dtb_starts::guest"]
    assert d + l + walks == 8192, (job, d, l, walks)
    if arm in ("native", "stage1", "combined"):
        if LARGE and arm != "combined":
            cold = (n + 511) // 512
            expected = (8192 - cold, 0, cold)
        assert (d, l, walks) == expected, (job, (d, l, walks), expected)
    assert row["dtb_guestReads"] == (3 if LARGE else 4) * walks
    cfg = geometry(out)
    assert [cfg["levels"][k]["cycles"] for k in ("itb", "dtb", "stlb")] == [
        1,
        1,
        8,
    ]
    return row, cfg


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Fresh output directory outside m5out",
    )
    parser.add_argument(
        "--gem5", type=Path, default=REPO / "build/X86/gem5.opt"
    )
    parser.add_argument("--large-guest", action="store_true")
    parser.add_argument(
        "--anchors",
        action="store_true",
        help="Only run combined and hybrid at the figure anchor",
    )
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    OUTPUT = args.out.resolve()
    SIM = args.gem5.resolve()
    LARGE = args.large_guest
    if args.jobs < 1 or not SIM.is_file():
        parser.error("--jobs must be positive and --gem5 must name a file")
    if OUTPUT.is_relative_to(ARCHIVE.resolve()) or OUTPUT.exists():
        parser.error("--out must be new and outside the repository m5out")
    OUTPUT.mkdir(parents=True)
    FIX = prepare_fixture(OUTPUT)
    sys.path.insert(0, str(FIX))
    from hierarchy_tests import (
        geometry,
        reference,
        stats,
    )

    subprocess.run(
        ["make", "-s", "-C", str(FIX), "translation_study.elf"], check=True
    )
    nm = subprocess.check_output(
        ["nm", "-n", str(FIX / "translation_study.elf")], text=True
    )
    BASE = int(re.search(r"^([0-9a-f]+) b nodes$", nm, re.M)[1], 16)
    CODE = (
        int(re.search(r"^([0-9a-f]+) T study_loop$", nm, re.M)[1], 16) // 4096
    )
    assert BASE == 0x1000000
    if LARGE:
        PAGES = (32, 65, 768, 769, 896, 1536, 1537, 1600, 1664, 2048)
        CONTROLS = ()
    if args.anchors:
        PAGES = (2048 if LARGE else 896,)
        ARMS = ("combined", "hybrid")
        CONTROLS = ()
    jobs = [(n, a) for n in PAGES for a in ARMS] + [
        (n, "uncached") for n in CONTROLS
    ]
    rows = []
    configs = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(simulate, j): j for j in jobs}
        for f in concurrent.futures.as_completed(futures):
            row, cfg = f.result()
            rows.append(row)
            configs[row["arm"]] = cfg
            if len(rows) % 16 == 0:
                print(len(rows), "validated", flush=True)
    rows.sort(key=lambda r: (r["pages"], r["arm"]))
    with (OUTPUT / "measurements.csv").open("w") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    def digest(p):
        with p.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest()

    (OUTPUT / "manifest.json").write_text(
        json.dumps(
            dict(
                commit=subprocess.check_output(
                    ["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True
                ).strip(),
                simulator_sha256=digest(SIM),
                elf_sha256=digest(FIX / "translation_study.elf"),
                guest_data_shift=21 if LARGE else 12,
                ept_shift=12,
                verified_runs=len(rows),
                pages=PAGES,
                loads=8192,
                seed=1,
                clock_hz=2000000000,
                fixture_patch_sha256=digest(ROOT / "sweep-fixture.patch"),
                runner_sha256=digest(Path(__file__)),
                configs=configs,
                controls=CONTROLS,
            ),
            indent=2,
        )
        + "\n"
    )
    print(f"Validated {len(rows)} cases in {OUTPUT}")

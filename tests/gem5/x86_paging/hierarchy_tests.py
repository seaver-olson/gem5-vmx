# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause
"""Exercise the opt-in hierarchy through gem5, retaining evidence per run."""

import argparse
import configparser
import json
import re
import struct
import subprocess
from pathlib import Path

SUITE = Path(__file__).resolve().parent
PROFILE = ["--tlb-profile", "skylake-client"]
MASK = (1 << 64) - 1


def sequence(pages):
    order = list(range(pages))
    seed = 1
    for i in reversed(range(1, pages)):
        seed ^= (seed << 13) & 0xFFFFFFFF
        seed ^= seed >> 17
        seed ^= (seed << 5) & 0xFFFFFFFF
        j = seed % (i + 1)
        order[i], order[j] = order[j], order[i]
    return order


def reference(pages, base):
    """Replay data references independently of the simulator's TLBs."""
    order = sequence(pages)
    fingerprint = 14695981039346656037
    for page in order:
        fingerprint = ((fingerprint ^ page) * 1099511628211) & MASK
    checksum = 0
    sets = [[] for _ in range(16)]
    seen = set()
    l1 = lower = 0
    for i in range(4096):
        page = order[i % pages]
        ways = sets[(base // 4096 + page) % 16]
        if page in ways:
            l1 += 1
            ways.remove(page)
        elif page in seen:
            lower += 1
        ways.append(page)
        del ways[:-4]
        seen.add(page)
        nxt = order[(i + 1) % pages]
        address = base + 4096 * nxt + 64 * ((nxt // 2) % 64)
        checksum = (((checksum << 7) | (checksum >> 57)) + address) & MASK
    return (pages, 4096, fingerprint, checksum), (l1, lower, len(seen))


def stats(out):
    dump = (
        (out / "stats.txt").read_text().split("End Simulation Statistics")[0]
    )
    return {k: int(v) for k, v in re.findall(r"^(\S+)\s+(\d+)\s", dump, re.M)}


def geometry(out):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(out / "config.ini")
    mmu = "system.cpu.mmu"
    result = {}
    for level in ("itb", "dtb", "stlb"):
        p = cfg[f"{mmu}.{level}"]
        banks = []
        for name in p["banks"].split():
            b = cfg[name]
            sets, ways, threads = (
                b.getint(k) for k in ("sets", "ways", "threads")
            )
            copies = threads if b["sharing"] == "private" else 1
            banks.append(
                dict(
                    sets=sets,
                    ways=ways,
                    entries=sets * ways * copies,
                    threads=threads,
                    page_shifts=b["page_shifts"],
                    sharing=b["sharing"],
                    replacement=b["replacement"],
                    indexing=b["indexing"],
                    seed=b.getint("seed"),
                )
            )
        result[level] = dict(cycles=p.getint("lookup_cycles"), banks=banks)
    return dict(
        levels=result,
        fill=cfg[mmu]["fill_policy"],
        inclusion=cfg[mmu]["inclusion"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gem5", type=Path, default=Path("build/X86/gem5.opt")
    )
    parser.add_argument(
        "--outdir", type=Path, default=Path("m5out/hierarchy-tests")
    )
    args = parser.parse_args()
    subprocess.run(["make", "-s", "-C", SUITE], check=True)
    symbols = subprocess.check_output(
        ["nm", "-n", SUITE / "translation_study.elf"], text=True
    )
    base = int(re.search(r"^([0-9a-f]+) [bd] nodes$", symbols, re.M)[1], 16)
    manifest = []

    def run(name, options, script="config.py"):
        out = args.outdir / name
        out.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(args.gem5.resolve()),
            "-d",
            str(out),
            str(SUITE / script),
        ] + options
        with (out / "console.log").open("w") as log:
            subprocess.run(
                cmd,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=240,
            )
        row = dict(case=name, command=cmd, **geometry(out))
        manifest.append(row)
        print(f"PASS {name}", flush=True)
        return out, row

    for cpu in ("atomic", "timing", "minor", "o3"):
        run(
            "native-" + cpu,
            PROFILE
            + ["--cpu", cpu, "--caches", "--guest", "paging_1g", "--page1g"],
        )
    run("smt", ["--hierarchy"], "se.py")
    for cpu in ("atomic", "timing"):
        for mode in ("uncached", "stage1"):
            run(
                f"{mode}-{cpu}",
                PROFILE
                + ["--cpu", cpu, "--combined-fixture", "--nested-tlb", mode],
            )
    for pages in (65, 128):
        out, row = run(
            f"native-{pages}",
            PROFILE
            + [
                "--cpu",
                "timing",
                "--caches",
                "--benchmark-native",
                "--guest",
                "translation_study",
                "--benchmark-pages",
                str(pages),
            ],
        )
        values, counts = reference(pages, base)
        assert struct.unpack("<4Q", (out / "study.bin").read_bytes()) == values
        s = stats(out)
        l1 = s["system.cpu.mmu.dtb.hierarchy.hits::nativeRead"]
        lower = s["system.cpu.mmu.stlb.hierarchy.hits::nativeRead"]
        reads = s["system.cpu.mmu.dtb.walker.traffic.guestReads"]
        assert (l1, lower, reads) == (counts[0], counts[1], 4 * counts[2]), (
            l1,
            lower,
            reads,
            counts,
        )
        row.update(
            loads=4096,
            pages=pages,
            fingerprint=hex(values[2]),
            checksum=hex(values[3]),
            l1_data_hits=l1,
            stlb_data_hits=lower,
            data_walks=counts[2],
            guest_data_descriptor_reads=reads,
            ticks=s["simTicks"],
        )
    (args.outdir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()

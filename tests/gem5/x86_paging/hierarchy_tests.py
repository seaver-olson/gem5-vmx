# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause
"""Exercise the opt-in hierarchy through gem5, retaining evidence per run."""

import argparse
import configparser
import hashlib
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


def reference(pages, base, code_page):
    """Replay data references independently of the simulator's TLBs."""
    order = sequence(pages)
    fingerprint = 14695981039346656037
    for page in order:
        fingerprint = ((fingerprint ^ page) * 1099511628211) & MASK
    checksum = 0
    data = [[] for _ in range(16)]
    shared = [[] for _ in range(128)]

    def access(bank, vpn, ways):
        entries = bank[vpn % len(bank)]
        hit = vpn in entries
        if hit:
            entries.remove(vpn)
        entries.append(vpn)
        del entries[:-ways]
        return hit

    # The first fetch fills the STLB. All later fetches hit the separate
    # ITLB. The disassembly check below establishes that one code page fits.
    access(shared, code_page, 12)
    l1 = lower = walks = 0
    for i in range(4096):
        page = order[i % pages]
        vpn = base // 4096 + page
        if access(data, vpn, 4):
            l1 += 1
        elif access(shared, vpn, 12):
            lower += 1
        else:
            walks += 1
        nxt = order[(i + 1) % pages]
        address = base + 4096 * nxt + 64 * ((nxt // 2) % 64)
        checksum = (((checksum << 7) | (checksum >> 57)) + address) & MASK
    return (pages, 4096, fingerprint, checksum), (l1, lower, walks)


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
        nested=cfg[mmu]["nested_mode"],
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

    loop = subprocess.check_output(
        [
            "objdump",
            "-d",
            "--disassemble=study_loop",
            SUITE / "translation_study.elf",
        ],
        text=True,
    )
    code_pages = {
        int(pc, 16) >> 12 for pc in re.findall(r"^\s*([0-9a-f]+):", loop, re.M)
    }
    assert len(code_pages) == 1, "reference needs the loop on one code page"
    code_page = code_pages.pop()

    def digest(path):
        sha = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(chunk)
        return sha.hexdigest()

    provenance = dict(
        checkout_commit=subprocess.check_output(
            ["git", "-C", SUITE, "rev-parse", "HEAD"], text=True
        ).strip(),
        checkout_dirty=bool(
            subprocess.check_output(
                [
                    "git",
                    "-C",
                    SUITE,
                    "status",
                    "--porcelain",
                    "--untracked-files=no",
                ]
            )
        ),
        simulator_sha256=digest(args.gem5),
        study_elf_sha256=digest(SUITE / "translation_study.elf"),
    )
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
        row = dict(case=name, command=cmd, **provenance, **geometry(out))
        manifest.append(row)
        print(f"Guest completed {name}", flush=True)
        return out, row

    for cpu in ("atomic", "timing", "minor", "o3"):
        run(
            "native-" + cpu,
            PROFILE
            + ["--cpu", cpu, "--caches", "--guest", "paging_1g", "--page1g"],
        )
        for mode in ("uncached", "stage1", "combined", "hybrid"):
            out, row = run(
                f"split-{cpu}-{mode}",
                PROFILE
                + [
                    "--cpu",
                    cpu,
                    "--caches",
                    "--guest",
                    "translation_study",
                    "--nested-tlb",
                    mode,
                    "--tlb-timing",
                    "illustrative",
                ],
            )
            evidence = struct.unpack("<5Q", (out / "study.bin").read_bytes())
            assert evidence == (0x3CA5, 0x801000, 0x181, 0x3C, 0x76), evidence
            row["split_and_remap"] = [hex(n) for n in evidence]
    run("smt", ["--hierarchy"], "se.py")
    run(
        "native-1g-disabled",
        PROFILE + ["--cpu", "timing", "--guest", "paging_1g"],
    )
    run(
        "takeover",
        PROFILE
        + [
            "--cpu",
            "timing",
            "--caches",
            "--guest",
            "pae",
            "--switch-to",
            "o3",
        ],
    )
    ckpt, _ = run(
        "checkpoint",
        PROFILE
        + [
            "--cpu",
            "timing",
            "--caches",
            "--guest",
            "pae",
            "--pae-checkpoint",
        ],
    )
    run(
        "restore",
        PROFILE
        + [
            "--cpu",
            "timing",
            "--caches",
            "--guest",
            "pae",
            "--restore",
            str(ckpt / "checkpoint"),
        ],
    )
    for cpu in ("atomic", "timing"):
        for mode in ("uncached", "stage1", "combined", "hybrid"):
            for fill in ("eager", "stlb_first"):
                out, row = run(
                    f"fixture-{mode}-{cpu}-{fill}",
                    PROFILE
                    + [
                        "--cpu",
                        cpu,
                        "--combined-fixture",
                        "--nested-tlb",
                        mode,
                        "--tlb-timing",
                        "illustrative",
                        "--tlb-fill",
                        fill,
                        "--caches",
                    ],
                )
                if mode == "hybrid" and fill == "eager":
                    st = stats(out)
                    assert (
                        st[
                            "system.cpu.mmu.dtb.hierarchy.superseded::guestRead"
                        ]
                        > 0
                    )
                row["observations"] = re.findall(
                    r"Combined ([^\n]+ guest=\d+ ept=\d+ byte=0x[0-9a-f]+ ticks=\d+ translation_ticks=\d+)",
                    (out / "console.log").read_text(),
                )
                assert row[
                    "observations"
                ], f"No isolated byte-load evidence in {out}"
        for inclusion in ("independent", "inclusive"):
            run(
                f"replacement-{cpu}-{inclusion}",
                PROFILE
                + [
                    "--cpu",
                    cpu,
                    "--combined-fixture",
                    "--nested-tlb",
                    "combined",
                    "--tlb-inclusion",
                    inclusion,
                    "--tlb-timing",
                    "illustrative",
                    "--tlb-bank",
                    "stlbCommon",
                    "1",
                    "2",
                    "--caches",
                ],
            )
    for policy, index in (("fifo", "vpn"), ("random", "xor")):
        run(
            f"policy-{policy}",
            PROFILE
            + [
                "--cpu",
                "timing",
                "--caches",
                "--guest",
                "paging_1g",
                "--page1g",
                "--tlb-replacement",
                policy,
                "--tlb-index",
                index,
                "--tlb-seed",
                "7",
                "--tlb-cycles",
                "2",
                "3",
                "5",
            ],
        )
    modes = ("native", "uncached", "stage1", "combined", "hybrid")
    arms = [(m, "geometry") for m in modes] + [
        (m, "illustrative") for m in ("native", "combined")
    ]
    for pages in (32, 65, 128):
        values, counts = reference(pages, base, code_page)
        for mode, timing in arms:
            suffix = "" if timing == "geometry" else "-" + timing
            out, row = run(
                f"{mode}-{pages}{suffix}",
                PROFILE
                + [
                    "--cpu",
                    "timing",
                    "--caches",
                    "--guest",
                    "translation_study",
                    "--benchmark-pages",
                    str(pages),
                    "--tlb-timing",
                    timing,
                ]
                + (
                    ["--benchmark-native"]
                    if mode == "native"
                    else ["--nested-tlb", mode]
                ),
            )
            assert (
                struct.unpack("<4Q", (out / "study.bin").read_bytes())
                == values
            )
            s = stats(out)
            dtb = "system.cpu.mmu.dtb."
            itb = "system.cpu.mmu.itb."
            lower = "system.cpu.mmu.stlb."

            def hits(level, side):
                return {
                    k: s[level + "hierarchy.hits::" + k + side]
                    for k in ("native", "guest", "combined")
                }

            l1hits, lowerhits = hits(dtb, "Read"), hits(lower, "Read")
            reads = s[dtb + "walker.traffic.guestReads"]
            walks = s[dtb + "walker.traffic.starts::guest"]
            if mode == "native":
                assert (
                    l1hits["native"],
                    lowerhits["native"],
                    walks,
                    reads,
                ) == (*counts, 4 * counts[2])
            row.update(
                loads=4096,
                pages=pages,
                fingerprint=hex(values[2]),
                checksum=hex(values[3]),
                l1_data_hits=l1hits,
                stlb_data_hits=lowerhits,
                data_walks=walks,
                guest_data_descriptor_reads=reads,
                ept_data_descriptor_reads=s[dtb + "walker.traffic.eptReads"],
                l1_fetch_hits=hits(itb, "Fetch"),
                stlb_fetch_hits=hits(lower, "Fetch"),
                guest_fetch_descriptor_reads=s[
                    itb + "walker.traffic.guestReads"
                ],
                ept_fetch_descriptor_reads=s[itb + "walker.traffic.eptReads"],
                ticks=s["simTicks"],
            )
    print(f"Verified {len(manifest)} hierarchy cases", flush=True)
    (args.outdir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()

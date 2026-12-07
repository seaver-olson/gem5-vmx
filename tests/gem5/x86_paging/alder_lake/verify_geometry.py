#!/usr/bin/env python3
"""Check the actual emitted gem5 config.ini against the i9 P-core CPUID rows."""

import argparse
import configparser
from pathlib import Path

# CPUID.18H subleaf -> (raw EBX, ECX, EDX), 12900K Golden Cove.
RAW = {
    1: (0x00080001, 0x20, 0x4022),
    2: (0x00080006, 0x04, 0x4022),
    3: (0x0010000F, 0x01, 0x4125),  # Store-only: intentionally not modeled.
    4: (0x00040001, 0x10, 0x4024),
    5: (0x00040006, 0x08, 0x4024),
    6: (0x00080008, 0x01, 0x4124),
    7: (0x00080007, 0x80, 0x4043),
    8: (0x00080009, 0x80, 0x4043),
}
LAYOUT = {"itb": (1, 2), "dtb": (4, 5, 6), "stlb": (7, 8)}


def decode(leaf):
    ebx, sets, _ = RAW[leaf]
    ways = ebx >> 16
    shifts = tuple(s for i, s in enumerate((12, 21, 22, 30)) if ebx & (1 << i))
    return sets, ways, shifts


def require(actual, expected, field):
    if actual != expected:
        raise SystemExit(f"{field}: got {actual!r}, expected {expected!r}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("ini", type=Path)
    p.add_argument("--caches", action="store_true")
    p.add_argument("--cpu-path", default="system.cpu")
    args = p.parse_args()
    cfg = configparser.ConfigParser(interpolation=None)
    with args.ini.open() as f:
        cfg.read_file(f)
    mmu = args.cpu_path + ".mmu"
    for name, leaves in LAYOUT.items():
        level = cfg[f"{mmu}.{name}"]
        if name in ("itb", "dtb"):
            require(level["next_level"], f"{mmu}.stlb", name + " next level")
        else:
            require(level.getint("overlap_bank_vpn_bit"), 7, "STLB bank bit")
        banks = level["banks"].split()
        require(len(banks), len(leaves), name + " bank count")
        for path, leaf in zip(banks, leaves):
            b = cfg[path]
            actual = (
                b.getint("sets"),
                b.getint("ways"),
                tuple(map(int, b["page_shifts"].split())),
            )
            require(actual, decode(leaf), path)
            require(b.getint("threads"), 1, path + " active threads")
            sets, ways, shifts = actual
            print(
                f"PASS CPUID.18H:{leaf} {name}: {sets}x{ways}={sets*ways}; shifts {shifts}"
            )
    if args.caches:
        require(
            cfg["system"].getint("cache_line_size"), 64, "Cache-line bytes"
        )
        for name, kib, ways in (
            ("icache", 32, 8),
            ("dcache", 48, 12),
            ("l2cache", 1280, 10),
        ):
            cache = cfg[f"system.{name}"]
            require(
                (cache.getint("size"), cache.getint("assoc")),
                (kib * 1024, ways),
                name,
            )
            print(f"PASS {name}: {kib} KiB, {ways}-way")
    print("Geometry only. Store-only TLB and physical timing not validated.")


if __name__ == "__main__":
    main()

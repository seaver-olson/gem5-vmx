# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause

"""Verify the machine, VM entry, EPT traffic and disk userspace together."""

import argparse
import configparser
import gzip
import hashlib
import re
from pathlib import Path


def check_file(path, name, digest):
    assert path.name == name, path
    checksum = hashlib.sha256()
    with path.open("rb") as data:
        for block in iter(lambda: data.read(1024 * 1024), b""):
            checksum.update(block)
    actual = checksum.hexdigest()
    assert actual == digest, f"{path}: SHA-256 {actual}"


def check_machine(cfg, vmx, cpu):
    core = "board.processor.cores.core"
    assert cfg.getboolean("root", "full_system")
    assert cfg["board"]["mem_mode"] == "timing"
    assert (
        cfg[core]["type"]
        == {"timing": "BaseTimingSimpleCPU", "o3": "BaseO3CPU"}[cpu]
    )
    assert not cfg.getboolean(core, "switched_out")
    assert cfg[core + ".isa"]["type"] == "X86ISA"
    mmu = core + ".mmu"
    stlb = mmu + ".stlb" if vmx else "Null"
    assert cfg[mmu]["stlb"] == stlb
    for side in ("i", "d"):
        tlb = cfg[mmu + "." + side + "tb"]
        assert tlb["next_level"] == stlb
        port = cfg[tlb["walker"]]["port"]
        cache = f"{side}ptw_caches" if vmx else f"x86_{side}walker_cache0"
        assert port == f"board.cache_hierarchy.{cache}.cpu_side", port
        assert cfg[port.rsplit(".", 1)[0]]["size"] == "8192"
        if not vmx:
            assert (tlb["size"], tlb["banks"]) == ("64", "")
    if vmx:
        assert cfg[mmu]["nested_mode"] == "combined"
        assert cfg[stlb]["overlap_bank_vpn_bit"] == "7"
        banks = {
            "itb": [(32, 8, "12", "dynamic"), (4, 8, "21 22", "private")],
            "dtb": [
                (16, 4, "12", "fixed"),
                (8, 4, "21 22", "fixed"),
                (1, 8, "30", "fixed"),
            ],
            "stlb": [
                (128, 8, "12 21 22", "fixed"),
                (128, 8, "12 30", "fixed"),
            ],
        }
        for level, expected in banks.items():
            tlb = cfg[mmu + "." + level]
            assert tlb["lookup_cycles"] == ("8" if level == "stlb" else "1")
            actual = [
                (
                    cfg.getint(b, "sets"),
                    cfg.getint(b, "ways"),
                    cfg[b]["page_shifts"],
                    cfg[b]["sharing"],
                )
                for b in tlb["banks"].split()
            ]
            assert actual == expected, (level, actual)
    return mmu


def verify(outdir, vmx, cpu, init):
    cfg = configparser.ConfigParser(interpolation=None, strict=False)
    with (outdir / "config.ini").open() as data:
        cfg.read_file(data)
    mmu = check_machine(cfg, vmx, cpu)
    work = cfg["board.workload"]
    assert work["type"] == "X86FsLinux"
    assert bool(work["bootloader"]) == vmx
    if vmx:
        assert Path(work["bootloader"]).name == "monitor.elf"
    assert "root=/dev/hda1" in work["command_line"].split()
    check_file(
        Path(work["object_file"]),
        "x86-linux-kernel-5.4.49-1.0.0",
        "da3d5e7dbf696b977f635d1123e06b324af873183d90111101ced005dc64e174",
    )
    image = cfg["board.pc.south_bridge.ide.disks.image.child"]
    assert image["type"] == "RawDiskImage" and image.getboolean("read_only")
    check_file(
        Path(image["image_file"]),
        "x86-ubuntu-18.04-img-1.0.0",
        "00aed79a5b91fbd97885944c3f70511e19756d4f6ae9e13e15322ab9c8759905",
    )

    # This message is emitted after a successful architectural transition.
    with gzip.open(outdir / "vmx.log.gz", "rt") as trace:
        launches = [
            line.strip()
            for line in trace
            if "VMLAUNCH entered VMX non-root" in line
        ]
    assert len(launches) == int(vmx), launches
    if vmx:
        assert "at 0x1000000 using VMCS" in launches[0], launches
    # Use the last completed dump in case an operator requested interim stats.
    dumps = (
        (outdir / "stats.txt")
        .read_text()
        .rsplit("---------- End Simulation Statistics", 1)
    )
    assert len(dumps) == 2, "missing completed statistics dump"
    stats = dumps[0].rsplit("---------- Begin Simulation Statistics", 1)[-1]
    for field in ("dtb.combined.userEptReads", "dtb.walker.traffic.eptReads"):
        name = f"{mmu}.{field}"
        count = re.search(rf"^{re.escape(name)}\s+(\d+)\s", stats, re.M)
        assert count and (int(count[1]) > 0) == vmx, name

    serial = (outdir / "board.pc.com_1.device").read_text(errors="replace")
    assert "Kernel panic" not in serial and "Oops:" not in serial
    assert "VFS: Mounted root (ext4 filesystem)" in serial
    if init == "systemd":
        assert re.search(
            r"systemd\[1\]: systemd \d+ running in system mode", serial
        )
    else:
        assert "init=/root/gem5_init.sh" in work["command_line"].split()
    native = "NATIVE_USERSPACE_OK"
    nested = "VMX_GUEST_USERSPACE_OK"
    lines = serial.splitlines()
    assert "Linux 5.4.49" in lines and "/etc/os-release: OK" in lines
    assert lines.count(nested) == int(vmx), nested
    assert lines.count(native) == int(not vmx), native
    stdout = (outdir / "simout.txt").read_text()
    assert re.search(
        r"^Stopped at tick \d+ \(m5_exit instruction encountered, "
        r"code=0\)$",
        stdout,
        re.M,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outdir", type=Path)
    parser.add_argument("mode", choices=("native", "vmx"))
    parser.add_argument("--cpu", choices=("timing", "o3"), default="timing")
    parser.add_argument(
        "--init", choices=("systemd", "early"), default="systemd"
    )
    args = parser.parse_args()
    verify(args.outdir, args.mode == "vmx", args.cpu, args.init)

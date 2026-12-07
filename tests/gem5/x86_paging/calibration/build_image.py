# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause
"""Build the same Linux kernel and built-in initramfs for QEMU and gem5."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--linux",
        type=Path,
        required=True,
        help="Clean Linux 5.4.49 source directory",
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--cc", default="gcc")
    args = parser.parse_args()
    src = args.linux.resolve()
    out = args.out.resolve()
    obj = out / "kernel"
    obj.mkdir(parents=True, exist_ok=True)
    subprocess.run(["make", "-C", HERE, "page-chase"], check=True)
    shutil.copyfile(HERE / "page-chase", out / "page-chase")
    (out / "page-chase").chmod(0o755)
    subprocess.run(
        [
            args.cc,
            "-static",
            "-Os",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            REPO / "include",
            HERE / "init.c",
            REPO / "util/m5/src/abi/x86/m5op.S",
            "-o",
            out / "init",
        ],
        check=True,
    )
    listing = out / "initramfs.list"
    if any(c.isspace() for c in str(out)):
        parser.error("Linux gen_init_cpio requires input paths without spaces")
    listing.write_text(
        "dir /dev 0755 0 0\ndir /proc 0555 0 0\ndir /sys 0555 0 0\n"
        "nod /dev/console 0600 0 0 c 5 1\nnod /dev/ttyS0 0600 0 0 c 4 64\n"
        f"file /init {out}/init 0755 0 0\n"
        f"file /page-chase {out}/page-chase 0755 0 0\n"
    )
    for name in ["init", "page-chase"]:
        os.utime(out / name, (0, 0))
    env = dict(
        os.environ,
        KBUILD_BUILD_TIMESTAMP="2020-06-24 00:00:00 UTC",
        KBUILD_BUILD_VERSION="1",
        KBUILD_BUILD_USER="gem5",
        KBUILD_BUILD_HOST="calibration",
    )
    make = [
        "make",
        "-C",
        src,
        f"O={obj}",
        "ARCH=x86_64",
        f"CC={args.cc}",
        f"HOSTCC={args.cc}",
    ]
    subprocess.run(
        make + [f"KCONFIG_ALLCONFIG={HERE / 'kernel.config'}", "allnoconfig"],
        check=True,
        env=env,
    )
    subprocess.run(
        [
            src / "scripts/config",
            "--file",
            obj / ".config",
            "--set-str",
            "INITRAMFS_SOURCE",
            listing,
        ],
        check=True,
    )
    subprocess.run(make + ["olddefconfig"], check=True, env=env)
    # The archived executable may have the same mtime across source revisions.
    # Rebuild the generated initramfs whenever the image builder runs.
    (obj / "usr/initramfs_data.cpio.gz").unlink(missing_ok=True)
    (obj / "usr/initramfs_data.cpio").unlink(missing_ok=True)
    subprocess.run(make + [f"-j{args.jobs}", "bzImage"], check=True, env=env)
    shutil.copyfile(obj / "vmlinux", out / "vmlinux")
    shutil.copyfile(obj / "arch/x86/boot/bzImage", out / "bzImage")
    shutil.copyfile(obj / ".config", out / "kernel.config")
    names = ("vmlinux", "bzImage", "page-chase", "init", "kernel.config")
    manifest = {
        n: hashlib.sha256((out / n).read_bytes()).hexdigest() for n in names
    }
    (out / "manifest.json").write_text(
        json.dumps({"sha256": manifest}, indent=2) + "\n"
    )


if __name__ == "__main__":
    main()

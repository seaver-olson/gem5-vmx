# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause

import subprocess
from pathlib import Path

from testlib import (
    UniqueFixture,
    config,
    constants,
    gem5_verify_config,
    verifier,
)
from verify_boot import verify

here = Path(__file__).resolve().parent
repo = Path(config.base_dir)
example = repo / "configs/example/gem5_library/x86-vmx-linux.py"
monitor = repo / "util/x86-vmx-monitor/monitor.elf"
resources = config.bin_path or here.parent / "resources"


class MonitorFixture(UniqueFixture):
    def _init(self, target):
        self.name = str(target)

    def _setup(self, testitem):
        subprocess.run(["make", "-C", self.target.parent], check=True)


class CheckLinuxBoot(verifier.Verifier):
    def __init__(self, vmx):
        super().__init__()
        self.vmx = vmx

    def test(self, params):
        outdir = Path(params.fixtures[constants.tempdir_fixture_name].path)
        verify(outdir, self.vmx, "timing", "systemd")


class CheckRejectedBootloaders(verifier.Verifier):
    def test(self, params):
        out = Path(params.fixtures[constants.tempdir_fixture_name].path)
        binary = params.fixtures[constants.gem5_binary_fixture_name].path
        kernel = Path(resources) / "x86-linux-kernel-5.4.49-1.0.0"
        for label, path, message in (
            ("non-elf", here / "guest.sh", "statically linked x86-64 ELF"),
            ("overlap", kernel, "overlaps a workload image"),
        ):
            log = out / f"{label}.log"
            with log.open("w") as stream:
                run = subprocess.run(
                    [
                        binary,
                        "-d",
                        str(out / label),
                        str(example),
                        "--resource-directory",
                        str(resources),
                        "--monitor",
                        str(path),
                        "--max-ticks",
                        "1",
                    ],
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    timeout=120,
                )
            assert run.returncode != 0 and message in log.read_text(), log


for vmx in (False, True):
    mode = "vmx" if vmx else "native"
    gem5_verify_config(
        name=f"x86-linux-disk-{mode}",
        config=str(example),
        config_args=[
            "--resource-directory",
            str(resources),
            "--readfile",
            str(here / "guest.sh"),
        ]
        + (["--monitor", str(monitor)] if vmx else []),
        gem5_args=["--debug-flags=VMX", "--debug-file=vmx.log.gz"],
        fixtures=[MonitorFixture(monitor)] if vmx else [],
        verifiers=[CheckLinuxBoot(vmx)]
        + ([] if vmx else [CheckRejectedBootloaders()]),
        valid_isas=(constants.x86_tag, constants.all_compiled_tag),
        valid_hosts=(constants.host_x86_64_tag,),
        valid_variants=(constants.opt_tag,),
        length=constants.long_tag,
    )

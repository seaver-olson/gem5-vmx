# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Seaver Olson
"""One diskless Linux workload, with a choice of simulated x86 CPU."""

import argparse
from pathlib import Path

import m5

from gem5.components.boards.x86_board import X86Board
from gem5.components.cachehierarchies.classic.private_l1_cache_hierarchy import (
    PrivateL1CacheHierarchy,
)
from gem5.components.memory import SingleChannelSimpleMemory
from gem5.components.processors.cpu_types import CPUTypes
from gem5.components.processors.simple_processor import SimpleProcessor
from gem5.isas import ISA

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--cpu", choices=("atomic", "timing", "o3"), default="atomic"
)
args = parser.parse_args()
kernel = Path(__file__).resolve().parent / "images" / "vmlinux"
if not kernel.is_file():
    parser.error("Missing images/vmlinux; run ./build.sh first")

board = X86Board(
    clk_freq="2GHz",
    processor=SimpleProcessor(
        cpu_type={
            "atomic": CPUTypes.ATOMIC,
            "timing": CPUTypes.TIMING,
            "o3": CPUTypes.O3,
        }[args.cpu],
        isa=ISA.X86,
        num_cores=1,
        clk_freq="2GHz",
    ),
    memory=SingleChannelSimpleMemory(
        size="128MiB", latency="30ns", latency_var="0ns", bandwidth="12.8GiB/s"
    ),
    cache_hierarchy=PrivateL1CacheHierarchy(
        l1i_size="16KiB", l1d_size="16KiB"
    ),
)
# Reuse the standard board and Linux boot setup, without attaching a disk.
board._set_fullsystem(True)
board.workload.object_file = str(kernel)
board.workload.command_line = (
    "console=ttyS0,115200 earlyprintk=ttyS0 rdinit=/init "
    "nokaslr nopti nosmp noapic nolapic_timer norandmaps lpj=1000000 "
    "tsc=reliable clocksource=tsc loglevel=7 panic=-1"
)
board.pc.com_1.device.outfile = "stdoutput"
root = board._pre_instantiate()
m5.instantiate()
board._post_instantiate()
event = m5.simulate(30_000_000_000_000)
print(
    f"gem5: {event.getCause()} (code {event.getCode()}, tick {m5.curTick()})"
)
if (
    event.getCause() != "m5_exit instruction encountered"
    or event.getCode() != 0
):
    raise SystemExit(event.getCode() or 1)

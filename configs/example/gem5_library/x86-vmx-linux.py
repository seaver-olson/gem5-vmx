# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause

"""Boot an Ubuntu disk directly or through the example x86 VMX monitor."""

import argparse
from pathlib import Path

from gem5.components.boards.x86_board import X86Board
from gem5.components.cachehierarchies.classic.private_l1_shared_l2_cache_hierarchy import (
    PrivateL1SharedL2CacheHierarchy,
)
from gem5.components.cachehierarchies.classic.private_l1_shared_l2_walk_cache_hierarchy import (
    PrivateL1SharedL2WalkCacheHierarchy,
)
from gem5.components.memory import SingleChannelDDR3_1600
from gem5.components.processors.cpu_types import CPUTypes
from gem5.components.processors.simple_processor import SimpleProcessor
from gem5.isas import ISA
from gem5.resources.resource import (
    BootloaderResource,
    obtain_resource,
)
from gem5.simulate.simulator import Simulator
from gem5.utils.requires import requires

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--monitor", type=Path, help="Static x86-64 monitor ELF")
parser.add_argument("--cpu", choices=("timing", "o3"), default="timing")
parser.add_argument("--readfile", type=Path, help="Shell script for Ubuntu")
parser.add_argument("--init", choices=("systemd", "early"), default="systemd")
parser.add_argument("--resource-directory", help="gem5 resource cache")
parser.add_argument("--max-ticks", type=int, default=30_000_000_000_000)
args = parser.parse_args()

requires(isa_required=ISA.X86)
processor = SimpleProcessor(
    cpu_type=CPUTypes[args.cpu.upper()],
    isa=ISA.X86,
    num_cores=1,
    clk_freq="3GHz",
)
bootloader = None
hierarchy = PrivateL1SharedL2CacheHierarchy
if args.monitor:
    hierarchy = PrivateL1SharedL2WalkCacheHierarchy
    bootloader = BootloaderResource(local_path=str(args.monitor.resolve(True)))
    processor.get_cores()[0].get_mmu().configureHierarchy(
        profile="alder-lake-p", timing="illustrative", nested="combined"
    )

board = X86Board(
    clk_freq="3GHz",
    processor=processor,
    memory=SingleChannelDDR3_1600(size="256MiB"),
    cache_hierarchy=hierarchy(
        l1d_size="32KiB", l1i_size="32KiB", l2_size="256KiB"
    ),
)
kernel_args = board.get_default_kernel_args()
if args.init == "early":
    # The image's init reads the script into /tmp on its writable COW disk.
    kernel_args += ["rw", "init=/root/gem5_init.sh"]

board.set_kernel_disk_workload(
    kernel=obtain_resource(
        "x86-linux-kernel-5.4.49",
        resource_version="1.0.0",
        resource_directory=args.resource_directory,
    ),
    disk_image=obtain_resource(
        "x86-ubuntu-18.04-img",
        resource_version="1.0.0",
        resource_directory=args.resource_directory,
    ),
    bootloader=bootloader,
    kernel_args=kernel_args,
    readfile=str(args.readfile.resolve(True)) if args.readfile else None,
)
simulator = Simulator(board=board, max_ticks=args.max_ticks)
simulator.run()
cause = simulator.get_last_exit_event_cause()
code = simulator.get_last_exit_event_code()
print(f"Stopped at tick {simulator.get_current_tick()} ({cause}, code={code})")
if cause != "m5_exit instruction encountered" or code:
    raise SystemExit(1)

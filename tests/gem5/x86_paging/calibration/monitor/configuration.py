# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause

"""Load the gem5-only monitor and the unmodified Linux ELF into X86Board."""

import struct
from pathlib import Path

import m5

PRIVATE_BASE = 254 << 20
RAM_END = 256 << 20


def reserve_monitor_memory(board):
    """Give native and EPT Linux the same firmware memory map."""
    if board.mem_ranges[0].size() != RAM_END:
        raise ValueError("The calibration monitor requires 256 MiB RAM")
    entries = list(board.workload.e820_table.entries)
    usable = next(e for e in entries if int(e.addr) == 0x100000)
    usable.size = f"{PRIVATE_BASE - 0x100000}B"


def configure_ept(board, kernel_path, monitor_path):
    """Boot the monitor first, with Linux as an extra ELF at its own paddr."""
    kernel_path = Path(kernel_path).resolve()
    monitor_path = Path(monitor_path).resolve(strict=True)
    with kernel_path.open("rb") as kernel:
        header = kernel.read(64)
        if header[:6] != b"\x7fELF\x02\x01" or struct.unpack_from(
            "<HH", header, 16
        ) != (2, 62):
            raise ValueError("Expected a little-endian x86-64 Linux ELF")
        entry, phoff = struct.unpack_from("<QQ", header, 24)
        size, count = struct.unpack_from("<HH", header, 54)
        kernel.seek(phoff)
        executable_entry = False
        for _ in range(count):
            kind, flags, _, _, addr, _, memsz, _ = struct.unpack_from(
                "<II6Q", kernel.read(size)
            )
            if kind == 1:
                if addr < 0x100000 or addr + memsz > PRIVATE_BASE:
                    raise ValueError("Kernel PT_LOAD outside guest RAM")
                executable_entry |= bool(
                    flags & 1 and addr <= entry < addr + memsz
                )
        if not executable_entry:
            raise ValueError("Kernel requires a physical 64-bit entry point")
    reserve_monitor_memory(board)
    record = Path(m5.options.outdir).resolve() / "monitor-boot.bin"
    record.write_bytes(struct.pack("<QQ", 0x354D564C494E5558, entry))
    workload = board.workload
    workload.object_file = str(monitor_path)
    workload.load_addr_mask = (1 << 64) - 1
    workload.extras = [str(kernel_path), str(record)]
    workload.extras_addrs = [(1 << 64) - 1, PRIVATE_BASE]

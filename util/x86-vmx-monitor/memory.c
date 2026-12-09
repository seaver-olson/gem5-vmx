// Copyright (c) 2026 Seaver Olson, Loyola University Chicago
// SPDX-License-Identifier: BSD-3-Clause

#include <asm/bootparam.h>
#include <asm/e820.h>

#include "monitor.h"

extern char private_start[], private_end[];
#define PAGE_TABLE __attribute__((aligned(4096)))
#define LARGE_PAGE (2ULL << 20)
enum
{
    Permissions = 7,
    Large = 1 << 7,
    Accessed = 1 << 8,
    Dirty = 1 << 9
};
enum
{
    Table = Permissions | Accessed,
    Leaf = Table | Dirty,
    WB = 6 << 3
};

static uint64_t host[3][512] PAGE_TABLE;
static uint64_t l4[512] PAGE_TABLE, l3[512] PAGE_TABLE, pd[2][512] PAGE_TABLE;
// The simulated EPT capability MSR advertises four-level, 4 KiB leaves.
static uint64_t ram_pt[127][512] PAGE_TABLE;
static uint64_t device_pt[3][512] PAGE_TABLE;

uint64_t
prepare_host_cr3(void)
{
    // Root-mode code, tables and stack are all in the first GiB. Linux may
    // reclaim the initial page tables as soon as the guest takes control.
    host[0][0] = (uintptr_t)host[1] | 3;
    host[1][0] = (uintptr_t)host[2] | 3;
    for (unsigned i = 0; i < 512; ++i) {
        host[2][i] = i * LARGE_PAGE | Large | 3;
    }
    return (uintptr_t)host;
}

static void
reserve_private_ram(struct boot_params *params)
{
    struct boot_e820_entry *map = params->e820_table;
    unsigned count = params->e820_entries;
    const uintptr_t start = (uintptr_t)private_start;
    const uintptr_t end = (uintptr_t)private_end;
    for (unsigned i = 0; i < count; ++i) {
        if (map[i].type != E820_RAM || map[i].addr != 0x100000) {
            continue;
        }
        if (map[i].addr + map[i].size != end) {
            die("expected 256 MiB of X86Board RAM", map[i].size);
        }
        if (count >= E820_MAX_ENTRIES_ZEROPAGE) {
            die("E820 table is full", count);
        }
        for (unsigned j = count; j > i + 1; --j) {
            map[j] = map[j - 1];
        }
        map[i].size = start - map[i].addr;
        map[i + 1] =
            (struct boot_e820_entry){start, end - start, E820_RESERVED};
        params->e820_entries = count + 1;
        return;
    }
    die("missing X86Board RAM in E820", count);
}

uint64_t
prepare_ept(struct boot_params *params)
{
    reserve_private_ram(params);
    l4[0] = (uintptr_t)l3 | Table;
    l3[0] = (uintptr_t)pd[0] | Table;
    l3[3] = (uintptr_t)pd[1] | Table;
    for (unsigned i = 0; i < sizeof(ram_pt) / sizeof(ram_pt[0]); ++i) {
        pd[0][i] = (uintptr_t)ram_pt[i] | Table;
        for (unsigned j = 0; j < 512; ++j) {
            uint64_t pa = i * LARGE_PAGE + j * 4096;
            bool hole = pa >= ISA_START_ADDRESS && pa < ISA_END_ADDRESS;
            ram_pt[i][j] = pa | Leaf | (hole ? 0 : WB);
        }
    }
    // Uncached I/O APIC, local APIC and m5ops pages. IDE uses port I/O.
    const uint32_t devices[] = {0xfec00000, 0xfee00000, 0xffff0000};
    for (unsigned i = 0; i < 3; ++i) {
        uint64_t pa = devices[i];
        pd[1][(pa >> 21) & 511] = (uintptr_t)device_pt[i] | Table;
        unsigned pages = i == 2 ? 16 : 1;
        for (unsigned j = 0; j < pages; ++j, pa += 4096) {
            device_pt[i][(pa >> 12) & 511] = pa | Leaf;
        }
    }
    // Write-back EPT structures, four levels and accessed/dirty enabled.
    return (uintptr_t)l4 | 6 | (3 << 3) | (1 << 6);
}

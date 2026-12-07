// Copyright (c) 2026 Seaver Olson, Loyola University Chicago
// SPDX-License-Identifier: BSD-3-Clause

// Single-vCPU gem5 X86Board monitor for the trusted calibration Linux image.
// Use the same VMCS setup and VMX instruction probes as the bare-metal study.
#define TRANSLATION_STUDY
#include "../../vmresume.c"

#define TABLE __attribute__((aligned(4096)))
#define PRIVATE_BASE 0x0fe00000ull
static uint64_t host_tables[3][512] TABLE;
static uint64_t ept_l4[512] TABLE, ept_l3[512] TABLE;
static uint64_t ram_pd[512] TABLE, ram_pt[127][512] TABLE;
static uint64_t mmio_pd[512] TABLE, mmio_pt[3][512] TABLE;
static uint64_t host_gdt[16];
static uint64_t boot_cr3;
static struct __attribute__((packed))
{
    uint16_t limit;
    uint64_t base;
} boot_gdtr;

extern void launch_linux(void) __attribute__((noreturn));
extern uint64_t probe_msr(unsigned index, unsigned write, uint64_t value);

static void
serial_char(char c)
{
    __asm__ volatile("outb %0, %w1" ::"a"(c), "d"(0x3f8));
}

static void
serial_hex(uint64_t value)
{
    for (int shift = 60; shift >= 0; shift -= 4) {
        serial_char("0123456789abcdef"[(value >> shift) & 15]);
    }
    serial_char(' ');
}

static void
stop(unsigned reason)
{
    serial_char('!');
    serial_hex(reason);
    serial_hex(read_field(0x4400)); // VM-instruction error
    serial_hex(read_field(0x681e)); // guest RIP
    serial_hex(read_field(0x6400)); // exit qualification
    serial_hex(read_field(0x2400)); // guest physical address
    serial_char('\n');
    if (reason == 0x80000021) {
        const unsigned state[] = {0x6800, 0x6802, 0x6804, 0x6820,
                                  0x2806, 0x6816, 0x6818, 0x4810,
                                  0x4812, 0x4824, 0x4826, 0x2800};
        for (unsigned i = 0; i < sizeof(state) / sizeof(state[0]); ++i) {
            serial_hex(read_field(state[i]));
        }
        serial_char('\n');
        for (unsigned i = 0; i < 8; ++i) {
            serial_hex(read_field(0x800 + 2 * i));
            serial_hex(read_field(0x6806 + 2 * i));
            serial_hex(read_field(0x4800 + 2 * i));
            serial_hex(read_field(0x4814 + 2 * i));
            serial_char('\n');
        }
    }
    check(0, reason + 1000);
}

void
bad_entry(void)
{
    stop(255);
}

static void
study_prepare(void)
{
    const volatile uint64_t *boot = (void *)PRIVATE_BASE;
    check(boot[0] == 0x354d564c494e5558ull, 900);
    __asm__ volatile("mov %%cr3, %0" : "=r"(boot_cr3));
    __asm__ volatile("sgdt %0" : "=m"(boot_gdtr));
    check(boot_gdtr.limit < sizeof(host_gdt), 901);
    for (unsigned i = 0; i <= boot_gdtr.limit; ++i) {
        ((uint8_t *)host_gdt)[i] = ((uint8_t *)boot_gdtr.base)[i];
    }
    typeof(boot_gdtr) private_gdtr = {boot_gdtr.limit, (uintptr_t)host_gdt};
    host_tables[0][0] = (uintptr_t)host_tables[1] | 3;
    host_tables[1][0] = (uintptr_t)host_tables[2] | 3;
    for (unsigned i = 0; i < 128; ++i) {
        host_tables[2][i] = ((uint64_t)i << 21) | 0x83;
    }
    __asm__ volatile("lgdt %0; mov %1, %%cr3" ::"m"(private_gdtr),
                     "r"(host_tables)
                     : "memory");

    // Four levels, 4 KiB leaves, A/D already set. WB for guest RAM; UC
    // for the firmware hole and device pages. No monitor RAM is mapped.
    ept_l4[0] = (uintptr_t)ept_l3 | 0x107;
    ept_l3[0] = (uintptr_t)ram_pd | 0x107;
    for (unsigned i = 0; i < 127; ++i) {
        ram_pd[i] = (uintptr_t)ram_pt[i] | 0x107;
        for (unsigned j = 0; j < 512; ++j) {
            uint64_t pa = ((uint64_t)i << 21) | (j << 12);
            uint64_t type = pa >= 0xa0000 && pa < 0x100000 ? 0 : 6;
            ram_pt[i][j] = pa | 0x307 | (type << 3);
        }
    }
    ept_l3[3] = (uintptr_t)mmio_pd | 0x107;
    const uint32_t device[] = {0xfec00000, 0xfee00000, 0xffff0000};
    for (unsigned i = 0; i < 3; ++i) {
        uint64_t pa = device[i];
        mmio_pd[(pa >> 21) & 511] = (uintptr_t)mmio_pt[i] | 0x107;
        unsigned pages = i == 2 ? 16 : 1;
        for (unsigned j = 0; j < pages; ++j, pa += 4096) {
            mmio_pt[i][(pa >> 12) & 511] = pa | 0x307;
        }
    }
}

static void
study_guest(void)
{
    const volatile uint64_t *boot = (void *)PRIVATE_BASE;
    field(0x201a, (uintptr_t)ept_l4 | 0x5e);
    field(0x4002, controls(0x48e, 1u << 31));
    field(0x401e, 2);
    // Give the kernel its original CR3 and boot descriptors. VMX requires
    // CR4.VMXE live, but the guest sees that host-owned bit as zero.
    field(0x6002, 1u << 13);
    field(0x6006, 0);
    field(0x6802, boot_cr3);
    field(0x6816, boot_gdtr.base);
    field(0x4810, boot_gdtr.limit);
    field(0x6818, 0);
    field(0x4812, 0);
    field(0x681c, 0x8fff0);
    field(0x681e, boot[1]);
    uint64_t efer = msr(0xc0000080);
    field(0x2806, efer);
    field(0x2c02, efer);
    field(0x4012, controls(0x490, (1u << 9) | (1u << 15)));
    field(0x400c, controls(0x48f, (1u << 9) | (3u << 20)));
    launch_linux();
}

struct GuestRegisters
{
    uint64_t ax, bx, cx, dx, si, di, bp;
    uint64_t r8, r9, r10, r11, r12, r13, r14, r15;
};

// Fields loaded and saved by VM entry/exit require guest-side emulation.
static unsigned
msr_field(uint32_t index)
{
    switch (index) {
        case 0xc0000080:
            return 0x2806;
        case 0xc0000100:
            return 0x680e;
        case 0xc0000101:
            return 0x6810;
        case 0x174:
            return 0x482a;
        case 0x175:
            return 0x6824;
        case 0x176:
            return 0x6826;
        default:
            return 0;
    }
}

void
handle_exit(struct GuestRegisters *r)
{
    uint32_t reason = read_field(0x4402);
    uint64_t length = read_field(0x440c);
    field(0x4016, 0); // previous entry injection, if any, was delivered
    if (reason == 10) {
        uint32_t leaf = r->ax, a, b, c, d;
        __asm__ volatile("cpuid"
                         : "=a"(a), "=b"(b), "=c"(c), "=d"(d)
                         : "a"(leaf), "c"((uint32_t)r->cx));
        r->ax = a;
        r->bx = b;
        r->cx = leaf == 1 ? c & ~(1u << 5) : c; // single guest, no nesting
        // The VMX profile does not support enabling RDTSCP for a guest.
        r->dx = leaf == 0x80000001 ? d & ~(1u << 27) : d;
    } else if (reason == 31 || reason == 32) {
        uint32_t index = r->cx;
        uint64_t value = (r->dx << 32) | (uint32_t)r->ax;
        unsigned encoding = msr_field(index);
        int gp = 0;
        if (encoding) {
            if (reason == 31) {
                value = read_field(encoding);
            } else {
                field(encoding, value);
            }
        } else if (index == 0x3a || (index >= 0x480 && index <= 0x4a0)) {
            gp = 1;
        } else {
            // This is a trusted, single-guest simulator workload. Delegate
            // other modeled MSRs to the same simulated ISA as native Linux.
            value = probe_msr(index, reason == 32, value);
            gp = fault_vector != 0;
        }
        if (gp) {
            field(0x4018, 0);
            field(0x4016, (1u << 31) | (1u << 11) | (3u << 8) | 13);
            return;
        }
        if (reason == 31) {
            r->ax = (uint32_t)value;
            r->dx = value >> 32;
        }
    } else {
        stop(reason);
    }
    check(length && length <= 15, 902);
    field(0x681e, read_field(0x681e) + length);
}

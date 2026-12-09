// Copyright (c) 2026 Seaver Olson, Loyola University Chicago
// SPDX-License-Identifier: BSD-3-Clause

// A single trusted guest on gem5's x86 board. Root-mode state stays private
// across exits while guest RAM and board devices are identity-mapped by EPT.
#include <asm/vmx.h>

#include "monitor.h"

static uint32_t vmxon_region[1024] __attribute__((aligned(4096)));
static uint32_t vmcs_region[1024] __attribute__((aligned(4096)));
static uint64_t host_gdt[16];
static uint64_t host_idt[512] __attribute__((aligned(16)));

static void
serial(char c)
{
    __asm__ volatile("outb %0, %w1" ::"a"(c), "d"(0x3f8));
}

_Noreturn void
die(const char *message, uint64_t value)
{
    while (*message) {
        serial(*message++);
    }
    serial(' ');
    for (int shift = 60; shift >= 0; shift -= 4) {
        serial("0123456789abcdef"[(value >> shift) & 15]);
    }
    serial('\n');
    fatal_entry();
    __builtin_unreachable();
}

static uint64_t
rdmsr(uint32_t reg)
{
    uint32_t low, high;
    __asm__ volatile("rdmsr" : "=a"(low), "=d"(high) : "c"(reg));
    return ((uint64_t)high << 32) | low;
}

static void
put(unsigned field, uint64_t value)
{
    unsigned char failed;
    __asm__ volatile("vmwrite %2, %1; setbe %0"
                     : "=qm"(failed)
                     : "r"((uint64_t)field), "r"(value)
                     : "cc", "memory");
    if (failed) {
        die("VMWRITE failed for field", field);
    }
}

static uint64_t
get(unsigned field)
{
    uint64_t value;
    unsigned char failed;
    __asm__ volatile("vmread %2, %0; setbe %1"
                     : "=r"(value), "=qm"(failed)
                     : "r"((uint64_t)field)
                     : "cc");
    if (failed) {
        die("VMREAD failed for field", field);
    }
    return value;
}

_Noreturn void
entry_failure(void)
{
    die("VM entry failed, VM-instruction error", get(0x4400));
}

static uint32_t
controls(unsigned msr, uint32_t wanted)
{
    uint64_t allowed = rdmsr(msr);
    if (wanted & ~(allowed >> 32)) {
        die("unsupported VMX control in MSR", msr);
    }
    return (wanted | (uint32_t)allowed) & (allowed >> 32);
}

static void
enter_vmx(void)
{
    uint32_t revision = rdmsr(0x480) & 0x7fffffff;
    vmxon_region[0] = vmcs_region[0] = revision;
    uintptr_t pa = (uintptr_t)vmxon_region;
    unsigned char failed;
    __asm__ volatile("vmxon %1; setbe %0"
                     : "=qm"(failed)
                     : "m"(pa)
                     : "cc", "memory");
    if (failed) {
        die("VMXON failed", pa);
    }
    pa = (uintptr_t)vmcs_region;
    __asm__ volatile("vmclear %1; setbe %0"
                     : "=qm"(failed)
                     : "m"(pa)
                     : "cc", "memory");
    if (failed) {
        die("VMCLEAR failed", pa);
    }
    __asm__ volatile("vmptrld %1; setbe %0"
                     : "=qm"(failed)
                     : "m"(pa)
                     : "cc", "memory");
    if (failed) {
        die("VMPTRLD failed", pa);
    }
}

_Noreturn void
monitor_main(uintptr_t kernel_entry, struct boot_params *params)
{
    uint64_t eptp = prepare_ept(params);
    struct descriptor_ptr gdtr, idtr;
    __asm__ volatile("sgdt %0; sidt %1" : "=m"(gdtr), "=m"(idtr));
    if (gdtr.limit >= sizeof(host_gdt)) {
        die("unexpected bootstrap GDT limit", gdtr.limit);
    }
    for (unsigned i = 0; i <= gdtr.limit; ++i) {
        ((uint8_t *)host_gdt)[i] = ((uint8_t *)gdtr.base)[i];
    }
    for (unsigned v = 0; v < 256; ++v) {
        uintptr_t fn = (uintptr_t)(v == 13 ? gp_entry : fatal_entry);
        host_idt[2 * v] = (fn & 0xffff) | (8ULL << 16) | (0x8eULL << 40) |
                          ((fn & 0xffff0000) << 32);
        host_idt[2 * v + 1] = fn >> 32;
    }
    struct descriptor_ptr host_gdtr = {gdtr.limit, (uintptr_t)host_gdt};
    const uint16_t idt_limit = sizeof(host_idt) - 1;
    struct descriptor_ptr host_idtr = {idt_limit, (uintptr_t)host_idt};
    uint64_t cr0, cr3, cr4, root_cr3 = prepare_host_cr3();
    __asm__ volatile("mov %%cr0, %0; mov %%cr3, %1; mov %%cr4, %2"
                     : "=r"(cr0), "=r"(cr3), "=r"(cr4));
    cr0 = (cr0 | rdmsr(0x486)) & rdmsr(0x487);
    const uint64_t vmxe = 1U << 13;
    cr4 = (cr4 | vmxe | rdmsr(0x488)) & rdmsr(0x489);
    __asm__ volatile("lgdt %0; lidt %1; mov %2, %%cr0; mov %3, %%cr3;"
                     "mov %4, %%cr4" ::"m"(host_gdtr),
                     "m"(host_idtr), "r"(cr0), "r"(root_cr3), "r"(cr4)
                     : "memory");
    enter_vmx();
    put(PIN_CONTROLS, controls(0x48d, 0));
    put(PRIMARY_CONTROLS, controls(0x48e, 1U << 31));
    put(SECONDARY_CONTROLS, controls(0x48b, 1U << 1)); // enable EPT
    put(EPT_POINTER, eptp);
    put(LINK_POINTER, UINT64_MAX);
    put(ENTRY_CONTROLS, controls(0x490, (1U << 9) | (1U << 15)));
    put(EXIT_CONTROLS, controls(0x48f, (1U << 9) | (3U << 20)));
    uint64_t efer = rdmsr(0xc0000080);
    put(GUEST_EFER, efer);
    put(HOST_EFER, efer);
    put(CR4_MASK, vmxe);
    put(CR4_SHADOW, 0);
    put(GUEST_CR0, cr0);
    put(GUEST_CR3, cr3);
    put(GUEST_CR4, cr4);
    put(HOST_CR0, cr0);
    put(HOST_CR3, root_cr3);
    put(HOST_CR4, cr4);

    // X86FsLinux starts Linux with flat segments, 64-bit CS, an unusable
    // LDTR and a busy TSS. VMCS segment fields are spaced two encodings apart.
    const unsigned selectors[] = {16, 8, 16, 16, 16, 16, 0, 24};
    const unsigned rights[] = {0xc093, 0xa09b, 0xc093,  0xc093,
                               0xc093, 0xc093, 0x10000, 0x8b};
    for (unsigned i = 0; i < 8; ++i) {
        put(GUEST_ES + 2 * i, selectors[i]);
        put(GUEST_ES_BASE + 2 * i, 0);
        put(GUEST_ES_LIMIT + 2 * i, i == 7 ? 0x67 : i == 6 ? 0 : UINT32_MAX);
        put(GUEST_ES_AR + 2 * i, rights[i]);
        if (i != 6) { // host selectors omit LDTR
            put(HOST_ES + 2 * (i == 7 ? 6 : i), selectors[i]);
        }
    }
    put(GUEST_GDTR_BASE, gdtr.base);
    put(GUEST_GDTR_LIMIT, gdtr.limit);
    put(GUEST_IDTR_BASE, idtr.base);
    put(GUEST_IDTR_LIMIT, idtr.limit);
    put(HOST_GDTR_BASE, host_gdtr.base);
    put(HOST_IDTR_BASE, host_idtr.base);
    put(GUEST_RIP, kernel_entry);
    put(GUEST_RSP, 0);
    put(GUEST_RFLAGS, 2);
    launch_linux(params);
}

static void
guest_cpuid(struct guest_regs *regs)
{
    uint32_t leaf = regs->ax, a, b, c, d;
    static const union
    {
        char name[48];
        uint32_t words[12];
    } brand = {.name = "gem5 VMX guest"};

    if (leaf >= 0x80000002 && leaf <= 0x80000004) {
        const uint32_t *words = &brand.words[4 * (leaf - 0x80000002)];
        a = words[0];
        b = words[1];
        c = words[2];
        d = words[3];
    } else if (leaf >= 0x40000000 && leaf < 0x50000000) {
        a = b = c = d = 0;
        if (leaf == 0x40000000) {
            a = leaf;
            b = 0x356d6567; // "gem5"
            c = 0x00584d56; // "VMX"
        }
    } else {
        __asm__ volatile("cpuid"
                         : "=a"(a), "=b"(b), "=c"(c), "=d"(d)
                         : "a"(leaf), "c"((uint32_t)regs->cx));
        if (leaf == 1) {
            c = (c & ~(1U << 5)) | (1U << 31); // VMX hidden, hypervisor set
        }
        if (leaf == 0x80000001) {
            d &= ~(1U << 27); // RDTSCP unavailable in the guest VMX profile
        }
    }
    regs->ax = a;
    regs->bx = b;
    regs->cx = c;
    regs->dx = d;
}

static bool
guest_msr(struct guest_regs *regs, bool write)
{
    uint32_t msr = regs->cx;
    uint64_t value = (regs->dx << 32) | (uint32_t)regs->ax;
    unsigned field;
    // These MSRs have distinct host and guest values across VM exits.
    switch (msr) {
        case 0xc0000080:
            field = GUEST_EFER;
            break;
        case 0xc0000100:
            field = GUEST_FS_BASE;
            break;
        case 0xc0000101:
            field = GUEST_GS_BASE;
            break;
        case 0x174:
            field = GUEST_SYSENTER_CS;
            break;
        case 0x175:
            field = GUEST_SYSENTER_ESP;
            break;
        case 0x176:
            field = GUEST_SYSENTER_EIP;
            break;
        default:
            field = 0;
            break;
    }
    if (field) {
        if (write) {
            put(field, value);
        } else {
            value = get(field);
        }
    } else if (msr == 0x3a || (msr >= 0x480 && msr <= 0x4a0) ||
               !access_msr(msr, write, &value)) {
        put(ENTRY_ERROR_CODE, 0);
        put(ENTRY_INTR_INFO, (1U << 31) | (1U << 11) | (3U << 8) | 13);
        return false; // inject #GP at the faulting instruction
    }
    if (!write) {
        regs->ax = (uint32_t)value;
        regs->dx = value >> 32;
    }
    return true;
}

void
handle_exit(struct guest_regs *regs)
{
    uint32_t reason = get(EXIT_REASON);
    put(ENTRY_INTR_INFO, 0);
    switch (reason) {
        case EXIT_REASON_CPUID:
            guest_cpuid(regs);
            break;
        case EXIT_REASON_MSR_READ:
        case EXIT_REASON_MSR_WRITE:
            if (!guest_msr(regs, reason == EXIT_REASON_MSR_WRITE)) {
                return;
            }
            break;
        default:
            die("unexpected VM exit", reason);
    }
    put(GUEST_RIP, get(GUEST_RIP) + get(EXIT_LENGTH));
}

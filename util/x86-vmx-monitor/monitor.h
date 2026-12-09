/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */
#ifndef GEM5_X86_VMX_MONITOR_H
#define GEM5_X86_VMX_MONITOR_H

#define HOST_RSP 0x6c14
#define HOST_RIP 0x6c16

#ifndef __ASSEMBLER__
#include <stdbool.h>
#include <stdint.h>

struct boot_params;
struct descriptor_ptr
{
    uint16_t limit;
    uint64_t base;
} __attribute__((packed));

/* Order of the registers saved by the VM-exit stub. */
struct guest_regs
{
    uint64_t ax, bx, cx, dx, si, di, bp;
    uint64_t r8, r9, r10, r11, r12, r13, r14, r15;
};

/* VMCS encodings from the Intel VMX field tables. The segment selector,
 * base, limit and access-rights sequences start at ES, with stride two. */
enum vmcs_field
{
    GUEST_ES = 0x0800,
    HOST_ES = 0x0c00,
    EPT_POINTER = 0x201a,
    LINK_POINTER = 0x2800,
    GUEST_EFER = 0x2806,
    HOST_EFER = 0x2c02,
    PIN_CONTROLS = 0x4000,
    PRIMARY_CONTROLS = 0x4002,
    EXIT_CONTROLS = 0x400c,
    ENTRY_CONTROLS = 0x4012,
    ENTRY_INTR_INFO = 0x4016,
    ENTRY_ERROR_CODE = 0x4018,
    SECONDARY_CONTROLS = 0x401e,
    EXIT_REASON = 0x4402,
    EXIT_LENGTH = 0x440c,
    GUEST_ES_LIMIT = 0x4800,
    GUEST_GDTR_LIMIT = 0x4810,
    GUEST_IDTR_LIMIT = 0x4812,
    GUEST_ES_AR = 0x4814,
    GUEST_SYSENTER_CS = 0x482a,
    CR4_MASK = 0x6002,
    CR4_SHADOW = 0x6006,
    GUEST_CR0 = 0x6800,
    GUEST_CR3 = 0x6802,
    GUEST_CR4 = 0x6804,
    GUEST_ES_BASE = 0x6806,
    GUEST_FS_BASE = 0x680e,
    GUEST_GS_BASE = 0x6810,
    GUEST_GDTR_BASE = 0x6816,
    GUEST_IDTR_BASE = 0x6818,
    GUEST_RSP = 0x681c,
    GUEST_RIP = 0x681e,
    GUEST_RFLAGS = 0x6820,
    GUEST_SYSENTER_ESP = 0x6824,
    GUEST_SYSENTER_EIP = 0x6826,
    HOST_CR0 = 0x6c00,
    HOST_CR3 = 0x6c02,
    HOST_CR4 = 0x6c04,
    HOST_GDTR_BASE = 0x6c0c,
    HOST_IDTR_BASE = 0x6c0e
};

_Noreturn void die(const char *message, uint64_t value);
uint64_t prepare_ept(struct boot_params *params);
uint64_t prepare_host_cr3(void);
bool access_msr(uint32_t index, bool write, uint64_t *value);
_Noreturn void launch_linux(const struct boot_params *params);
void gp_entry(void);
void fatal_entry(void);
#endif
#endif

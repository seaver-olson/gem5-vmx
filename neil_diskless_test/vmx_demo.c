// SPDX-License-Identifier: GPL-2.0
// Copyright (c) 2026 Seaver Olson
/* VMCS setup follows tests/gem5/vmx/vmx_transition.c. The guest mapping
 * follows tests/gem5/x86_paging/vmresume.c, with a small sensor-sum workload.
 */
#include <asm/desc.h>
#include <asm/msr-index.h>
#include <asm/msr.h>
#include <asm/special_insns.h>
#include <asm/tlbflush.h>
#include <asm/vmx.h>
#include <linux/gfp.h>
#include <linux/init.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/preempt.h>

#define GUEST_CODE 0x400000UL
#define GUEST_DATA 0x401000UL
#define GUEST_PRIVATE 0x402000UL
#define TABLE_GPA 0x40000000ULL
#define CODE_GPA 0x80000000ULL
#define PRIVATE_VALUE 0xdecafbadU
#define EPT_A (1ULL << 8)
#define EPT_D (1ULL << 9)

enum
{
    VMXON_PAGE,
    VMCS_PAGE,
    GUEST_PML4,
    GUEST_PDPT,
    GUEST_PD,
    CODE_PAGE,
    DATA_PAGE,
    PRIVATE_PAGE,
    EPT_PML4,
    EPT_PDPT,
    EPT_PD_TABLES,
    EPT_PD_DATA,
    EPT_PT_TABLES,
    EPT_PT_DATA,
    NR_PAGES
};
static void *pages[NR_PAGES];
static const u32 samples[] = {3, 7, 11, 19, 23, 31, 43, 59};
extern const char neil_guest_begin[], neil_guest_report[];
extern const char neil_guest_denied[], neil_guest_end[];
extern int neil_enter(int resume);

static u64
physical(unsigned int page)
{
    return virt_to_phys(pages[page]);
}

static int
vmxon(u64 address)
{
    u8 failed;
    asm volatile("vmxon %1; setna %0"
                 : "=qm"(failed)
                 : "m"(address)
                 : "cc", "memory");
    return failed ? -EIO : 0;
}

static int
vmclear(u64 address)
{
    u8 failed;
    asm volatile("vmclear %1; setna %0"
                 : "=qm"(failed)
                 : "m"(address)
                 : "cc", "memory");
    return failed ? -EIO : 0;
}

static int
vmptrld(u64 address)
{
    u8 failed;
    asm volatile("vmptrld %1; setna %0"
                 : "=qm"(failed)
                 : "m"(address)
                 : "cc", "memory");
    return failed ? -EIO : 0;
}

static int
write_vmcs(unsigned long field, unsigned long value)
{
    u8 failed;
    asm volatile("vmwrite %2, %1; setna %0"
                 : "=qm"(failed)
                 : "r"(field), "r"(value)
                 : "cc", "memory");
    if (failed) {
        pr_err("neil_vmx: VMWRITE field=%#lx failed\n", field);
    }
    return failed ? -EIO : 0;
}

static unsigned long
read_vmcs(unsigned long field)
{
    u8 failed;
    unsigned long value;
    asm volatile("vmread %2, %1; setna %0"
                 : "=qm"(failed), "=r"(value)
                 : "r"(field)
                 : "cc", "memory");
    if (failed) {
        pr_err("neil_vmx: VMREAD field=%#lx failed\n", field);
        return ~0UL;
    }
    return value;
}

static u32
controls(u32 wanted, u32 msr)
{
    u64 caps = native_read_msr(msr);
    return (wanted | (u32)caps) & (u32)(caps >> 32);
}

static u64
descriptor(const struct desc_ptr *gdt, u16 selector)
{
    return selector & ~7U ? *(u64 *)(gdt->address + (selector & ~7U)) : 0;
}

static u32
segment_limit(u64 desc)
{
    u32 limit = (desc & 0xffffU) | ((desc >> 32) & 0xf0000U);
    return desc & (1ULL << 55) ? (limit << 12) | 0xfffU : limit;
}

#define FIELD(name, value)                                                    \
    do {                                                                      \
        if (write_vmcs(name, (unsigned long)(value)))                         \
            return -EIO;                                                      \
    } while (0)

static int
setup_vmcs(unsigned long host_cr3)
{
    struct desc_ptr gdt, idt;
    u16 selectors[8];
    u64 bases[8] = {};
    unsigned int i;
    struct ldttss_desc *tss;
    u64 efer = native_read_msr(MSR_EFER);
    u64 sys_cs = native_read_msr(MSR_IA32_SYSENTER_CS);
    u64 sys_sp = native_read_msr(MSR_IA32_SYSENTER_ESP);
    u64 sys_ip = native_read_msr(MSR_IA32_SYSENTER_EIP);
    u32 primary = controls(CPU_BASED_ACTIVATE_SECONDARY_CONTROLS, 0x48e);
    u32 secondary = controls(SECONDARY_EXEC_ENABLE_EPT, 0x48b);

    if (!(primary & CPU_BASED_ACTIVATE_SECONDARY_CONTROLS) ||
        !(secondary & SECONDARY_EXEC_ENABLE_EPT)) {
        return -EOPNOTSUPP;
    }
    native_store_gdt(&gdt);
    store_idt(&idt);
    asm volatile("mov %%es, %0" : "=rm"(selectors[0]));
    asm volatile("mov %%cs, %0" : "=rm"(selectors[1]));
    asm volatile("mov %%ss, %0" : "=rm"(selectors[2]));
    asm volatile("mov %%ds, %0" : "=rm"(selectors[3]));
    asm volatile("mov %%fs, %0" : "=rm"(selectors[4]));
    asm volatile("mov %%gs, %0" : "=rm"(selectors[5]));
    selectors[6] = 0; /* Linux has no LDT here. */
    selectors[7] =
        GDT_ENTRY_TSS * 8; /* Same TSS selector as the Linux test. */
    bases[4] = native_read_msr(MSR_FS_BASE);
    bases[5] = native_read_msr(MSR_GS_BASE);
    tss = (struct ldttss_desc *)(gdt.address + selectors[7]);
    bases[7] = tss->base0 | ((u64)tss->base1 << 16) | ((u64)tss->base2 << 24) |
               ((u64)tss->base3 << 32);

    FIELD(PIN_BASED_VM_EXEC_CONTROL, controls(0, 0x48d));
    FIELD(CPU_BASED_VM_EXEC_CONTROL, primary);
    FIELD(SECONDARY_VM_EXEC_CONTROL, secondary);
    FIELD(EPT_POINTER, physical(EPT_PML4) | 0x5e); /* WB, 4 levels, A/D on. */
    FIELD(EXCEPTION_BITMAP, ~0U);
    FIELD(PAGE_FAULT_ERROR_CODE_MASK, 0);
    FIELD(PAGE_FAULT_ERROR_CODE_MATCH, 0);
    FIELD(CR3_TARGET_COUNT, 0);
    FIELD(VM_EXIT_CONTROLS,
          controls(VM_EXIT_HOST_ADDR_SPACE_SIZE | VM_EXIT_SAVE_IA32_EFER |
                       VM_EXIT_LOAD_IA32_EFER,
                   0x48f));
    FIELD(VM_ENTRY_CONTROLS,
          controls(VM_ENTRY_IA32E_MODE | VM_ENTRY_LOAD_IA32_EFER, 0x490));
    FIELD(VM_EXIT_MSR_STORE_COUNT, 0);
    FIELD(VM_EXIT_MSR_LOAD_COUNT, 0);
    FIELD(VM_ENTRY_MSR_LOAD_COUNT, 0);
    FIELD(VM_ENTRY_INTR_INFO_FIELD, 0);
    FIELD(CR0_GUEST_HOST_MASK, 0);
    FIELD(CR4_GUEST_HOST_MASK, 0);
    FIELD(CR0_READ_SHADOW, read_cr0());
    FIELD(CR4_READ_SHADOW, __read_cr4());
    FIELD(GUEST_CR0, read_cr0());
    FIELD(GUEST_CR3, TABLE_GPA);
    FIELD(GUEST_CR4, __read_cr4());
    FIELD(GUEST_DR7, 0x400);
    FIELD(GUEST_RSP, GUEST_DATA + PAGE_SIZE - 16);
    FIELD(GUEST_RIP, GUEST_CODE);
    FIELD(GUEST_RFLAGS, X86_EFLAGS_FIXED);
    FIELD(GUEST_IA32_EFER, efer);
    FIELD(GUEST_ACTIVITY_STATE, 0);
    FIELD(GUEST_INTERRUPTIBILITY_INFO, 0);
    FIELD(VMCS_LINK_POINTER, ~0ULL);
    /* The eight segment fields have consecutive two-byte encodings. */
    for (i = 0; i < ARRAY_SIZE(selectors); ++i) {
        u64 desc = descriptor(&gdt, selectors[i]);
        u32 access = selectors[i] & ~7U ? (desc >> 40) & 0xf0ffU : 1U << 16;
        if (i == 7) {
            access |= 2; /* Loaded TR is busy, even if the GDT bit is clear. */
        }
        FIELD(GUEST_ES_SELECTOR + 2 * i, selectors[i]);
        FIELD(GUEST_ES_BASE + 2 * i, bases[i]);
        FIELD(GUEST_ES_LIMIT + 2 * i, segment_limit(desc));
        FIELD(GUEST_ES_AR_BYTES + 2 * i, access);
    }
    FIELD(GUEST_GDTR_BASE, gdt.address);
    FIELD(GUEST_GDTR_LIMIT, gdt.size);
    FIELD(GUEST_IDTR_BASE, idt.address);
    FIELD(GUEST_IDTR_LIMIT, idt.size);
    FIELD(GUEST_SYSENTER_CS, sys_cs);
    FIELD(GUEST_SYSENTER_ESP, sys_sp);
    FIELD(GUEST_SYSENTER_EIP, sys_ip);
    FIELD(HOST_CR0, read_cr0());
    FIELD(HOST_CR3, host_cr3);
    FIELD(HOST_CR4, __read_cr4());
    FIELD(HOST_IA32_EFER, efer);
    for (i = 0; i < 6; ++i) {
        FIELD(HOST_ES_SELECTOR + 2 * i, selectors[i] & ~7U);
    }
    FIELD(HOST_TR_SELECTOR, selectors[7]);
    FIELD(HOST_FS_BASE, bases[4]);
    FIELD(HOST_GS_BASE, bases[5]);
    FIELD(HOST_TR_BASE, bases[7]);
    FIELD(HOST_GDTR_BASE, gdt.address);
    FIELD(HOST_IDTR_BASE, idt.address);
    FIELD(HOST_IA32_SYSENTER_CS, sys_cs);
    FIELD(HOST_IA32_SYSENTER_ESP, sys_sp);
    FIELD(HOST_IA32_SYSENTER_EIP, sys_ip);
    /* neil_enter writes HOST_RSP/HOST_RIP on its saved host stack. */
    return 0;
}

static int
setup_pages(void)
{
    u64 *table;
    unsigned int i;

    if (neil_guest_end - neil_guest_begin > PAGE_SIZE) {
        return -E2BIG;
    }
    for (i = 0; i < NR_PAGES; ++i) {
        pages[i] = (void *)get_zeroed_page(GFP_KERNEL);
        if (!pages[i]) {
            return -ENOMEM;
        }
    }
    memcpy(pages[CODE_PAGE], neil_guest_begin,
           neil_guest_end - neil_guest_begin);
    memcpy(pages[DATA_PAGE], samples, sizeof(samples));
    *(u32 *)pages[PRIVATE_PAGE] = PRIVATE_VALUE;
    table = pages[GUEST_PML4];
    table[0] = (TABLE_GPA + PAGE_SIZE) | 3;
    table = pages[GUEST_PDPT];
    table[0] = (TABLE_GPA + 2 * PAGE_SIZE) | 3;
    table = pages[GUEST_PD];
    table[2] = CODE_GPA | 0x83; /* One guest 2-MiB mapping; EPT uses 4 KiB. */
    table = pages[EPT_PML4];
    table[0] = physical(EPT_PDPT) | 7;
    table = pages[EPT_PDPT];
    table[1] = physical(EPT_PD_TABLES) | 7;
    table[2] = physical(EPT_PD_DATA) | 7;
    table = pages[EPT_PD_TABLES];
    table[0] = physical(EPT_PT_TABLES) | 7;
    table = pages[EPT_PD_DATA];
    table[0] = physical(EPT_PT_DATA) | 7;
    table = pages[EPT_PT_TABLES];
    for (i = 0; i < 3; ++i) {
        table[i] = physical(GUEST_PML4 + i) | 0x33;
    }
    table = pages[EPT_PT_DATA];
    table[0] = physical(CODE_PAGE) | 0x35;    /* Read/execute, WB. */
    table[1] = physical(DATA_PAGE) | 0x33;    /* Read/write, WB. */
    table[2] = physical(PRIVATE_PAGE) | 0x31; /* Read only, WB. */
    return 0;
}

static int __init
neil_vmx_init(void)
{
    unsigned long irq_flags, saved_cr4, host_cr3;
    unsigned long reason, rip, qualification, gpa, gla;
    u32 *data;
    u64 *leaves;
    u64 caps;
    u8 failed;
    int ret;
    unsigned int i;

    pr_info("neil_vmx: eight sensor readings: 3 7 11 19 23 31 43 59\n");
    if (!boot_cpu_has(X86_FEATURE_VMX)) {
        return -EOPNOTSUPP;
    }
    caps = native_read_msr(0x48c);
    if ((caps & ((1ULL << 6) | (1ULL << 14) | (1ULL << 21))) !=
            ((1ULL << 6) | (1ULL << 14) | (1ULL << 21)) ||
        (native_read_msr(0x3a) & 5) != 5) {
        return -EOPNOTSUPP;
    }
    ret = setup_pages();
    if (ret) {
        goto free_pages;
    }
    *(u32 *)pages[VMXON_PAGE] = native_read_msr(0x480) & 0x7fffffff;
    *(u32 *)pages[VMCS_PAGE] = *(u32 *)pages[VMXON_PAGE];
    pr_info("neil_vmx: data GVA=%#lx -> GPA=%#llx -> HPA=%#llx\n", GUEST_DATA,
            CODE_GPA + PAGE_SIZE, physical(DATA_PAGE));
    pr_info(
        "neil_vmx: private GVA=%#lx -> GPA=%#llx -> HPA=%#llx (read only)\n",
        GUEST_PRIVATE, CODE_GPA + 2 * PAGE_SIZE, physical(PRIVATE_PAGE));

    get_cpu();
    local_irq_save(irq_flags);
    saved_cr4 = __read_cr4();
    host_cr3 = __read_cr3();
    cr4_set_bits_irqsoff(X86_CR4_VMXE);
    ret = vmxon(physical(VMXON_PAGE));
    if (ret) {
        goto restore_cpu;
    }
    pr_info("neil_vmx: VMXON\n");
    ret = vmclear(physical(VMCS_PAGE));
    if (!ret) {
        ret = vmptrld(physical(VMCS_PAGE));
    }
    if (!ret) {
        ret = setup_vmcs(host_cr3);
    }
    if (ret) {
        goto stop_vmx;
    }
    pr_info("neil_vmx: VMPTRLD, VMCS/EPT ready; VMLAUNCH\n");
    ret = neil_enter(0);
    if (ret) {
        pr_err("neil_vmx: VMLAUNCH flags=%#x, instruction error=%lu\n", ret,
               read_vmcs(VM_INSTRUCTION_ERROR));
        ret = -EIO;
        goto stop_vmx;
    }
    reason = read_vmcs(VM_EXIT_REASON);
    rip = read_vmcs(GUEST_RIP);
    data = pages[DATA_PAGE];
    if (reason != 18 || read_vmcs(VM_EXIT_INSTRUCTION_LEN) != 3 ||
        rip != GUEST_CODE + (neil_guest_report - neil_guest_begin) ||
        data[8] != 196 || data[9] != 8 || data[10] ||
        memcmp(data, samples, sizeof(samples)) || __read_cr3() != host_cr3) {
        pr_err("neil_vmx: wrong first exit: reason=%lu RIP=%#lx sum=%u "
               "count=%u\n",
               reason, rip, data[8], data[9]);
        ret = -EINVAL;
        goto stop_vmx;
    }
    pr_info("neil_vmx: VMCALL exit reason=18, processed=8, sum=196\n");
    ret = write_vmcs(GUEST_RIP, rip + 3);
    if (ret) {
        goto stop_vmx;
    }
    pr_info("neil_vmx: VMRESUME; guest will try to write the private page\n");
    ret = neil_enter(1);
    reason = read_vmcs(VM_EXIT_REASON);
    qualification = read_vmcs(EXIT_QUALIFICATION);
    gpa = read_vmcs(GUEST_PHYSICAL_ADDRESS);
    gla = read_vmcs(GUEST_LINEAR_ADDRESS);
    rip = read_vmcs(GUEST_RIP);
    pr_info("neil_vmx: exit reason=%lu qualification=%#lx GPA=%#lx GLA=%#lx "
            "RIP=%#lx\n",
            reason, qualification, gpa, gla, rip);
    leaves = pages[EPT_PT_DATA];
    if (ret || reason != 48 || qualification != 0x18a ||
        gpa != CODE_GPA + 2 * PAGE_SIZE || gla != GUEST_PRIVATE ||
        rip != GUEST_CODE + (neil_guest_denied - neil_guest_begin) ||
        data[8] != 196 || data[9] != 8 || data[10] != 1 ||
        memcmp(data, samples, sizeof(samples)) ||
        *(u32 *)pages[PRIVATE_PAGE] != PRIVATE_VALUE ||
        (leaves[1] & (EPT_A | EPT_D)) != (EPT_A | EPT_D) ||
        (leaves[2] & EPT_D) ||
        !(((u64 *)pages[GUEST_PML4])[0] & _PAGE_ACCESSED) ||
        !(((u64 *)pages[GUEST_PDPT])[0] & _PAGE_ACCESSED) ||
        (((u64 *)pages[GUEST_PD])[2] & (_PAGE_ACCESSED | _PAGE_DIRTY)) !=
            (_PAGE_ACCESSED | _PAGE_DIRTY) ||
        __read_cr3() != host_cr3) {
        ret = -EINVAL;
        goto stop_vmx;
    }
    pr_info("neil_vmx: EPT blocked the write; private value is still %#x\n",
            *(u32 *)pages[PRIVATE_PAGE]);
    ret = 0;
stop_vmx:
    asm volatile("vmxoff; setna %0" : "=qm"(failed) : : "cc", "memory");
    if (failed) {
        pr_emerg("neil_vmx: VMXOFF failed; do not continue this simulation\n");
        BUG();
    }
    pr_info("neil_vmx: VMXOFF\n");
restore_cpu:
    if (!(saved_cr4 & X86_CR4_VMXE)) {
        cr4_clear_bits_irqsoff(X86_CR4_VMXE);
    }
    invalidate_tss_limit();
    local_irq_restore(irq_flags);
    put_cpu();
free_pages:
    for (i = 0; i < NR_PAGES; ++i) {
        if (pages[i]) {
            free_page((unsigned long)pages[i]);
            pages[i] = NULL;
        }
    }
    if (ret) {
        pr_err("neil_vmx: architectural check failed (%d)\n", ret);
    } else {
        pr_info("*** VMX/EPT TEST COMPLETED SUCCESSFULLY ***\n");
    }
    return ret;
}

static void __exit
neil_vmx_exit(void)
{}

module_init(neil_vmx_init);
module_exit(neil_vmx_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Diskless sensor-sum VMX/EPT demonstration");

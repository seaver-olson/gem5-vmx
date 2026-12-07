/* SPDX-License-Identifier: GPL-2.0 */
/* Copyright (c) 2026 Seaver Olson */
.text
.global neil_enter
.type neil_enter, @function
neil_enter:
    /* As in the disk-free entry test, save the host's callee-saved GPRs.
     * VM exit restores host RSP/RIP, but does not restore these registers. */
    push %rbp
    push %rbx
    push %r12
    push %r13
    push %r14
    push %r15
    mov $0x6c14, %eax
    mov %rsp, %rdx
    vmwrite %rdx, %rax
    jna .Lfailed
    mov $0x6c16, %eax
    lea .Lexited(%rip), %rdx
    vmwrite %rdx, %rax
    jna .Lfailed
    test %edi, %edi
    jnz .Lresume
    vmlaunch
    jmp .Lfailed
.Lresume:
    vmresume
.Lfailed:
    pushfq
    pop %rax
    and $0x41, %eax
    jmp .Lreturn
.Lexited:
    xor %eax, %eax
.Lreturn:
    pop %r15
    pop %r14
    pop %r13
    pop %r12
    pop %rbx
    pop %rbp
    ret
.size neil_enter, .-neil_enter

/* Copied into one guest code page. Only relative branches and fixed guest
 * addresses occur here: no pointers back into the Linux module. */
.section .rodata
.global neil_guest_begin, neil_guest_report, neil_guest_denied, neil_guest_end
neil_guest_begin:
    mov $0x401000, %esi
    xor %eax, %eax
    xor %ecx, %ecx
.Lsum:
    add (%rsi,%rcx,4), %eax
    inc %ecx
    cmp $8, %ecx
    jne .Lsum
    mov %eax, 32(%rsi)
    mov %ecx, 36(%rsi)
neil_guest_report:
    vmcall
    /* Our monitor does not preserve caller-saved GPRs across a report. */
    mov $0x401000, %esi
    movl $1, 40(%rsi)
neil_guest_denied:
    movl $0xdeadbeef, 0x402000
    ud2
neil_guest_end:
.section .note.GNU-stack,"",@progbits

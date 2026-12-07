// Copyright (c) 2026 Seaver Olson, Loyola University Chicago
// SPDX-License-Identifier: BSD-3-Clause
#include "../../vmresume.S"
.text

// A VM exit replaces RIP/RSP; every other GPR belongs to Linux.
.global launch_linux
launch_linux:
    mov $0x6c14, %ecx
    vmwrite %rsp, %rcx
    lea .Lexit(%rip), %rax
    mov $0x6c16, %ecx
    vmwrite %rax, %rcx
    mov $0x90200, %esi  // X86FsLinux real_mode_data
    vmlaunch
.Lbad_entry:
    call bad_entry
    ud2
.Lexit:
    push %r15
    push %r14
    push %r13
    push %r12
    push %r11
    push %r10
    push %r9
    push %r8
    push %rbp
    push %rdi
    push %rsi
    push %rdx
    push %rcx
    push %rbx
    push %rax
    mov %rsp, %rdi
    call handle_exit
    pop %rax
    pop %rbx
    pop %rcx
    pop %rdx
    pop %rsi
    pop %rdi
    pop %rbp
    pop %r8
    pop %r9
    pop %r10
    pop %r11
    pop %r12
    pop %r13
    pop %r14
    pop %r15
    vmresume
    jmp .Lbad_entry

// Root-mode gem5 provides the architectural value or raises #GP on unknown
// MSRs. The common exception handler redirects back to the local label.
.global probe_msr
probe_msr:
    mov %edi, %ecx
    movq $0, fault_vector(%rip)
    lea .Ldone(%rip), %rax
    mov %rax, resume_ip(%rip)
    test %esi, %esi
    jz .Lread
    mov %edx, %eax
    shr $32, %rdx
    wrmsr
    jmp .Ldone
.Lread:
    rdmsr
    shl $32, %rdx
    or %rdx, %rax
.Ldone:
    movq $0, resume_ip(%rip)
    ret

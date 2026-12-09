// Copyright (c) 2026 Seaver Olson, Loyola University Chicago
// SPDX-License-Identifier: BSD-3-Clause
#include <gem5/asm/generic/m5ops.h>

#include "monitor.h"

.file "entry.S"
.section .text.boot,"ax"
.global _start
_start:
    cli
    lea stack_top(%rip), %rsp
    call monitor_main                 // RDI = Linux entry, RSI = boot_params
    ud2

.text
.global launch_linux
launch_linux:
    mov $HOST_RSP, %ecx
    vmwrite %rsp, %rcx
    jbe .Lbad_entry
    lea .Lexit(%rip), %rax
    mov $HOST_RIP, %ecx
    vmwrite %rax, %rcx
    jbe .Lbad_entry
    mov %rdi, %rsi                    // Linux 64-bit boot protocol
    xor %edi, %edi
    xor %ebx, %ebx
    xor %ebp, %ebp
    vmlaunch
.Lbad_entry:
    jmp entry_failure

// VM exit restores RIP/RSP. All other GPRs still belong to Linux.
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
    cld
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

// Return false if a delegated MSR access faults in root mode.
.global access_msr
access_msr:
    mov %edi, %ecx
    mov %rdx, %r8
    lea .Lgp(%rip), %rax
    mov %rax, msr_recovery(%rip)
    test %sil, %sil
    jz .Lread
    mov (%r8), %rax
    mov %rax, %rdx
    shr $32, %rdx
    wrmsr
    jmp .Lok
.Lread:
    rdmsr
    shl $32, %rdx
    or %rdx, %rax
    mov %rax, (%r8)
.Lok:
    mov $1, %eax
    jmp .Ldone
.Lgp:
    xor %eax, %eax
.Ldone:
    movq $0, msr_recovery(%rip)
    ret

.global gp_entry
gp_entry:
    push %rax
    mov msr_recovery(%rip), %rax
    test %rax, %rax
    jz fatal_entry
    mov %rax, 16(%rsp)
    pop %rax
    add $8, %rsp                      // discard #GP error code
    iretq

.global fatal_entry
fatal_entry:
    xor %edi, %edi
    mov $1, %esi
    .byte 0x0f, 0x04
    .word M5OP_FAIL
    ud2

.bss
.balign 16
    .skip 16384
stack_top:
msr_recovery:
    .quad 0
.section .note.GNU-stack,"",@progbits

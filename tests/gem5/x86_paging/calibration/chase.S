/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */
#include "gem5/asm/generic/m5ops.h"

.text
.p2align 6
.globl chase
.type chase,@function
// SysV arguments: base, initial byte offset, load count, use gem5 markers.
chase:
    mov %rdi, %r8
    mov %rsi, %r9
    xor %r10d, %r10d
    test %ecx, %ecx
    jz .Lloop
    xor %edi, %edi
    xor %esi, %esi
    .byte 0x0f, 0x04
    .word M5OP_WORK_BEGIN
    nop
    nop
.Lloop:
    mov (%r8,%r9), %r9
    rol $7, %r10
    add %r9, %r10
    dec %rdx
    jne .Lloop
    test %ecx, %ecx
    jz .Ldone
    xor %edi, %edi
    xor %esi, %esi
    .byte 0x0f, 0x04
    .word M5OP_WORK_END
    nop
    nop
.Ldone:
    mov %r10, %rax
    ret
.size chase,.-chase
.section .note.GNU-stack,"",@progbits

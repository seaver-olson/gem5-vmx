/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */
ENTRY(_start)
PHDRS { code PT_LOAD FLAGS(5); data PT_LOAD FLAGS(6); }
SECTIONS {
    /* The first page contains the Linux entry supplied by configuration.py. */
    . = 0x0fe01000;
    .text : { *(.text.boot) *(.text*) } :code
    .rodata : { *(.rodata*) } :code
    . = ALIGN(4096);
    .data : { *(.data*) } :data
    .bss : { *(.bss*) *(COMMON) } :data
    ASSERT(. <= 0x10000000, "Monitor exceeds reserved RAM")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}

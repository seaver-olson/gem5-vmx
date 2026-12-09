/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */
ENTRY(_start)
PHDRS { code PT_LOAD FLAGS(5); data PT_LOAD FLAGS(6); }
SECTIONS {
    . = 254M;
    private_start = .;
    .text : { *(.text.boot) *(.text*) } :code
    .rodata : { *(.rodata*) } :code
    . = ALIGN(4096);
    .data : { *(.data*) } :data
    .bss : { *(.bss*) *(COMMON) } :data
    private_end = 256M;
    ASSERT(. <= private_end, "Monitor exceeds its private region")
    /DISCARD/ : { *(.eh_frame*) *(.comment*) }
}

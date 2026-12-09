# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause

CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra -Werror
monitor_flags = -m64 -ffreestanding -fno-pie -fno-stack-protector \
                -mno-red-zone -mgeneral-regs-only -fno-asynchronous-unwind-tables

monitor.elf: entry.S monitor.c memory.c monitor.h monitor.ld
	$(CC) $(CPPFLAGS) $(CFLAGS) $(monitor_flags) -I../../include \
	    -nostdlib -static -no-pie -Wl,--build-id=none,-T,monitor.ld \
	    -o $@ entry.S monitor.c memory.c

.PHONY: clean
clean:
	$(RM) monitor.elf

# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause
CC ?= cc
CFLAGS = -O2 -g -Wall -Wextra -Werror -ffreestanding -fno-pie \
    -fno-stack-protector -mno-red-zone -mgeneral-regs-only
PAGING = ../..

monitor.elf: monitor.c entry.S monitor.ld $(PAGING)/vmresume.c \
    $(PAGING)/vmresume.S $(PAGING)/vmx_operands.S $(PAGING)/entry.S
	$(CC) $(CFLAGS) -nostdlib -static -no-pie -Wl,--build-id=none \
	    -Wl,-T,monitor.ld -o $@ monitor.c entry.S

.PHONY: clean
clean:
	$(RM) monitor.elf

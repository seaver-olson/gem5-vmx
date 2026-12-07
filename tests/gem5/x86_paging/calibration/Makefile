# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause

CC ?= cc
CFLAGS ?= -O2 -g
CPPFLAGS += -I../../../../include

page-chase: chase.c chase.S ../../../../include/gem5/asm/generic/m5ops.h
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=gnu11 -Wall -Wextra -Werror \
	    -march=x86-64 -fno-pie -static -no-pie $(LDFLAGS) \
	    -o $@ chase.c chase.S

.PHONY: clean
clean:
	$(RM) page-chase

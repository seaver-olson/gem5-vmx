CC ?= gcc
CFLAGS = -O2 -g -ffreestanding -fno-pie -fno-stack-protector -mno-red-zone -mgeneral-regs-only -Wall -Wextra -Werror

.PHONY: all
all: translation_study.elf vmx_operands.elf vmresume.elf ept_entry.elf vmx_transition.elf vmx_nmi.elf \
    vmx_address.elf vmx_migrate.elf vmx_msrs.elf \
    paging.elf paging_1g.elf legacy.elf pae.elf gdb.elf se-context-1 se-context-2

se-context-%: se_context.S
	$(CC) -nostdlib -static -no-pie -DIDENTITY=$* -o $@ $<

paging.elf: entry.S paging.c link.ld
	$(CC) $(CFLAGS) -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ entry.S paging.c

paging_1g.elf: entry.S paging.c link.ld
	$(CC) $(CFLAGS) -DTEST_PDPE1GB -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ entry.S paging.c

legacy.elf: legacy.S link.ld
	$(CC) $(CFLAGS) -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ legacy.S

pae.elf: pae.S link.ld
	$(CC) $(CFLAGS) -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ pae.S

gdb.elf: gdb.S link.ld
	$(CC) $(CFLAGS) -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ gdb.S

host_faults: host_faults.c
	$(CC) -O2 -Wall -Wextra -Werror -o $@ $<

.PHONY: clean
clean:
	$(RM) translation_study.elf vmx_operands.elf vmresume.elf ept_entry.elf vmx_transition.elf vmx_nmi.elf \
	    vmx_address.elf vmx_migrate.elf vmx_msrs.elf \
	    paging.elf paging_1g.elf legacy.elf pae.elf gdb.elf host_faults \
	    se-context-1 se-context-2

vmx_operands.elf: vmx_operands.S vmx_operands.c entry.S link.ld
	$(CC) $(CFLAGS) -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ vmx_operands.S vmx_operands.c

vmresume.elf: vmresume.S vmresume.c vmx_operands.S entry.S link.ld
	$(CC) $(CFLAGS) -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ vmresume.S vmresume.c

ept_entry.elf: vmresume.S vmresume.c vmx_operands.S entry.S link.ld
	$(CC) $(CFLAGS) -DEPT_ENTRY_TEST -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ vmresume.S vmresume.c

translation_study.elf: translation_study.S translation_study.c vmresume.S vmresume.c vmx_operands.S entry.S link.ld
	$(CC) $(CFLAGS) -nostdlib -static -no-pie -Wl,-T,link.ld -o $@ translation_study.S translation_study.c

vmx_transition.elf: vmresume.S vmresume.c vmx_operands.S entry.S link.ld
	$(CC) $(CFLAGS) -DVMX_TRANSITION_TEST -nostdlib -static -no-pie \
	    -Wl,-T,link.ld -o $@ vmresume.S vmresume.c

vmx_nmi.elf: vmresume.S vmresume.c vmx_operands.S entry.S link.ld
	$(CC) $(CFLAGS) -DVMX_NMI_TEST -nostdlib -static -no-pie \
	    -Wl,-T,link.ld -o $@ vmresume.S vmresume.c

vmx_address.elf: vmresume.S vmresume.c vmx_operands.S entry.S link.ld
	$(CC) $(CFLAGS) -DVMX_ADDRESS_TEST -nostdlib -static -no-pie \
	    -Wl,-T,link.ld -o $@ vmresume.S vmresume.c

vmx_migrate.elf: vmresume.S vmresume.c vmx_operands.S entry.S link.ld
	$(CC) $(CFLAGS) -DVMX_MIGRATE_TEST -nostdlib -static -no-pie \
	    -Wl,-T,link.ld -o $@ vmresume.S vmresume.c

vmx_msrs.elf: vmresume.S vmresume.c vmx_operands.S entry.S link.ld
	$(CC) $(CFLAGS) -DVMX_MSR_TEST -nostdlib -static -no-pie \
	    -Wl,-T,link.ld -o $@ vmresume.S vmresume.c

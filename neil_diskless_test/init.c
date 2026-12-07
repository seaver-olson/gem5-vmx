// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 Seaver Olson
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#include <gem5/m5ops.h>

int
main(void)
{
    /* Use Linux's synchronous console log so m5_exit cannot cut off a
     * pending userspace serial write. These are still real guest messages. */
    int console = open("/dev/kmsg", O_WRONLY);
    if (console < 0) {
        m5_fail(0, 1);
        return 1;
    }
    for (int fd = 0; fd < 3; ++fd) {
        dup2(console, fd);
    }
    if (console > 2) {
        close(console);
    }
    setvbuf(stdout, NULL, _IONBF, 0);
    puts("\nLinux /init: loading the VMX/EPT sensor-sum demo.");

    int fd = open("/neil_vmx.ko", O_RDONLY);
    struct stat info;
    if (fd < 0 || fstat(fd, &info) || info.st_size <= 0) {
        perror("open module");
        m5_fail(0, 2);
        return 1;
    }
    void *module = malloc(info.st_size);
    if (!module) {
        perror("allocate module");
        m5_fail(0, 3);
        return 1;
    }
    size_t offset = 0;
    while (offset < (size_t)info.st_size) {
        ssize_t size =
            read(fd, (char *)module + offset, info.st_size - offset);
        if (size <= 0) {
            perror("read module");
            m5_fail(0, 4);
            return 1;
        }
        offset += size;
    }
    close(fd);
    if (syscall(SYS_init_module, module, info.st_size, "") != 0) {
        perror("init_module");
        m5_fail(0, 5);
        return 1;
    }
    free(module);
    puts("Linux /init: module returned successfully; stopping gem5.");
    m5_exit(0);
    return 0;
}

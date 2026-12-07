/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/wait.h>
#include <unistd.h>

#include <gem5/m5ops.h>

static int
gate(const char *marker)
{
    char line[32];
    puts(marker);
    return fgets(line, sizeof(line), stdin) ? 0 : -1;
}

static int
run_cases(char **args, int index)
{
    /* A comma list in a value expands into separate Linux processes.
     * Each child's warmup and ROI are independent. */
    for (int i = index; args[i]; i += 2) {
        char *value = args[i + 1];
        if (!strchr(value, ',')) {
            continue;
        }
        char *copy = strdup(value);
        if (!copy) {
            return 1;
        }
        char *rest = copy;
        int code = 0;
        while ((args[i + 1] = strsep(&rest, ",")) != NULL) {
            code = run_cases(args, i + 2);
            if (code) {
                break;
            }
        }
        args[i + 1] = value;
        free(copy);
        return code;
    }
    pid_t child = fork();
    if (child == 0) {
        execv(args[0], args);
        perror("exec /page-chase");
        _exit(127);
    }
    int status;
    if (child < 0 || waitpid(child, &status, 0) != child) {
        return 1;
    }
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}

static int
open_serial(void)
{
    int tty = open("/dev/ttyS0", O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (tty < 0 || fcntl(tty, F_SETFL, 0) < 0) {
        return -1;
    }
    for (int fd = 0; fd < 3; ++fd) {
        if (dup2(tty, fd) < 0) {
            return -1;
        }
    }
    if (tty > 2) {
        close(tty);
    }
    return 0;
}

static int
run(int *simulated)
{
    char cmdline[4096];
    char *args[96] = {"/page-chase"};
    size_t argc = 1;
    int serial_gate = 0;
    if (mount("proc", "/proc", "proc", 0, NULL) ||
        mount("sysfs", "/sys", "sysfs", 0, NULL)) {
        return 1;
    }
    FILE *cmd = fopen("/proc/cmdline", "r");
    if (!cmd || !fgets(cmdline, sizeof(cmdline), cmd)) {
        return 1;
    }
    fclose(cmd);
    for (char *word = strtok(cmdline, " \n"); word;
         word = strtok(NULL, " \n")) {
        if (strncmp(word, "calibration.", 12)) {
            continue;
        }
        char *key = word + 12;
        char *value = strchr(key, '=');
        if (!value || argc + 2 >= sizeof(args) / sizeof(*args)) {
            return 1;
        }
        *value++ = '\0';
        if (!strcmp(key, "gate")) {
            if (strcmp(value, "serial")) {
                return 1;
            }
            serial_gate = 1;
            continue;
        }
        if (!strcmp(key, "mode")) {
            *simulated = !strcmp(value, "gem5");
        }
        char *option;
        if (asprintf(&option, "--%s", key) < 0) {
            return 1;
        }
        args[argc++] = option;
        args[argc++] = value;
    }
    if (serial_gate && (open_serial() || gate("CALIBRATION_READY"))) {
        return 1;
    }
    /* gem5's serial console can leave asynchronous UART output pending at
     * shutdown. Export the guest's completed output after all ROI markers. */
    int result = -1;
    if (*simulated) {
        result = open("/run.log", O_RDWR | O_CREAT | O_TRUNC, 0600);
        if (result < 0 || dup2(result, 1) < 0 || dup2(result, 2) < 0) {
            return 1;
        }
    }
    int code = run_cases(args, 1);
    printf("CALIBRATION_STATUS=%d\n", code);
    if (*simulated) {
        char block[4096];
        ssize_t len;
        size_t offset = 0;
        if (lseek(result, 0, SEEK_SET) < 0) {
            return 1;
        }
        while ((len = read(result, block, sizeof(block))) > 0) {
            if (m5_write_file(block, len, offset, "guest.log") !=
                (size_t)len) {
                return 1;
            }
            offset += len;
        }
        close(result);
        if (len < 0) {
            return 1;
        }
    }
    if (serial_gate && gate("CALIBRATION_DONE")) {
        return 1;
    }
    return code;
}

int
main(void)
{
    int simulated = 0;
    setvbuf(stdout, NULL, _IONBF, 0);
    int code = run(&simulated);
    if (simulated) {
        if (code) {
            m5_fail(0, code);
        } else {
            m5_exit(0);
        }
    }
    reboot(RB_POWER_OFF);
    for (;;) {
        pause();
    }
}

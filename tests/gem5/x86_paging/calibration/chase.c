/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <err.h>
#include <errno.h>
#include <getopt.h>
#include <inttypes.h>
#include <limits.h>
#include <linux/magic.h>
#include <linux/perf_event.h>
#include <sched.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <unistd.h>

enum
{
    Page = 4096,
    Line = 64,
    MaxPages = 4096,
    MaxEvents = 16
};
extern uint64_t chase(void *, uint64_t, uint64_t, int);

static uint64_t
number(const char *str, int base, uint64_t limit)
{
    char *end;
    errno = 0;
    unsigned long long value = strtoull(str, &end, base);
    if (!*str || *end || *str == '-' || isspace((unsigned char)*str) ||
        errno || value > limit) {
        errx(2, "invalid number '%s'", str);
    }
    return value;
}

static size_t
offset(unsigned node, bool spread)
{
    if (spread) {
        return node * Page + (node % (Page / Line)) * Line;
    }
    return node * Line;
}

/* The seed and the logical node order are independent of virtual placement. */
static uint64_t
permutation(unsigned *order, unsigned pages, uint32_t seed)
{
    for (unsigned i = 0; i < pages; i++) {
        order[i] = i;
    }
    for (unsigned i = pages - 1; i > 0; i--) {
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        unsigned j = seed % (i + 1);
        unsigned swap = order[i];
        order[i] = order[j];
        order[j] = swap;
    }
    uint64_t hash = UINT64_C(14695981039346656037);
    for (unsigned i = 0; i < pages; i++) {
        hash = (hash ^ order[i]) * UINT64_C(1099511628211);
    }
    return hash;
}

static void
disable_hugepages(void *mem, size_t size)
{
    if (madvise(mem, size, MADV_NOHUGEPAGE) == 0) {
        return;
    }
    if (errno != EINVAL) {
        err(1, "MADV_NOHUGEPAGE");
    }
    /* Minimal guest kernels may be built without CONFIG_TRANSPARENT_HUGEPAGE.
     */
    struct statfs fs;
    if (statfs("/sys", &fs) || fs.f_type != SYSFS_MAGIC ||
        access("/sys/kernel/mm/transparent_hugepage", F_OK) == 0 ||
        errno != ENOENT) {
        errx(1, "cannot establish that transparent huge pages are disabled");
    }
}

static void
verify_pages(void *mem, size_t size)
{
    /* A successful NOHUGEPAGE advice (or a kernel without THP) prevents
     * later promotion of this anonymous mapping. Inspect its actual VMA. */
    FILE *f = fopen("/proc/self/smaps", "r");
    if (!f) {
        err(1, "open /proc/self/smaps");
    }
    bool found = false;
    unsigned long kernel_kib = 0, mmu_kib = 0, huge_kib = 0;
    char line[512];
    while (fgets(line, sizeof(line), f)) {
        uintptr_t lo, hi;
        if (sscanf(line, "%" SCNxPTR "-%" SCNxPTR, &lo, &hi) == 2) {
            if (found) {
                break;
            }
            found = lo <= (uintptr_t)mem && hi >= (uintptr_t)mem + size;
        } else if (found) {
            if (sscanf(line, "KernelPageSize: %lu kB", &kernel_kib) == 1) {
                continue;
            }
            if (sscanf(line, "MMUPageSize: %lu kB", &mmu_kib) == 1) {
                continue;
            }
            sscanf(line, "AnonHugePages: %lu kB", &huge_kib);
        }
    }
    fclose(f);
    if (!found || kernel_kib != 4 || mmu_kib != 4 || huge_kib) {
        errx(1, "unverified mapping: kernel=%lu KiB MMU=%lu KiB huge=%lu KiB",
             kernel_kib, mmu_kib, huge_kib);
    }
}

struct event
{
    const char *name;
    uint32_t type;
    uint64_t config;
    int fd;
    uint64_t value;
};

typedef struct event Event;
typedef struct perf_event_attr PerfEventAttr;

static void
add_event(struct event *events, int *count, char *arg)
{
    char *eq = strchr(arg, '=');
    if (!eq || eq == arg || *count == MaxEvents) {
        errx(2, "expected --event name=hex (at most %d events)", MaxEvents);
    }
    *eq = '\0';
    for (char *p = arg; *p; p++) {
        if (!isalnum((unsigned char)*p) && *p != '_' && *p != '.') {
            errx(2, "invalid counter name '%s'", arg);
        }
    }
    for (int i = 0; i < *count; ++i) {
        if (!strcmp(events[i].name, arg)) {
            errx(2, "duplicate counter '%s'", arg);
        }
    }
    events[(*count)++] =
        (struct event){.name = arg,
                       .type = PERF_TYPE_RAW,
                       .config = number(eq + 1, 16, UINT64_MAX)};
}

static void
open_group(struct event *events, int count)
{
    int leader = -1;
    for (int i = 0; i < count; i++) {
        PerfEventAttr attr = {
            .size = sizeof(attr),
            .type = events[i].type,
            .config = events[i].config,
            .disabled = i == 0,
            .pinned = i == 0,
            .exclude_kernel = 1,
            .read_format = PERF_FORMAT_TOTAL_TIME_ENABLED |
                           PERF_FORMAT_TOTAL_TIME_RUNNING,
        };
        events[i].fd = syscall(SYS_perf_event_open, &attr, 0, -1, leader,
                               PERF_FLAG_FD_CLOEXEC);
        if (events[i].fd < 0) {
            err(1, "perf_event_open(%s)", events[i].name);
        }
        if (i == 0) {
            leader = events[i].fd;
        }
    }
}

static void
read_group(struct event *events, int count)
{
    for (int i = 0; i < count; ++i) {
        uint64_t reading[3];
        ssize_t result = read(events[i].fd, reading, sizeof(reading));
        if (result < 0) {
            err(1, "read counter %s", events[i].name);
        }
        if (result != sizeof(reading) || !reading[1] ||
            reading[1] != reading[2]) {
            errx(1, "counter %s did not run for the full measured interval",
                 events[i].name);
        }
        events[i].value = reading[0];
        close(events[i].fd);
    }
    if (!events[0].value || !events[1].value) {
        errx(1, "hardware returned zero cycles or instructions");
    }
}

static void
usage(FILE *file)
{
    fprintf(file, "usage: page-chase --pages N --layout page|compact "
                  "--seed N --loads N --mode check|perf|gem5 [--cpu N] "
                  "[--event name=HEX ...]\n");
}

int
main(int argc, char **argv)
{
    unsigned pages = 32;
    uint32_t seed = 1;
    uint64_t loads = 65536;
    const char *layout = "page";
    const char *mode = "check";
    int cpu = -1;
    Event events[MaxEvents] = {
        {.name = "cycles",
         .type = PERF_TYPE_HARDWARE,
         .config = PERF_COUNT_HW_CPU_CYCLES},
        {.name = "instructions",
         .type = PERF_TYPE_HARDWARE,
         .config = PERF_COUNT_HW_INSTRUCTIONS},
    };
    int count = 2;
    static const struct option options[] = {
        {"pages", required_argument, NULL, 'p'},
        {"layout", required_argument, NULL, 'l'},
        {"seed", required_argument, NULL, 's'},
        {"loads", required_argument, NULL, 'n'},
        {"mode", required_argument, NULL, 'm'},
        {"cpu", required_argument, NULL, 'c'},
        {"event", required_argument, NULL, 'e'},
        {"help", no_argument, NULL, 'h'},
        {0},
    };
    int option;
    while ((option = getopt_long(argc, argv, "", options, NULL)) != -1) {
        switch (option) {
            case 'p':
                pages = number(optarg, 10, MaxPages);
                break;
            case 's':
                seed = number(optarg, 10, UINT32_MAX);
                break;
            case 'n':
                loads = number(optarg, 10, UINT64_MAX);
                break;
            case 'c':
                cpu = number(optarg, 10, CPU_SETSIZE - 1);
                break;
            case 'm':
                mode = optarg;
                break;
            case 'l':
                layout = optarg;
                break;
            case 'e':
                add_event(events, &count, optarg);
                break;
            case 'h':
                usage(stdout);
                return 0;
            default:
                usage(stderr);
                return 2;
        }
    }
    bool perf = !strcmp(mode, "perf"), gem5 = !strcmp(mode, "gem5");
    bool spread = !strcmp(layout, "page");
    if (optind != argc || !pages || !loads || !seed ||
        (!perf && !gem5 && strcmp(mode, "check")) ||
        (!spread && strcmp(layout, "compact")) || (!perf && count != 2)) {
        usage(stderr);
        return 2;
    }

    cpu_set_t affinity;
    if (cpu >= 0) {
        CPU_ZERO(&affinity);
        CPU_SET(cpu, &affinity);
        if (sched_setaffinity(0, sizeof(affinity), &affinity)) {
            err(1, "pin to CPU %d", cpu);
        }
    }
    if (sched_getaffinity(0, sizeof(affinity), &affinity)) {
        err(1, "read CPU affinity");
    }
    if ((perf || gem5) && CPU_COUNT(&affinity) != 1) {
        errx(1, "measurement requires a single CPU in the affinity mask");
    }
    if (sysconf(_SC_PAGESIZE) != Page) {
        errx(1, "requires 4 KiB Linux base pages");
    }
    const size_t size = (size_t)pages * (spread ? Page : Line);
    uint8_t *mem = mmap(NULL, size, PROT_READ | PROT_WRITE,
                        MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (mem == MAP_FAILED) {
        err(1, "map cycle");
    }
    disable_hugepages(mem, size);
    unsigned *order = calloc(pages, sizeof(*order));
    if (!order) {
        err(1, "allocate permutation");
    }
    uint64_t fingerprint = permutation(order, pages, seed);
    for (unsigned i = 0; i < pages; ++i) {
        size_t dest = offset(order[i], spread);
        *(uint64_t *)(mem + dest) = offset(order[(i + 1) % pages], spread);
    }
    verify_pages(mem, size);
    uint64_t expected = 0;
    for (uint64_t i = 0; i < loads; ++i) {
        uint64_t next = offset(order[(i % pages + 1) % pages], spread);
        expected = ((expected << 7) | (expected >> 57)) + next;
    }
    size_t start = offset(order[0], spread);
    free(order);

    if (perf) {
        open_group(events, count);
    }
    struct rusage before, after;
    chase(mem, start, (uint64_t)pages * 4, 0);
    if (getrusage(RUSAGE_THREAD, &before)) {
        err(1, "getrusage");
    }
    if (perf &&
        ioctl(events[0].fd, PERF_EVENT_IOC_ENABLE, PERF_IOC_FLAG_GROUP)) {
        err(1, "enable counter group");
    }
    uint64_t value = chase(mem, start, loads, gem5);
    if (perf &&
        ioctl(events[0].fd, PERF_EVENT_IOC_DISABLE, PERF_IOC_FLAG_GROUP)) {
        err(1, "disable counter group");
    }
    if (getrusage(RUSAGE_THREAD, &after)) {
        err(1, "getrusage");
    }
    if ((perf || gem5) && (after.ru_minflt != before.ru_minflt ||
                           after.ru_majflt != before.ru_majflt)) {
        errx(1, "page fault during measured interval");
    }
    if (perf) {
        read_group(events, count);
    }
    if (value != expected) {
        errx(1, "checksum %#" PRIx64 ", expected %#" PRIx64, value, expected);
    }
    /* Bypass the vDSO LSL/RDTSCP fast path in the simulated CPU. */
    unsigned actual_cpu;
    if (syscall(SYS_getcpu, &actual_cpu, NULL, NULL)) {
        err(1, "getcpu");
    }
    if (!CPU_ISSET(actual_cpu, &affinity) ||
        (cpu >= 0 && actual_cpu != (unsigned)cpu)) {
        errx(1, "unexpected CPU %u", actual_cpu);
    }
    printf("{\"mode\":\"%s\",\"pages\":%u,\"layout\":\"%s\",\"seed\":%u,"
           "\"loads\":%" PRIu64 ",\"page_size\":%u,\"cpu\":%u,"
           "\"fingerprint\":\"0x%016" PRIx64 "\","
           "\"checksum\":\"0x%016" PRIx64 "\",\"counters\":{",
           mode, pages, layout, seed, loads, Page, actual_cpu, fingerprint,
           value);
    if (perf) {
        for (int i = 0; i < count; i++) {
            printf("%s\"%s\":%" PRIu64, i ? "," : "", events[i].name,
                   events[i].value);
        }
    }
    puts("}}");
    munmap(mem, size);
    return 0;
}

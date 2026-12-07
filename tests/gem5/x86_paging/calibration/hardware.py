# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause

"""Run paired x86 Linux and one-vCPU KVM translation workloads."""

import argparse
import ctypes
import hashlib
import json
import os
import platform
import re
import selectors
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Intel perfmon mapfile.csv selects SKL/events/skylake_core.json for these
# family 6 models. Limit the group to three programmable events, alongside
# the two architectural fixed counters, to accommodate the NMI watchdog.
SKL_MODELS = {0x4E, 0x5E, 0x8E, 0x9E, 0xA5, 0xA6}
SKL_EVENTS = ["walks_4k=0208", "stlb_hits=2008", "l1d_misses=08d1"]
TRAIN = (16, 32, 64, 128, 256, 512, 1024, 2048, 4096)
HOLDOUT = (96, 768, 3072)
SYS_CPU = Path("/sys/devices/system/cpu")


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def cpulist(value):
    cpus = set()
    for part in value.split(","):
        lo, _, hi = part.partition("-")
        cpus.update(range(int(lo), int(hi or lo) + 1))
    return cpus


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def host_info(cpu):
    entries = [
        dict(
            tuple(field.strip() for field in line.split(":", 1))
            for line in section.splitlines()
            if ":" in line
        )
        for section in Path("/proc/cpuinfo").read_text().split("\n\n")
    ]
    info = next(
        entry for entry in entries if entry.get("processor") == str(cpu)
    )
    siblings = cpulist(
        read(SYS_CPU / f"cpu{cpu}/topology/thread_siblings_list")
    )
    pmus = sorted(
        p.name for p in Path("/sys/bus/event_source/devices").iterdir()
    )
    parameters = {
        key: read(f"/sys/module/kvm_intel/parameters/{key}")
        for key in ("ept", "vpid", "enable_apicv")
    }
    return {
        "cpu": cpu,
        "siblings": sorted(siblings - {cpu}),
        "model_name": info.get("model name"),
        "vendor": info["vendor_id"],
        "family": int(info["cpu family"]),
        "model": int(info["model"]),
        "stepping": info["stepping"],
        "microcode": info.get("microcode"),
        "hypervisor": "hypervisor" in info["flags"].split()
        or "microsoft" in platform.release().lower(),
        "pmus": pmus,
        "kernel": platform.release(),
        "kvm_intel": parameters,
        "governor": read(SYS_CPU / f"cpu{cpu}/cpufreq/scaling_governor"),
        "smt": read(SYS_CPU / "smt/control"),
        "isolated": read(SYS_CPU / "isolated"),
        "turbo_disabled": read(SYS_CPU / "intel_pstate/no_turbo"),
        "perf_event_paranoid": read("/proc/sys/kernel/perf_event_paranoid"),
    }


def activity(host):
    # /proc/stat counts jiffies. Zero change cannot exclude sub-jiffy work.
    sibling_busy = {}
    for line in Path("/proc/stat").read_text().splitlines():
        words = line.split()
        for sibling in host["siblings"]:
            if words[0] == f"cpu{sibling}":
                user, nice, system, _, _, irq, softirq, steal = map(
                    int, words[1:9]
                )
                sibling_busy[str(sibling)] = sum(
                    (user, nice, system, irq, softirq, steal)
                )
    khz = read(SYS_CPU / f"cpu{host['cpu']}/cpufreq/scaling_cur_freq")
    return {"sibling_busy_jiffies": sibling_busy, "freq_khz": khz}


class Qmp:
    def __init__(self, sock):
        self.file = sock.makefile("rwb", buffering=0)
        if "QMP" not in self.receive():
            raise RuntimeError("Missing QMP greeting")
        self.call("qmp_capabilities")

    def receive(self):
        line = self.file.readline()
        if not line:
            raise RuntimeError("QMP disconnected")
        return json.loads(line)

    def call(self, cmd, **args):
        request = json.dumps({"execute": cmd, "arguments": args}) + "\n"
        self.file.write(request.encode())
        while True:
            reply = self.receive()
            if "error" in reply:
                raise RuntimeError(f"QMP {cmd}: {reply['error']}")
            if "return" in reply:
                return reply["return"]

    def stats(self, target, names):
        providers = [{"provider": "kvm", "names": names}]
        result = self.call("query-stats", target=target, providers=providers)
        if len(result) != 1 or result[0]["provider"] != "kvm":
            raise RuntimeError(f"Expected one KVM {target} statistics source")
        values = {s["name"]: s["value"] for s in result[0]["stats"]}
        if set(values) != set(names):
            raise RuntimeError(
                f"Missing KVM statistics: {set(names) - values.keys()}"
            )
        return values

    def snapshot(self):
        return {
            **self.stats("vm", ["pages_4k", "pages_2m", "pages_1g"]),
            **self.stats("vcpu", ["exits"]),
        }


def qemu_child(housekeeping):
    os.sched_setaffinity(0, housekeeping)
    # PR_SET_THP_DISABLE persists across exec. QEMU uses private anonymous
    # RAM (-m), never hugetlbfs or an explicit large-page memory backend.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(41, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "PR_SET_THP_DISABLE")


def guest_trial(args, host, command, output):
    args_map = zip(command[::2], command[1::2])
    append = [
        "console=ttyS0",
        "rdinit=/init",
        "quiet",
        "calibration.gate=serial",
    ]
    append += [f"calibration.{k[2:]}={v}" for k, v in args_map]
    with tempfile.TemporaryDirectory(prefix="tlb-qmp-") as temp:
        path = Path(temp) / "qmp.sock"
        cmd = [
            args.qemu,
            "-accel",
            "kvm",
            "-cpu",
            "host",
            "-smp",
            "1",
            "-m",
            "256M",
            "-nodefaults",
            "-display",
            "none",
            "-monitor",
            "none",
            "-no-reboot",
            "-serial",
            "stdio",
            "-S",
            "-qmp",
            f"unix:{path},server=on,wait=off",
            "-kernel",
            str(args.image / "bzImage"),
            "-append",
            " ".join(append),
        ]
        with output.open("xb") as log, socket.socket(socket.AF_UNIX) as sock:
            process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                preexec_fn=lambda: qemu_child(args.housekeeping),
            )
            qmp = None
            try:
                deadline = time.monotonic() + args.timeout
                while not path.exists():
                    if (
                        process.poll() is not None
                        or time.monotonic() >= deadline
                    ):
                        raise RuntimeError(
                            f"QEMU startup failed, see {output}"
                        )
                    time.sleep(0.02)
                sock.settimeout(10)
                sock.connect(str(path))
                qmp = Qmp(sock)
                if not qmp.call("query-kvm")["enabled"]:
                    raise RuntimeError("QEMU did not enable KVM")
                (vcpu,) = qmp.call("query-cpus-fast")
                os.sched_setaffinity(vcpu["thread-id"], {args.cpu})
                if os.sched_getaffinity(vcpu["thread-id"]) != {args.cpu}:
                    raise RuntimeError("vCPU affinity did not take effect")
                status = Path(f"/proc/{process.pid}/status").read_text()
                if not re.search(r"^THP_enabled:\s+0$", status, re.M):
                    raise RuntimeError(
                        "QEMU THP-disable policy could not be verified"
                    )
                qmp.call("cont")
                before = after = result = status_code = None
                buffer = b""
                with selectors.DefaultSelector() as poll:
                    poll.register(process.stdout, selectors.EVENT_READ)
                    while after is None:
                        wait = deadline - time.monotonic()
                        if wait <= 0 or not poll.select(wait):
                            raise TimeoutError(f"Guest timeout, see {output}")
                        chunk = os.read(process.stdout.fileno(), 65536)
                        if not chunk:
                            raise RuntimeError(
                                f"Guest stopped early, see {output}"
                            )
                        log.write(chunk)
                        buffer += chunk
                        while b"\n" in buffer:
                            line, buffer = buffer.split(b"\n", 1)
                            line = line.strip()
                            if line == b"CALIBRATION_READY":
                                if before is not None:
                                    raise RuntimeError(
                                        "Repeated guest start gate"
                                    )
                                before = qmp.snapshot()
                                activity_before = activity(host)
                                process.stdin.write(b"\n")
                                process.stdin.flush()
                            elif line.startswith(b"{"):
                                result = json.loads(line)
                            elif line.startswith(b"CALIBRATION_STATUS="):
                                status_code = int(line.split(b"=")[1])
                            elif line == b"CALIBRATION_DONE":
                                if before is None:
                                    raise RuntimeError(
                                        "Guest missed the start gate"
                                    )
                                activity_after = activity(host)
                                after = qmp.snapshot()
                                process.stdin.write(b"\n")
                                process.stdin.flush()
                if status_code != 0 or result is None:
                    raise RuntimeError(f"Guest benchmark failed, see {output}")
                return result, {
                    "activity_before": activity_before,
                    "activity_after": activity_after,
                    "kvm_before_task": before,
                    "kvm_after_task": after,
                    "task_vm_exits": after["exits"] - before["exits"],
                    "all_leaves_4k": all(
                        s["pages_4k"] > 0
                        and s["pages_2m"] == s["pages_1g"] == 0
                        for s in (before, after)
                    ),
                    "vcpu_host_cpu": args.cpu,
                    "qemu_ram_thp_disabled": True,
                }
            finally:
                if qmp:
                    qmp.file.close()
                process.kill()
                process.communicate()


def benchmark_args(pages, layout, seed, loads, mode, cpu, events):
    opts = [
        "--pages",
        str(pages),
        "--layout",
        layout,
        "--seed",
        str(seed),
        "--loads",
        str(loads),
        "--mode",
        mode,
        "--cpu",
        str(cpu),
    ]
    for raw in events:
        opts.extend(["--event", raw])
    return opts


def trial(args, host, arm, pages, layout, seed, loads, events, dirname):
    native = arm == "hardware-native"
    opts = benchmark_args(
        pages,
        layout,
        seed,
        loads,
        "check" if args.smoke else "perf",
        args.cpu if native else 0,
        events,
    )
    log = dirname / (arm + ".log")
    if native:
        begin = activity(host)
        proc = subprocess.run(
            [args.image / "page-chase", *opts],
            timeout=args.timeout,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        end = activity(host)
        log.write_text(proc.stdout)
        if proc.returncode:
            raise RuntimeError(f"Native benchmark failed, see {log}")
        row = json.loads(proc.stdout.strip())
        details = {"activity_before": begin, "activity_after": end}
    else:
        row, details = guest_trial(args, host, opts, log)
    expected = dict(
        pages=pages,
        layout=layout,
        seed=seed,
        loads=loads,
        cpu=args.cpu if native else 0,
        mode="check" if args.smoke else "perf",
        page_size=4096,
    )
    if any(row.get(key) != val for key, val in expected.items()):
        raise RuntimeError(f"Workload metadata mismatch in {log}")
    if not args.smoke:
        required = {"cycles", "instructions"} | {
            event.split("=")[0] for event in events
        }
        counters = row["counters"]
        if set(counters) != required or any(
            type(value) is not int or value < 0 for value in counters.values()
        ):
            raise RuntimeError(f"Incomplete or invalid PMU group in {log}")
        if not counters["cycles"] or not counters["instructions"]:
            raise RuntimeError(f"Missing architectural counters in {log}")
    return dict(row, arm=arm, **details)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--image", type=Path, help="Directory with image manifest"
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    parser.add_argument(
        "--probe", action="store_true", help="Print host capabilities"
    )
    parser.add_argument(
        "--smoke", action="store_true", help="Functional check without PMU"
    )
    parser.add_argument("--repetitions", type=int, default=20)
    parser.add_argument(
        "--pages", type=int, nargs="+", default=sorted(TRAIN + HOLDOUT)
    )
    parser.add_argument("--loads", type=int, default=65536)
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    if args.cpu not in os.sched_getaffinity(0):
        parser.error("selected CPU is outside this process's affinity")
    host = host_info(args.cpu)
    if args.probe:
        print(json.dumps(host, indent=2))
        return
    if (
        args.repetitions < 1
        or args.timeout < 1
        or args.loads < max(args.pages)
    ):
        parser.error(
            "require positive repetitions, timeout, and at least one lap"
        )
    if not args.image or not args.out:
        parser.error("--image and --out are required")
    if len(set(args.pages)) != len(args.pages):
        parser.error("Each page count must be specified only once")
    if any(n not in TRAIN + HOLDOUT for n in args.pages):
        parser.error("invalid study page count")
    if host["kvm_intel"]["ept"] not in ("Y", "1"):
        parser.error("KVM Intel EPT must be enabled")
    if not args.smoke and host["hypervisor"]:
        parser.error(
            "calibration requires bare-metal Linux; use --smoke for functional checks"
        )
    if not args.smoke and not (
        host["vendor"] == "GenuineIntel"
        and host["family"] == 6
        and host["model"] in SKL_MODELS
    ):
        parser.error("select the Skylake-family target for this PMU profile")
    args.housekeeping = os.sched_getaffinity(0) - {args.cpu, *host["siblings"]}
    if not args.housekeeping:
        parser.error(
            "Provide a separate housekeeping CPU for QEMU device threads"
        )
    # Keep this sampler and QEMU device threads away from the measured core.
    # The native benchmark and the vCPU set their own single-CPU affinity.
    os.sched_setaffinity(0, args.housekeeping)
    if not shutil.which(args.qemu):
        parser.error("QEMU executable missing")
    manifest = json.loads((args.image / "manifest.json").read_text())["sha256"]
    hashes = {
        k: sha256(args.image / k) for k in ("page-chase", "bzImage", "vmlinux")
    }
    if any(manifest.get(k) != v for k, v in hashes.items()):
        parser.error(
            "image and executable digests differ from the build manifest"
        )
    events = [] if args.smoke else SKL_EVENTS
    args.out.mkdir(parents=True, exist_ok=False)
    metadata = dict(
        host=host,
        sha256=hashes,
        events=events,
        smoke=args.smoke,
        housekeeping_cpus=sorted(args.housekeeping),
        clock_ticks_per_second=os.sysconf("SC_CLK_TCK"),
        pmu_profile="Intel SKL core V59" if events else None,
        guest_ram_mib=256,
        qemu_version=subprocess.check_output(
            [args.qemu, "--version"], text=True
        ),
        repetitions=args.repetitions,
        loads=args.loads,
        pages=args.pages,
    )
    (args.out / "host.json").write_text(json.dumps(metadata, indent=2) + "\n")
    arms = ("hardware-native", "hardware-ept")
    if not args.smoke:
        # Exercise both a last-level TLB capacity miss and an STLB hit.
        # A vPMU can accept an event but silently return zero.
        positives = {arm: set() for arm in arms}
        for pages in (256, 4096):
            dirname = args.out / f"pmu-control-{pages}"
            dirname.mkdir()
            for arm in arms:
                row = trial(
                    args, host, arm, pages, "page", 1, 65536, events, dirname
                )
                if arm == "hardware-ept" and not row["all_leaves_4k"]:
                    raise RuntimeError(f"Mixed KVM leaf sizes, see {dirname}")
                positives[arm].update(
                    k for k, v in row["counters"].items() if v > 0
                )
        for arm, measured in positives.items():
            if missing := {e.split("=")[0] for e in events} - measured:
                raise RuntimeError(
                    f"{arm}: no positive PMU controls for {sorted(missing)}"
                )
    with (args.out / "hardware.jsonl").open("x", buffering=1) as results:
        for rep in range(args.repetitions):
            for pages in args.pages:
                for seed in (1, 2):
                    split = (
                        "holdout" if pages in HOLDOUT or seed == 2 else "train"
                    )
                    for layout in ("page", "compact"):
                        dirname = args.out / f"{rep}-{pages}-{seed}-{layout}"
                        dirname.mkdir()
                        pair = []
                        for arm in (arms if rep % 2 == 0 else arms[::-1]):
                            row = trial(
                                args,
                                host,
                                arm,
                                pages,
                                layout,
                                seed,
                                args.loads,
                                events,
                                dirname,
                            )
                            if not args.smoke and not row.get(
                                "all_leaves_4k", True
                            ):
                                raise RuntimeError(
                                    f"Mixed KVM leaf sizes, see {dirname}"
                                )
                            if arm == "hardware-ept":
                                row.update(
                                    kernel_sha256=hashes["vmlinux"],
                                    bzimage_sha256=hashes["bzImage"],
                                )
                            pair.append(
                                dict(
                                    row,
                                    split=split,
                                    rep=rep,
                                    qualified=not args.smoke,
                                    binary_sha256=hashes["page-chase"],
                                )
                            )
                        for key in ("fingerprint", "checksum"):
                            if pair[0][key] != pair[1][key]:
                                raise RuntimeError(
                                    f"Paired {key} mismatch, see {dirname}"
                                )
                        for row in pair:
                            print(json.dumps(row), file=results)


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(str(exc))

"""Disk-free x86 paging regression using real CPU and walker ports."""

import argparse
import struct
from pathlib import Path

import m5
from m5.objects import (
    AddrRange,
    AtomicSimpleCPU,
    Cache,
    DerivO3CPU,
    L2XBar,
    Root,
    SimpleMemory,
    SrcClockDomain,
    System,
    SystemXBar,
    TimingSimpleCPU,
    VoltageDomain,
    X86FsWorkload,
    X86MinorCPU,
)

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--cpu", choices=["atomic", "timing", "o3", "minor"], default="atomic"
)
parser.add_argument("--caches", action="store_true")
parser.add_argument("--combined-entries", type=int, default=0)
parser.add_argument("--combined-hit-cycles", type=int, default=0)
parser.add_argument("--guest-entries", type=int, default=64)
parser.add_argument(
    "--tlb-profile",
    choices=["legacy", "skylake-client", "alder-lake-p"],
    default="legacy",
)
parser.add_argument(
    "--tlb-timing", choices=["geometry", "illustrative"], default="geometry"
)
parser.add_argument(
    "--tlb-cycles", type=int, nargs=3, metavar=("ITLB", "DTLB", "STLB")
)
parser.add_argument(
    "--tlb-replacement", choices=["lru", "fifo", "random"], default="lru"
)
parser.add_argument("--tlb-index", choices=["vpn", "xor"], default="vpn")
parser.add_argument("--tlb-seed", type=int, default=1)
parser.add_argument(
    "--tlb-fill", choices=["eager", "stlb_first"], default="eager"
)
parser.add_argument(
    "--tlb-inclusion",
    choices=["independent", "inclusive"],
    default="independent",
)
parser.add_argument(
    "--page1g", action="store_true", help="Advertise CPUID PDPE1GB"
)
parser.add_argument("--combined-fixture", action="store_true")
parser.add_argument("--benchmark-pages", type=int, metavar="1..128")
parser.add_argument("--benchmark-native", action="store_true")
parser.add_argument(
    "--direct-walker",
    action="store_true",
    help="Bypass the walker cache (raw coherent swaps are unsupported)",
)
parser.add_argument("--no-snoop-filter", action="store_true")
parser.add_argument(
    "--physical-bits",
    type=int,
    choices=[32, 40, 48, 52],
    default=48,
    help="Advertise this MAXPHYADDR through CPUID.80000008H",
)
parser.add_argument(
    "--vmx-high-memory",
    action="store_true",
    help="Install real RAM above bit 48 for VMX address validation",
)
parser.add_argument(
    "--pcid",
    action="store_true",
    help="Advertise PCID for control-register tests",
)
parser.add_argument(
    "--guest",
    choices=[
        "vmx_operands",
        "vmresume",
        "ept_entry",
        "translation_study",
        "vmx_transition",
        "vmx_nmi",
        "vmx_address",
        "vmx_msrs",
        "paging",
        "paging_1g",
        "legacy",
        "pae",
        "gdb",
    ],
    default="paging",
)
parser.add_argument(
    "--vmresume-latency",
    type=int,
    help="Uncalibrated O3 VMRESUME execution latency in cycles",
)
parser.add_argument(
    "--vmlaunch-latency",
    type=int,
    help="Uncalibrated O3 VMLAUNCH execution latency in cycles",
)
parser.add_argument(
    "--gdb-socket", help="Wait for a debugger on this Unix socket"
)
parser.add_argument(
    "--fixture",
    action="store_true",
    help="Inspect MMU results directly using a suspended CPU",
)
parser.add_argument(
    "--checkpoint-at",
    type=int,
    default=0,
    help="Drain and checkpoint after this many ticks",
)
parser.add_argument("--restore", type=Path)
parser.add_argument(
    "--vmx-root-checkpoint",
    action="store_true",
    help="Checkpoint at the transition guest's VMX-root marker",
)
parser.add_argument(
    "--pae-checkpoint",
    action="store_true",
    help="Checkpoint after PDPTE memory diverges from retained state",
)
parser.add_argument("--switch-to", choices=["atomic", "timing", "o3"])
parser.add_argument("--switch-at", type=int, default=6025000)
parser.add_argument(
    "--transport",
    action="store_true",
    help="Include shared transport and lifecycle fixture cases",
)
parser.add_argument(
    "--ept-only",
    action="store_true",
    help="Run standalone EPT walker tests in all memory modes",
)
parser.add_argument(
    "--nested-tlb",
    choices=["uncached", "stage1", "combined", "hybrid"],
    default="combined",
)
parser.add_argument(
    "--tlb-bank",
    nargs=3,
    action="append",
    default=[],
    metavar=("BANK", "SETS", "WAYS"),
    help="Override a bank (itb4k, itbLarge, dtb4k, dtbLarge, dtb1g, stlbCommon, stlb1g)",
)
args = parser.parse_args()
if args.combined_hit_cycles < 0:
    parser.error("--combined-hit-cycles must be nonnegative")
if args.combined_entries < 0 or args.guest_entries < 1:
    parser.error("invalid TLB capacity")
if args.benchmark_pages is not None and not 1 <= args.benchmark_pages <= 128:
    parser.error("--benchmark-pages must be between 1 and 128")
if args.benchmark_native and not args.benchmark_pages:
    parser.error("--benchmark-native requires --benchmark-pages")
if args.benchmark_pages and args.guest != "translation_study":
    parser.error("--benchmark-pages requires the translation_study guest")
if args.combined_fixture and args.combined_entries not in (0, 2):
    parser.error("the replacement fixture needs zero or two combined entries")
if args.vmx_high_memory and (
    (args.physical_bits != 52 and not args.restore)
    or args.guest != "vmx_address"
):
    parser.error("--vmx-high-memory requires vmx_address and 52 physical bits")
if args.vmx_root_checkpoint and (
    args.guest not in ("vmx_transition", "vmx_address")
    or (args.guest == "vmx_address" and not args.vmx_high_memory)
    or args.restore
    or args.checkpoint_at
    or args.switch_to
    or args.fixture
    or args.transport
    or args.ept_only
):
    parser.error(
        "--vmx-root-checkpoint requires a fresh vmx_transition or high-memory "
        "vmx_address guest "
        "without other checkpoint, fixture or switching options"
    )
if args.ept_only and (
    args.cpu not in ("atomic", "timing")
    or args.transport
    or args.switch_to
    or args.restore
    or args.checkpoint_at
):
    parser.error(
        "--ept-only requires an atomic or timing context without "
        "transport, CPU switching, or checkpoints"
    )
for instruction in ("vmresume", "vmlaunch"):
    latency = getattr(args, instruction + "_latency")
    if latency is not None and (
        args.cpu != "o3" or args.switch_to or latency < 1
    ):
        parser.error(
            f"--{instruction}-latency requires O3, no CPU switch, "
            "and >= 1 cycle"
        )
args.fixture |= args.transport or args.ept_only or args.combined_fixture
alder = args.tlb_profile == "alder-lake-p"
banked = args.tlb_profile != "legacy"
root = Root(full_system=True)
root.system = system = System()
system.clk_domain = SrcClockDomain(
    clock="2GHz", voltage_domain=VoltageDomain()
)
system.mem_mode = "atomic" if args.cpu == "atomic" else "timing"
system.mem_ranges = [AddrRange("64MiB")]
system.membus = SystemXBar()
if args.no_snoop_filter:
    from m5.params import NULL

    system.membus.snoop_filter = NULL
system.memory = SimpleMemory(range=system.mem_ranges[0], latency="30ns")
system.memory.port = system.membus.mem_side_ports
if args.vmx_high_memory:
    high_range = AddrRange(1 << 48, size="64KiB")
    system.mem_ranges = [*system.mem_ranges, high_range]
    system.high_memory = SimpleMemory(range=high_range, latency="30ns")
    system.high_memory.port = system.membus.mem_side_ports
system.system_port = system.membus.cpu_side_ports
system.cpu = {
    "atomic": AtomicSimpleCPU,
    "timing": TimingSimpleCPU,
    "o3": DerivO3CPU,
    "minor": X86MinorCPU,
}[args.cpu]()
if args.cpu == "o3":
    latencies = {
        "VmxResume": args.vmresume_latency,
        "VmxLaunch": args.vmlaunch_latency,
    }
    for unit in system.cpu.instQueues[0].fuPool.FUList:
        for op in unit.opList:
            latency = latencies.get(str(op.opClass))
            if latency is not None:
                op.opLat = latency
if args.caches:
    data_bus = system.membus
    if alder:
        system.l2bus = L2XBar()
        system.l2cache = Cache(
            size="1280KiB",
            assoc=10,
            tag_latency=8,
            data_latency=8,
            response_latency=2,
            mshrs=16,
            tgts_per_mshr=8,
        )
        system.l2bus.mem_side_ports = system.l2cache.cpu_side
        system.l2cache.mem_side = system.membus.cpu_side_ports
        data_bus = system.l2bus
    for name, alder_size, alder_ways in (
        ("icache", "32KiB", 8),
        ("dcache", "48KiB", 12),
    ):
        cache = Cache(
            size=alder_size if alder else "16KiB",
            assoc=alder_ways if alder else 2,
            tag_latency=2,
            data_latency=2,
            response_latency=2,
            mshrs=4,
            tgts_per_mshr=8,
        )
        setattr(system, name, cache)
        cache.mem_side = data_bus.cpu_side_ports
        setattr(system.cpu, name + "_port", cache.cpu_side)
else:
    system.cpu.icache_port = system.membus.cpu_side_ports
    system.cpu.dcache_port = system.membus.cpu_side_ports


def configure_tlb(cpu):
    if banked:
        if (
            args.combined_entries
            or args.combined_hit_cycles
            or args.guest_entries != 64
        ):
            parser.error(
                "legacy TLB sizes and hit latency require --tlb-profile legacy"
            )
        cpu.mmu.configureHierarchy(
            threads=int(cpu.numThreads),
            timing=args.tlb_timing,
            cycles=args.tlb_cycles,
            replacement=args.tlb_replacement,
            indexing=args.tlb_index,
            seed=args.tlb_seed,
            fill=args.tlb_fill,
            inclusion=args.tlb_inclusion,
            nested=args.nested_tlb,
            profile=args.tlb_profile,
        )
        banks = dict(
            zip(
                (
                    "itb4k",
                    "itbLarge",
                    "dtb4k",
                    "dtbLarge",
                    "dtb1g",
                    "stlbCommon",
                    "stlb1g",
                ),
                [*cpu.mmu.itb.banks, *cpu.mmu.dtb.banks, *cpu.mmu.stlb.banks],
            )
        )
        for name, sets, ways in args.tlb_bank:
            if name not in banks:
                parser.error(f"unknown TLB bank {name}")
            banks[name].sets = int(sets)
            banks[name].ways = int(ways)
    else:
        if (
            args.tlb_bank
            or args.tlb_cycles
            or args.tlb_timing != "geometry"
            or args.tlb_replacement != "lru"
            or args.tlb_index != "vpn"
            or args.tlb_seed != 1
            or args.tlb_fill != "eager"
            or args.tlb_inclusion != "independent"
            or args.nested_tlb != "combined"
        ):
            parser.error("hierarchy parameters require a banked --tlb-profile")
        # The original fixture deliberately checks a shared I/D TLB.
        cpu.mmu.dtb.size = args.guest_entries
        cpu.mmu.dtb.combined_entries = args.combined_entries
        cpu.mmu.dtb.combined_hit_latency = args.combined_hit_cycles
        cpu.mmu.itb = cpu.mmu.dtb


configure_tlb(system.cpu)
if alder and args.caches and not args.direct_walker:
    walker_port = system.l2bus.cpu_side_ports
elif args.caches and not args.direct_walker:
    system.walkcache = Cache(
        size="8KiB",
        assoc=4,
        tag_latency=1,
        data_latency=1,
        response_latency=1,
        mshrs=4,
        tgts_per_mshr=8,
    )
    system.walkcache.mem_side = system.membus.cpu_side_ports
    if banked:
        system.walkbus = L2XBar(
            width=64,
            frontend_latency=0,
            forward_latency=0,
            response_latency=0,
            snoop_response_latency=0,
        )
        system.walkbus.mem_side_ports = system.walkcache.cpu_side
        walker_port = system.walkbus.cpu_side_ports
    else:
        walker_port = system.walkcache.cpu_side
else:
    walker_port = system.membus.cpu_side_ports
system.cpu.mmu.dtb.walker.port = walker_port
if banked:
    system.cpu.mmu.itb.walker.port = walker_port
system.cpu.createInterruptController()
system.cpu.createThreads()
address_sizes = list(system.cpu.isa[0].LongModeAddressSize)
address_sizes[0] = (int(address_sizes[0]) & ~0xFF) | args.physical_bits
system.cpu.isa[0].LongModeAddressSize = address_sizes
if args.page1g:
    extended = list(system.cpu.isa[0].FamilyModelSteppingBrandFeatures)
    extended[2] = int(extended[2]) | (1 << 26)
    system.cpu.isa[0].FamilyModelSteppingBrandFeatures = extended
if args.pcid:
    features = list(system.cpu.isa[0].FamilyModelStepping)
    features[3] = int(features[3]) | (1 << 17)
    system.cpu.isa[0].FamilyModelStepping = features
if args.switch_to:
    system.switch_cpu = {
        "atomic": AtomicSimpleCPU,
        "timing": TimingSimpleCPU,
        "o3": DerivO3CPU,
    }[args.switch_to](cpu_id=0, switched_out=True)
    configure_tlb(system.switch_cpu)
    system.switch_cpu.createThreads()
    system.switch_cpu.isa[0].LongModeAddressSize = address_sizes
    if args.page1g:
        system.switch_cpu.isa[0].FamilyModelSteppingBrandFeatures = extended
    if args.pcid:
        system.switch_cpu.isa[0].FamilyModelStepping = features
system.cpu.interrupts[0].pio = system.membus.mem_side_ports
system.cpu.interrupts[0].int_requestor = system.membus.cpu_side_ports
system.cpu.interrupts[0].int_responder = system.membus.mem_side_ports
system.workload = X86FsWorkload(
    object_file=str(Path(__file__).with_name(args.guest + ".elf")),
    exit_on_kernel_panic=False,
    load_addr_mask=0xFFFFFFFFFFFFFFFF,
)
if args.gdb_socket:
    system.workload.remote_gdb_port = args.gdb_socket
    system.workload.wait_for_remote_gdb = True
input_file = Path(m5.options.outdir) / "functional-input.bin"
if args.guest == "translation_study":
    arm = (1 if args.benchmark_native else 2) if args.benchmark_pages else 0
    input_file.write_bytes(struct.pack("<QQ", arm, args.benchmark_pages or 0))
else:
    input_file.write_bytes(bytes.fromhex("0011223344556677"))
system.readfile = str(input_file)
if args.fixture:
    if args.cpu not in ("atomic", "timing"):
        parser.error("The direct fixture uses an atomic or timing context")
    from m5.objects import X86PagingTester

    system.paging_tester = X86PagingTester(
        system=system,
        transport_cases=args.transport,
        ept_only=args.ept_only,
        combined_cases=args.combined_fixture,
    )
    system.cpu.mmu.dtb.walker.port.splice(
        system.paging_tester.cpu_side, system.paging_tester.mem_side
    )
m5.instantiate(str(args.restore) if args.restore else None)
if args.checkpoint_at:
    event = m5.simulate(args.checkpoint_at)
    if event.getCause() != "simulate() limit reached":
        raise RuntimeError(
            f"Unexpected pre-checkpoint exit: {event.getCause()}"
        )
    m5.checkpoint(str(Path(m5.options.outdir) / "checkpoint"))
if args.switch_to and args.guest not in ("pae", "vmx_transition"):
    event = m5.simulate(args.switch_at)
    if event.getCause() != "simulate() limit reached":
        raise RuntimeError(f"Unexpected pre-switch exit: {event.getCause()}")
    m5.switchCpus(system, [(system.cpu, system.switch_cpu)])
# Each exit reports a test ID in its code. Zero is a complete pass.
event = m5.simulate(10_000_000_000)
if args.benchmark_pages:
    if event.getCause() != "m5_exit instruction encountered":
        raise RuntimeError(f"Missing start marker: {event.getCause()}")
    m5.drain()
    system.cpu.flushTLBs()  # This harness has one participating CPU.
    m5.stats.reset()
    start = m5.curTick()
    event = m5.simulate(10_000_000_000)
    if event.getCause() != "m5_exit instruction encountered":
        raise RuntimeError(f"Missing end marker: {event.getCause()}")
    m5.drain()
    print(f"TRANSLATION ROI ticks={m5.curTick() - start}")
    m5.stats.dump()
    event = m5.simulate(10_000_000_000)
if (
    args.guest == "vmx_transition"
    or (args.guest == "vmx_address" and args.vmx_high_memory)
) and not args.restore:
    if event.getCause() != "m5_exit instruction encountered":
        raise RuntimeError(
            f"Missing VMX-root marker: {event.getCause()} "
            f"code={event.getCode()}"
        )
    print("VMX ROOT MARKER: current VMCS and guest RIP set")
    if args.vmx_root_checkpoint:
        m5.checkpoint(str(Path(m5.options.outdir) / "checkpoint"))
    if args.switch_to and args.guest == "vmx_transition":
        m5.switchCpus(system, [(system.cpu, system.switch_cpu)])
    event = m5.simulate(10_000_000_000)
if (
    args.guest == "pae"
    and event.getCause() == "m5_exit instruction encountered"
):
    if args.pae_checkpoint:
        m5.checkpoint(str(Path(m5.options.outdir) / "checkpoint"))
    if args.switch_to:
        m5.switchCpus(system, [(system.cpu, system.switch_cpu)])
    event = m5.simulate(10_000_000_000)
print(f"PAGING RESULT: {event.getCause()} code={event.getCode()}")
if args.fixture:
    raise SystemExit(0 if event.getCause() == "paging fixture passed" else 1)
if (
    event.getCause() != "m5_fail instruction encountered"
    or event.getCode() != 0
):
    raise SystemExit(event.getCode() or 1)

expected = bytes.fromhex("efcdab89674523011032547698badcfe")
if args.guest in ("paging", "paging_1g"):
    assert (
        Path(m5.options.outdir) / "functional.bin"
    ).read_bytes() == expected

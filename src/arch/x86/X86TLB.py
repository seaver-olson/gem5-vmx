# Copyright (c) 2007 The Hewlett-Packard Development Company
# All rights reserved.
#
# The license below extends only to copyright in the software and shall
# not be construed as granting a license to any other intellectual
# property including but not limited to intellectual property relating
# to a hardware implementation of the functionality of the software
# licensed hereunder.  You may use the software subject to the license
# terms below provided that you ensure that this notice is replicated
# unmodified and in its entirety in all distributions of the software,
# modified or unmodified, in source code or in binary form.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are
# met: redistributions of source code must retain the above copyright
# notice, this list of conditions and the following disclaimer;
# redistributions in binary form must reproduce the above copyright
# notice, this list of conditions and the following disclaimer in the
# documentation and/or other materials provided with the distribution;
# neither the name of the copyright holders nor the names of its
# contributors may be used to endorse or promote products derived from
# this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
# "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
# LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
# A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
# OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
# SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
# LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
# DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
# THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
# (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

from m5.objects.BaseTLB import BaseTLB
from m5.objects.ClockedObject import ClockedObject
from m5.params import *
from m5.proxy import *
from m5.SimObject import SimObject


class X86PagetableWalker(ClockedObject):
    type = "X86PagetableWalker"
    cxx_class = "gem5::X86ISA::Walker"
    cxx_header = "arch/x86/pagetable_walker.hh"

    port = RequestPort("Port for the hardware table walker")
    system = Param.System(Parent.any, "system object")
    num_squash_per_cycle = Param.Unsigned(
        4, "Number of outstanding walks that can be squashed per cycle"
    )


class X86TLBBank(SimObject):
    type = "X86TLBBank"
    cxx_class = "gem5::X86ISA::TlbBank"
    cxx_header = "arch/x86/tlb_bank_config.hh"

    sets = Param.Unsigned("Power-of-two set count per bank")
    ways = Param.Unsigned("Associativity, including all mapping kinds")
    page_shifts = VectorParam.Unsigned("Supported page sizes in log2 bytes")
    threads = Param.Unsigned(1, "Configured logical threads on this core")
    sharing = Param.String("fixed", "dynamic, fixed ways, or private copies")
    indexing = Param.String("vpn", "vpn or xor-folded VPN")
    replacement = Param.String("lru", "lru, fifo, or random")
    seed = Param.UInt64(1, "Random replacement seed")


class X86TLB(BaseTLB):
    type = "X86TLB"
    cxx_class = "gem5::X86ISA::TLB"
    cxx_header = "arch/x86/tlb.hh"

    banks = VectorParam.X86TLBBank([], "Page-size banks for this level")
    overlap_bank_vpn_bit = Param.Int(
        -1,
        "Initial VPN bit for selecting among overlapping banks; -1 forbids overlap",
    )
    lookup_cycles = Param.Cycles(0, "Per-probe timing-mode CPU cycles")
    size = Param.Unsigned(64, "Legacy single-level TLB entries")
    combined_entries = Param.Unsigned(0, "Final guest/EPT translations")
    combined_hit_latency = Param.Cycles(
        0, "Extra CPU cycles for a usable combined hit in timing mode"
    )
    system = Param.System(Parent.any, "system object")
    walker = Param.X86PagetableWalker(
        X86PagetableWalker(), "page table walker"
    )

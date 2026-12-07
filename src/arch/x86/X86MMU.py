# -*- mode:python -*-

# Copyright (c) 2020 ARM Limited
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

from m5.objects.BaseMMU import BaseMMU
from m5.objects.X86TLB import (
    X86TLB,
    X86TLBBank,
)
from m5.params import (
    NULL,
    Param,
)
from m5.proxy import Parent


class X86MMU(BaseMMU):
    type = "X86MMU"
    cxx_class = "gem5::X86ISA::MMU"
    cxx_header = "arch/x86/mmu.hh"
    system = Param.System(Parent.any, "System owning physical address spaces")
    itb = X86TLB(entry_type="instruction")
    dtb = X86TLB(entry_type="data")

    stlb = Param.X86TLB(NULL, "Core-shared second-level TLB")
    nested_mode = Param.String(
        "combined", "uncached, stage1, combined, or hybrid"
    )
    fill_policy = Param.String("eager", "eager or stlb_first")
    inclusion = Param.String("independent", "independent or inclusive")

    def configureHierarchy(
        self,
        threads=1,
        timing="geometry",
        cycles=None,
        replacement="lru",
        indexing="vpn",
        seed=1,
        fill="eager",
        inclusion="independent",
        nested="combined",
        profile="skylake-client",
    ):
        """Install split L1 TLBs and a core-shared STLB."""
        if profile not in {"skylake-client", "alder-lake-p"}:
            raise ValueError(f"unknown x86 TLB profile: {profile}")
        alder = profile == "alder-lake-p"
        if alder and threads != 1:
            raise ValueError("alder-lake-p models one active P-core thread")
        delays = {"geometry": (0, 0, 0), "illustrative": (1, 1, 8)}[timing]
        if cycles is not None:
            if len(cycles) != 3 or any(x < 0 for x in cycles):
                raise ValueError("expected three nonnegative lookup latencies")
            delays = cycles

        def bank(sets, ways, shifts, sharing="fixed"):
            return X86TLBBank(
                sets=sets,
                ways=ways,
                page_shifts=shifts,
                sharing=sharing,
                threads=threads,
                replacement=replacement,
                indexing=indexing,
                seed=seed,
            )

        self.nested_mode = nested
        self.fill_policy = fill
        self.inclusion = inclusion
        self.stlb = X86TLB(
            size=0,
            entry_type="unified",
            banks=(
                [bank(128, 8, [12, 21, 22]), bank(128, 8, [12, 30])]
                if alder
                else [bank(128, 12, [12, 21, 22]), bank(4, 4, [30])]
            ),
            overlap_bank_vpn_bit=7 if alder else -1,
            walker=NULL,
            lookup_cycles=delays[2],
        )
        self.itb = X86TLB(
            size=0,
            entry_type="instruction",
            banks=[
                bank(32 if alder else 16, 8, [12], "dynamic"),
                bank(4 if alder else 1, 8, [21, 22], "private"),
            ],
            next_level=self.stlb,
            lookup_cycles=delays[0],
        )
        self.dtb = X86TLB(
            size=0,
            entry_type="data",
            banks=[
                bank(16, 4, [12]),
                bank(8, 4, [21, 22]),
                bank(1, 8 if alder else 4, [30]),
            ],
            next_level=self.stlb,
            lookup_cycles=delays[1],
        )

    @classmethod
    def walkerPorts(cls):
        return ["mmu.itb.walker.port", "mmu.dtb.walker.port"]

    def connectWalkerPorts(self, iport, dport):
        self.itb.walker.port = iport
        self.dtb.walker.port = dport

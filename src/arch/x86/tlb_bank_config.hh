/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */
#ifndef __ARCH_X86_TLB_BANK_CONFIG_HH__
#define __ARCH_X86_TLB_BANK_CONFIG_HH__

#include "arch/x86/tlb_bank.hh"
#include "params/X86TLBBank.hh"
#include "sim/sim_object.hh"

namespace gem5::X86ISA
{

class TLB;

class TlbBank : public SimObject
{
  public:
    PARAMS(X86TLBBank);
    TlbBankStore store;
    void
    attach(TLB *level)
    {
        fatal_if(owner && owner != level,
                 "Physical TLB bank shared across levels");
        owner = level;
    }

    explicit TlbBank(const X86TLBBankParams &p);

  private:
    TLB *owner = nullptr;
};

} // namespace gem5::X86ISA

#endif

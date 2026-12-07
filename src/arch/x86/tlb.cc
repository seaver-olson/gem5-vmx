/*
 * Copyright (c) 2007-2008 The Hewlett-Packard Development Company
 * All rights reserved.
 *
 * The license below extends only to copyright in the software and shall
 * not be construed as granting a license to any other intellectual
 * property including but not limited to intellectual property relating
 * to a hardware implementation of the functionality of the software
 * licensed hereunder.  You may use the software subject to the license
 * terms below provided that you ensure that this notice is replicated
 * unmodified and in its entirety in all distributions of the software,
 * modified or unmodified, in source code or in binary form.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are
 * met: redistributions of source code must retain the above copyright
 * notice, this list of conditions and the following disclaimer;
 * redistributions in binary form must reproduce the above copyright
 * notice, this list of conditions and the following disclaimer in the
 * documentation and/or other materials provided with the distribution;
 * neither the name of the copyright holders nor the names of its
 * contributors may be used to endorse or promote products derived from
 * this software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 * "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 * LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
 * A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
 * OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 * SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 * LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 * DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 * THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 * (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#include "arch/x86/tlb.hh"

#include <set>

#include "arch/x86/mmu.hh"
#include "arch/x86/pagetable_walker.hh"
#include "arch/x86/tlb_bank_config.hh"
#include "base/trace.hh"
#include "cpu/thread_context.hh"
#include "debug/TLB.hh"
#include "sim/full_system.hh"

namespace gem5
{

namespace X86ISA {

TLB::TLB(const Params &p)
    : BaseTLB(p),
      configAddress(0),
      combined(p.combined_entries),
      combinedHitLatency(p.combined_hit_latency),
      lookupCycles(p.lookup_cycles),
      banks(p.banks),
      overlapBankVpnBit(p.overlap_bank_vpn_bit),
      size(banks.empty() ? p.size : 0),
      tlb(size),
      lruSeq(0),
      stats(this),
      combinedStats(this),
      levelStats(this)
{
    if (!size && !banked()) {
        fatal("TLBs must have a non-zero size.\n");
    }

    fatal_if(!banked() && nextLevel(), "Unbanked x86 TLB has a next level");
    fatal_if(banked() && (p.combined_entries || p.combined_hit_latency),
             "Legacy combined capacity/latency cannot augment a banked TLB");
    fatal_if(overlapBankVpnBit < -1 || overlapBankVpnBit >= 64,
             "Invalid overlap bank VPN bit in %s", name());
    std::set<unsigned> shifts;
    for (auto *bank : banks) {
        bank->attach(this);
        for (unsigned shift : bank->store.shifts) {
            fatal_if(!shifts.insert(shift).second && overlapBankVpnBit < 0,
                     "Overlapping page-size banks in %s", name());
        }
    }

    for (int x = 0; x < size; x++) {
        tlb[x].trieHandle = NULL;
        freeList.push_back(&tlb[x]);
    }

    walker = p.walker;
    if (walker) {
        walker->setTLB(this);
    }
}

namespace
{

template <class Policy>
Policy
bankPolicy(const std::map<std::string, Policy> &options,
           const std::string &selected)
{
    auto it = options.find(selected);
    fatal_if(it == options.end(), "Unknown x86 TLB bank policy %s", selected);
    return it->second;
}

} // anonymous namespace

TlbBank::TlbBank(const X86TLBBankParams &p)
    : SimObject(p),
      store(
          p.sets, p.ways, p.threads,
          bankPolicy<BankSharing>({{"dynamic", BankSharing::Dynamic},
                                   {"fixed", BankSharing::Fixed},
                                   {"private", BankSharing::Private}},
                                  p.sharing),
          bankPolicy<BankIndex>(
              {{"vpn", BankIndex::Vpn}, {"xor", BankIndex::Xor}}, p.indexing),
          bankPolicy<BankReplacement>({{"lru", BankReplacement::Lru},
                                       {"fifo", BankReplacement::Fifo},
                                       {"random", BankReplacement::Random}},
                                      p.replacement),
          p.seed, p.page_shifts)
{
    fatal_if(p.page_shifts.empty(), "TLB bank must serve a page size");
    for (unsigned shift : p.page_shifts) {
        fatal_if(shift != 12 && shift != 21 && shift != 22 && shift != 30,
                 "Unsupported x86 TLB page shift %u", shift);
    }
}

TLB::LevelStats::LevelStats(statistics::Group *parent)
    : statistics::Group(parent, "hierarchy"),
      ADD_STAT(probes, statistics::units::Count::get(), "Physical probes"),
      ADD_STAT(fills, statistics::units::Count::get(), "Bank installations"),
      ADD_STAT(evictions, statistics::units::Count::get(),
               "Capacity evictions"),
      ADD_STAT(promotions, statistics::units::Count::get(),
               "STLB to L1 fills"),
      ADD_STAT(backInvalidations, statistics::units::Count::get(),
               "L1 entries dropped on inclusive STLB replacement"),
      ADD_STAT(invalidations, statistics::units::Count::get(),
               "Entries removed by architectural invalidation"),
      ADD_STAT(matches, statistics::units::Count::get(),
               "Covering tag matches"),
      ADD_STAT(hits, statistics::units::Count::get(),
               "Selected usable entries"),
      ADD_STAT(misses, statistics::units::Count::get(), "No matching tag"),
      ADD_STAT(denied, statistics::units::Count::get(),
               "Permission fallbacks"),
      ADD_STAT(dirty, statistics::units::Count::get(), "Dirty-bit fallbacks"),
      ADD_STAT(superseded, statistics::units::Count::get(),
               "Usable stage-one matches superseded by a final hit")
{
    for (auto *stat :
         {&matches, &hits, &misses, &denied, &dirty, &superseded}) {
        stat->init(9);
        unsigned i = 0;
        for (const std::string kind : {"native", "guest", "combined"}) {
            for (const auto *access : {"Read", "Write", "Fetch"}) {
                stat->subname(i++, kind + access);
            }
        }
    }
}

std::optional<BankEntry>
TLB::probe(MappingKind kind, const CombinedTag &tag, Addr va, unsigned bytes,
           unsigned thread, bool touch)
{
    for (auto *bank : banks) {
        if (auto hit =
                bank->store.lookup(kind, tag, va, bytes, thread, touch)) {
            return hit;
        }
    }
    return {};
}

void
TLB::attach(const BaseMMU *mmu)
{
    fatal_if(owner && owner != mmu, "TLB level used by multiple MMUs");
    owner = mmu;
}

void
TLB::selected(const BankEntry &entry, unsigned thread, BaseMMU::Mode mode)
{
    ++levelStats.hits[LevelStats::index(entry.kind, mode)];
    if (auto *bank = bankFor(entry.linearBase, entry.shift)) {
        bank->store.touch(entry, thread);
    }
}

// This is an explicit modeling policy, not a claim about Intel's bank select.
// Compute from the mapping's VPN so refresh and LRU touch select the same
// bank.
TlbBank *
TLB::bankFor(Addr address, unsigned shift) const
{
    unsigned eligible = 0;
    TlbBank *first = nullptr;
    for (auto *bank : banks) {
        if (!bank->store.supports(shift)) {
            continue;
        }
        if (!first) {
            first = bank;
        }
        if (overlapBankVpnBit < 0) {
            return first;
        }
        ++eligible;
    }
    if (eligible < 2) {
        return first;
    }
    unsigned index = ((address >> shift) >> overlapBankVpnBit) % eligible;
    for (auto *bank : banks) {
        if (bank->store.supports(shift) && index-- == 0) {
            return bank;
        }
    }
    return nullptr;
}

bool
TLB::supports(unsigned shift) const
{
    return std::any_of(banks.begin(), banks.end(), [shift](const auto *bank) {
        return bank->store.supports(shift);
    });
}

std::optional<BankEntry>
TLB::fill(const BankEntry &entry, unsigned thread)
{
    if (auto *bank = bankFor(entry.linearBase, entry.shift)) {
        ++levelStats.fills;
        bool refresh = false;
        auto victim = bank->store.insert(entry, thread, &refresh);
        if (victim && !refresh) {
            ++levelStats.evictions;
        }
        return victim;
    }
    return {};
}

unsigned
TLB::invalidateBanks(const std::function<bool(const BankEntry &)> &matches)
{
    unsigned removed = 0;
    for (auto *bank : banks) {
        removed += bank->store.invalidate(matches);
    }
    return removed;
}

TLB::CombinedStats::CombinedStats(statistics::Group *parent)
    : statistics::Group(parent, "combined"),
      ADD_STAT(readHits, statistics::units::Count::get(), "Usable read hits"),
      ADD_STAT(writeHits, statistics::units::Count::get(),
               "Usable write hits"),
      ADD_STAT(executeHits, statistics::units::Count::get(),
               "Usable fetch hits"),
      ADD_STAT(misses, statistics::units::Count::get(), "No covering entry"),
      ADD_STAT(
          permissionFallbacks, statistics::units::Count::get(),
          "Matching entries requiring permission checks on the slow path"),
      ADD_STAT(dirtyFallbacks, statistics::units::Count::get(),
               "Permitted accesses requiring a dirty update"),
      ADD_STAT(evictions, statistics::units::Count::get(),
               "Capacity evictions"),
      ADD_STAT(timingCompletions, statistics::units::Count::get(),
               "Successful timing translations involving a walk"),
      ADD_STAT(readTimingCompletions, statistics::units::Count::get(),
               "Successful data-read timing translations involving a walk"),
      ADD_STAT(userEptReads, statistics::units::Count::get(),
               "CPL3 data-read translation probes with EPT active"),
      ADD_STAT(
          timingTicks, statistics::units::Tick::get(),
          "Total latency of successful timing translations involving a walk")
{}

void
TLB::CombinedStats::hit(BaseMMU::Mode mode)
{
    switch (mode) {
        case BaseMMU::Read:
            ++readHits;
            break;
        case BaseMMU::Write:
            ++writeHits;
            break;
        case BaseMMU::Execute:
            ++executeHits;
            break;
        default:
            panic("Unknown combined translation access");
    }
}

void
TLB::recordAccess(BaseMMU::Mode mode)
{
    switch (mode) {
      case BaseMMU::Read: ++stats.rdAccesses; break;
      case BaseMMU::Write: ++stats.wrAccesses; break;
      case BaseMMU::Execute: ++stats.exAccesses; break;
      default: panic("Invalid translation access mode");
    }
}

void
TLB::recordMiss(BaseMMU::Mode mode)
{
    switch (mode) {
      case BaseMMU::Read: ++stats.rdMisses; break;
      case BaseMMU::Write: ++stats.wrMisses; break;
      case BaseMMU::Execute: ++stats.exMisses; break;
      default: panic("Invalid translation access mode");
    }
}

void
TLB::evict(TlbEntry &entry)
{
    assert(entry.trieHandle);
    tries.at(entry.context).remove(entry.trieHandle);
    entry.trieHandle = nullptr;
    freeList.push_back(&entry);
}

void
TLB::evictLRU()
{
    // Find the entry with the lowest (and hence least recently updated)
    // sequence number.

    unsigned lru = 0;
    for (unsigned i = 1; i < size; i++) {
        if (tlb[i].lruSeq < tlb[lru].lruSeq)
            lru = i;
    }

    evict(tlb[lru]);
}

TlbEntry *
TLB::insert(Addr vpn, const TlbEntry &entry, TlbContext context)
{
    auto &trie = tries[context];
    // Replace any entry covering this page number: an identical walk that
    // completed first, or a different page size left by a paging-structure
    // change without invalidation. Either translation is permitted
    // (SDM 5.10.2.3); the most recent walk is at least as current. Other
    // smaller entries inside a new large page may remain, which the SDM
    // also allows.
    while (TlbEntry *existing = trie.lookup(vpn))
        evict(*existing);

    if (freeList.empty())
        evictLRU();

    TlbEntry *newEntry = freeList.front();
    freeList.pop_front();

    *newEntry = entry;
    newEntry->lruSeq = nextSeq();
    newEntry->vaddr = vpn;
    newEntry->context = context;
    if (FullSystem) {
        newEntry->trieHandle =
        trie.insert(vpn, TlbEntryTrie::MaxBits-entry.logBytes, newEntry);
    }
    else {
        newEntry->trieHandle =
        trie.insert(vpn, TlbEntryTrie::MaxBits, newEntry);
    }
    return newEntry;
}

uint64_t
TLB::generation() const
{
    uint64_t total = invalidationGeneration;
    for (const auto &[thread, count] : threadGenerations)
        total += count;
    return total;
}

uint64_t
TLB::generation(ContextID thread) const
{
    auto it = threadGenerations.find(thread);
    return invalidationGeneration +
        (it == threadGenerations.end() ? 0 : it->second);
}

TlbEntry *
TLB::lookup(Addr va, bool update_lru, TlbContext context)
{
    auto it = tries.find(context);
    TlbEntry *entry = it == tries.end() ? nullptr : it->second.lookup(va);
    if (entry && update_lru)
        entry->lruSeq = nextSeq();
    return entry;
}

void
TLB::flushAll()
{
    ++invalidationGeneration;
    combined.clear();
    levelStats.invalidations +=
        invalidateBanks([](const auto &) { return true; });
    DPRINTF(TLB, "Invalidating all entries.\n");
    for (unsigned i = 0; i < size; i++) {
        if (tlb[i].trieHandle) {
            tries.at(tlb[i].context).remove(tlb[i].trieHandle);
            tlb[i].trieHandle = NULL;
            freeList.push_back(&tlb[i]);
        }
    }
}

void
TLB::setConfigAddress(uint32_t addr)
{
    configAddress = addr;
}

void
TLB::flushNonGlobal()
{
    ++invalidationGeneration;
    combined.clear();
    levelStats.invalidations += invalidateBanks([](const auto &entry) {
        return entry.kind != MappingKind::Native || !entry.global;
    });
    DPRINTF(TLB, "Invalidating all non global entries.\n");
    for (unsigned i = 0; i < size; i++) {
        if (tlb[i].trieHandle && !tlb[i].global) {
            tries.at(tlb[i].context).remove(tlb[i].trieHandle);
            tlb[i].trieHandle = NULL;
            freeList.push_back(&tlb[i]);
        }
    }
}

void
TLB::demapPage(Addr va, uint64_t asn)
{
    ++invalidationGeneration;
    combined.clear();
    levelStats.invalidations += invalidateBanks([=](const auto &entry) {
        return (entry.global || entry.tag.pcid == asn) && entry.covers(va, 1);
    });
    // INVLPG also invalidates any global translation for the address.
    for (auto &entry : tlb) {
        if (entry.trieHandle && (entry.context.addressSpace == asn || entry.global) &&
            (va & ~mask(entry.logBytes)) == entry.vaddr) {
            tries.at(entry.context).remove(entry.trieHandle);
            entry.trieHandle = nullptr;
            freeList.push_back(&entry);
        }
    }
}

void
TLB::invalidatePage(Addr va, TlbContext context)
{
    // INVLPG and #PF invalidation affect only this logical processor, so
    // they do not make other threads' outstanding walks obsolete.
    ++threadGenerations[context.thread];
    combined.invalidateThread(context.thread);
    levelStats.invalidations += invalidateBanks([=](const auto &entry) {
        return entry.tag.thread == context.thread &&
               (entry.kind != MappingKind::Native || entry.global ||
                entry.tag.pcid == context.addressSpace) &&
               entry.covers(va, 1);
    });
    for (auto &entry : tlb) {
        if (entry.trieHandle && entry.context.thread == context.thread &&
            (entry.context.addressSpace == context.addressSpace || entry.global) &&
            (va & ~mask(entry.logBytes)) == entry.vaddr) {
            tries.at(entry.context).remove(entry.trieHandle);
            entry.trieHandle = nullptr;
            freeList.push_back(&entry);
        }
    }
}

// BaseTLB compatibility entrypoints. CPU requests are coordinated by MMU.
Fault
TLB::translateAtomic(const RequestPtr &req, ThreadContext *tc, BaseMMU::Mode mode)
{
    return static_cast<MMU *>(tc->getMMUPtr())->translateAtomic(req, tc, mode);
}

Fault
TLB::translateFunctional(const RequestPtr &req, ThreadContext *tc,
                         BaseMMU::Mode mode)
{
    return static_cast<MMU *>(tc->getMMUPtr())->translateFunctional(req, tc, mode);
}

void
TLB::translateTiming(const RequestPtr &req, ThreadContext *tc,
                     BaseMMU::Translation *translation, BaseMMU::Mode mode)
{
    static_cast<MMU *>(tc->getMMUPtr())->translateTiming(req, tc, translation, mode);
}

Fault
TLB::finalizePhysical(const RequestPtr &req, ThreadContext *tc,
                      BaseMMU::Mode mode) const
{
    return static_cast<MMU *>(tc->getMMUPtr())->finalizePhysical(req, tc, mode);
}

Walker *
TLB::getWalker()
{
    return walker;
}

TLB::TlbStats::TlbStats(statistics::Group *parent)
    : statistics::Group(parent),
      ADD_STAT(rdAccesses, statistics::units::Count::get(),
               "TLB accesses on read requests"),
      ADD_STAT(wrAccesses, statistics::units::Count::get(),
               "TLB accesses on write requests"),
      ADD_STAT(exAccesses, statistics::units::Count::get(),
               "TLB accesses on execute (instr) requests"),
      ADD_STAT(rdMisses, statistics::units::Count::get(),
               "TLB misses on read requests"),
      ADD_STAT(wrMisses, statistics::units::Count::get(),
               "TLB misses on write requests"),
      ADD_STAT(exMisses, statistics::units::Count::get(),
               "TLB misses on execute (instr) requests")
{
}

void
TLB::serialize(CheckpointOut &cp) const
{
    uint32_t _size = 0;
    SERIALIZE_SCALAR(_size);
    SERIALIZE_SCALAR(lruSeq);
}

void
TLB::unserialize(CheckpointIn &cp)
{
    flushAll();
    uint32_t _size;
    UNSERIALIZE_SCALAR(_size);
    UNSERIALIZE_SCALAR(lruSeq);
    // Translation caches are microarchitectural state. Old checkpoints may
    // contain Entry sections, but no live translation is restored from them.

}

Port *
TLB::getTableWalkerPort()
{
    return walker ? &walker->getPort("port") : nullptr;
}

} // namespace X86ISA
} // namespace gem5

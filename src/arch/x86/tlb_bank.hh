/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */

#ifndef __ARCH_X86_TLB_BANK_HH__
#define __ARCH_X86_TLB_BANK_HH__

#include <algorithm>
#include <optional>
#include <random>
#include <vector>

#include "arch/x86/combined_tlb.hh"
#include "base/logging.hh"

namespace gem5::X86ISA
{

enum class MappingKind
{
    Native,
    Guest,
    Combined
};
enum class BankReplacement
{
    Lru,
    Fifo,
    Random
};
enum class BankIndex
{
    Vpn,
    Xor
};
enum class BankSharing
{
    Dynamic,
    Fixed,
    Private
};

struct BankEntry : CombinedEntry
{
    MappingKind kind = MappingKind::Native;
    bool global = false;
    bool uncacheable = false;
    uint64_t residency = 0;

    bool
    sameValue(const BankEntry &other) const
    {
        return std::tie(guestBase, hostBase, writable, user, noExec,
                        guestDirty, patIndex, eptPermissions, eptType,
                        ignorePat, eptDirtyReady, global, uncacheable) ==
               std::tie(other.guestBase, other.hostBase, other.writable,
                        other.user, other.noExec, other.guestDirty,
                        other.patIndex, other.eptPermissions, other.eptType,
                        other.ignorePat, other.eptDirtyReady, other.global,
                        other.uncacheable);
    }

    bool
    sameMapping(const BankEntry &other) const
    {
        return kind == other.kind && tag == other.tag &&
               shift == other.shift && linearBase == other.linearBase;
    }
};

// Each slot has one replacement position regardless of the mapping kind.
class TlbBankStore
{
  private:
    struct Slot
    {
        std::optional<BankEntry> entry;
        uint64_t age = 0;
    };

    unsigned sets, ways, threads;
    BankSharing sharing;
    BankIndex indexing;
    BankReplacement replacement;
    std::mt19937_64 random;
    uint64_t sequence = 0, nextResidency = 0;
    std::vector<Slot> slots;

    std::pair<unsigned, unsigned>
    candidates(Addr address, unsigned shift, unsigned thread) const
    {
        panic_if(thread >= threads, "Invalid core-local TLB thread %u",
                 thread);
        Addr vpn = address >> shift;
        Addr hash = vpn;
        if (indexing == BankIndex::Xor && sets > 1) {
            while ((vpn /= sets) != 0) {
                hash ^= vpn;
            }
        }
        unsigned start = (hash & (sets - 1)) * ways;
        unsigned count = ways;
        if (sharing == BankSharing::Fixed) {
            count /= threads;
            start += thread * count;
        } else if (sharing == BankSharing::Private) {
            start += thread * sets * ways;
        }
        return {start, start + count};
    }

  public:
    const std::vector<unsigned> shifts;

    TlbBankStore(unsigned num_sets, unsigned assoc, unsigned num_threads,
                 BankSharing share, BankIndex index, BankReplacement policy,
                 uint64_t seed, const std::vector<unsigned> &page_shifts)
        : sets(num_sets),
          ways(assoc),
          threads(num_threads),
          sharing(share),
          indexing(index),
          replacement(policy),
          random(seed),
          shifts(page_shifts)
    {
        const bool uneven =
            threads && sharing == BankSharing::Fixed && ways % threads;
        fatal_if(!sets || (sets & (sets - 1)) || !ways || !threads || uneven,
                 "Invalid TLB geometry: %u sets, %u ways, %u threads", sets,
                 ways, threads);
        unsigned copies = sharing == BankSharing::Private ? threads : 1;
        slots.resize(size_t(sets) * ways * copies);
    }

    bool
    supports(unsigned shift) const
    {
        return std::find(shifts.begin(), shifts.end(), shift) != shifts.end();
    }

    std::optional<BankEntry>
    lookup(MappingKind kind, const CombinedTag &tag, Addr va, unsigned size,
           unsigned thread, bool touch = true)
    {
        for (unsigned shift : shifts) {
            auto [first, end] = candidates(va, shift, thread);
            for (unsigned i = first; i < end; ++i) {
                auto &slot = slots[i];
                const auto &e = slot.entry;
                if (e && e->shift == shift && e->kind == kind &&
                    e->tag == tag && e->covers(va, size)) {
                    if (touch && replacement == BankReplacement::Lru) {
                        slot.age = ++sequence;
                    }
                    return e;
                }
            }
        }
        return {};
    }

    void
    touch(const BankEntry &entry, unsigned thread)
    {
        if (replacement != BankReplacement::Lru) {
            return;
        }
        auto [first, end] = candidates(entry.linearBase, entry.shift, thread);
        for (unsigned i = first; i < end; ++i) {
            auto &slot = slots[i];
            if (slot.entry && slot.entry->residency == entry.residency) {
                slot.age = ++sequence;
                return;
            }
        }
    }

    // Updating an existing mapping consumes no additional way. Return
    // the displaced value when a slot or its cached mapping changes.
    std::optional<BankEntry>
    insert(BankEntry entry, unsigned thread, bool *refresh = nullptr)
    {
        assert(supports(entry.shift));
        auto [first, end] = candidates(entry.linearBase, entry.shift, thread);
        unsigned victim = first;
        for (unsigned i = first; i < end; ++i) {
            auto &slot = slots[i];
            if (slot.entry && slot.entry->sameMapping(entry)) {
                const bool changed = !slot.entry->sameValue(entry);
                auto old = changed ? slot.entry : std::nullopt;
                if (refresh) {
                    *refresh = changed;
                }
                entry.residency =
                    changed ? ++nextResidency : slot.entry->residency;
                slot.entry = entry;
                if (replacement == BankReplacement::Lru) {
                    slot.age = ++sequence;
                }
                return old;
            }
            if (!slot.entry ||
                (slots[victim].entry && slot.age < slots[victim].age)) {
                victim = i;
            }
        }
        if (slots[victim].entry && replacement == BankReplacement::Random) {
            std::uniform_int_distribution<unsigned> way(first, end - 1);
            victim = way(random);
        }
        auto old = slots[victim].entry;
        entry.residency = ++nextResidency;
        slots[victim] = {entry, ++sequence};
        return old;
    }

    template <class Predicate>
    unsigned
    invalidate(Predicate matches)
    {
        unsigned removed = 0;
        for (auto &slot : slots) {
            if (slot.entry && matches(*slot.entry)) {
                slot.entry.reset();
                ++removed;
            }
        }
        return removed;
    }
};

} // namespace gem5::X86ISA

#endif

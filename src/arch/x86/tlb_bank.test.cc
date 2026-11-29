/* Copyright (c) 2026 Seaver Olson, Loyola University Chicago
 * SPDX-License-Identifier: BSD-3-Clause
 */
#include <gtest/gtest.h>

#include "arch/x86/tlb_bank.hh"
#include "base/gtest/logging.hh"

namespace gem5::X86ISA
{
namespace
{

BankEntry
page(unsigned vpn, ContextID context = 7)
{
    BankEntry e{};
    e.tag.thread = context;
    e.shift = 12;
    e.linearBase = Addr(vpn) << 12;
    return e;
}

TEST(X86TlbBank, TwelveWaysAndMixedKinds)
{
    TlbBankStore bank(128, 12, 1, BankSharing::Fixed, BankIndex::Vpn,
                      BankReplacement::Lru, 1, {12, 21, 22});
    for (unsigned i = 0; i < 12; ++i) {
        auto e = page(128 * i);
        e.kind = i % 2 ? MappingKind::Combined : MappingKind::Guest;
        EXPECT_FALSE(bank.insert(e, 0));
    }
    auto e = page(0);
    EXPECT_TRUE(bank.lookup(MappingKind::Guest, e.tag, 0, 1, 0));
    auto victim = bank.insert(page(128 * 12), 0);
    ASSERT_TRUE(victim);
    EXPECT_EQ(victim->linearBase, page(128).linearBase);
    EXPECT_EQ(victim->kind, MappingKind::Combined);
}

TEST(X86TlbBank, PartitionUsesLocalThread)
{
    for (auto sharing :
         {BankSharing::Fixed, BankSharing::Private, BankSharing::Dynamic}) {
        TlbBankStore bank(1, 12, 2, sharing, BankIndex::Vpn,
                          BankReplacement::Fifo, 1, {12});
        unsigned ways = sharing == BankSharing::Fixed ? 6 : 12;
        for (unsigned i = 0; i < ways; ++i) {
            EXPECT_FALSE(bank.insert(page(i, 19), 0));
        }
        auto displaced = bank.insert(page(0, 20), 1);
        EXPECT_EQ(bool(displaced), sharing == BankSharing::Dynamic);
        EXPECT_TRUE(bank.insert(page(ways, 19), 0));
        EXPECT_TRUE(
            bank.lookup(MappingKind::Native, page(0, 20).tag, 0, 1, 1));
    }
}

TEST(X86TlbBank, ReplacementAndRange)
{
    for (auto policy : {BankReplacement::Lru, BankReplacement::Fifo,
                        BankReplacement::Random}) {
        TlbBankStore a(1, 2, 1, BankSharing::Fixed, BankIndex::Vpn, policy,
                       314, {12});
        auto b = a;
        for (auto *bank : {&a, &b}) {
            bank->insert(page(0), 0);
            bank->insert(page(1), 0);
            EXPECT_TRUE(
                bank->lookup(MappingKind::Native, page(0).tag, 4095, 1, 0));
            EXPECT_FALSE(
                bank->lookup(MappingKind::Native, page(0).tag, 4095, 2, 0));
        }
        auto victim = a.insert(page(2), 0);
        ASSERT_TRUE(victim);
        EXPECT_EQ(victim->linearBase, b.insert(page(2), 0)->linearBase);
        if (policy != BankReplacement::Random) {
            EXPECT_EQ(victim->linearBase,
                      policy == BankReplacement::Lru ? 4096 : 0);
        }
    }
}

TEST(X86TlbBank, IndexUsesCandidatePageSize)
{
    for (auto index : {BankIndex::Vpn, BankIndex::Xor}) {
        TlbBankStore bank(4, 1, 1, BankSharing::Fixed, index,
                          BankReplacement::Lru, 1, {12, 21, 22});
        auto e = page(0);
        e.shift = 21;
        bank.insert(e, 0);
        auto second = e;
        second.linearBase = 4ULL << 21;
        EXPECT_EQ(bool(bank.insert(second, 0)), index == BankIndex::Vpn);
        EXPECT_EQ(bool(bank.lookup(e.kind, e.tag, (1 << 21) - 4, 4, 0)),
                  index == BankIndex::Xor);
    }
}

TEST(X86TlbBank, FullContextAndResidency)
{
    TlbBankStore bank(1, 2, 2, BankSharing::Dynamic, BankIndex::Vpn,
                      BankReplacement::Fifo, 9, {12});
    auto e = page(0);
    e.tag = {8, 0x12340020, 0x1100, 0x12345e};
    e.kind = MappingKind::Guest;
    bank.insert(e, 0);
    const auto original = bank.lookup(e.kind, e.tag, 4, 1, 0);
    ASSERT_TRUE(original);
    for (const CombinedTag tag :
         {CombinedTag{9, e.tag.root, e.tag.pcid, e.tag.eptp},
          CombinedTag{8, e.tag.root ^ 32, e.tag.pcid, e.tag.eptp},
          CombinedTag{8, e.tag.root, e.tag.pcid & 4095, e.tag.eptp},
          CombinedTag{8, e.tag.root, e.tag.pcid, e.tag.eptp ^ 64}}) {
        EXPECT_FALSE(bank.lookup(e.kind, tag, 4, 1, 0));
    }
    EXPECT_FALSE(bank.lookup(MappingKind::Combined, e.tag, 4, 1, 0));
    auto other = e;
    ++other.tag.thread;
    bank.insert(other, 1);
    EXPECT_EQ(bank.invalidate(
                  [&](const auto &x) { return x.tag.thread == e.tag.thread; }),
              1);
    EXPECT_TRUE(bank.lookup(other.kind, other.tag, 4, 1, 1));
    bank.insert(e, 0);
    auto replaced = bank.lookup(e.kind, e.tag, 4, 1, 0);
    ASSERT_TRUE(replaced);
    EXPECT_NE(replaced->residency, original->residency);
    bool refreshed = false;
    e.guestDirty = true;
    ASSERT_TRUE(bank.insert(e, 0, &refreshed));
    EXPECT_TRUE(refreshed);
}

TEST(X86TlbBank, RejectInvalidGeometry)
{
    EXPECT_THROW(TlbBankStore(3, 12, 1, BankSharing::Fixed, BankIndex::Vpn,
                              BankReplacement::Lru, 1, {12}),
                 GTestException);
    EXPECT_THROW(TlbBankStore(4, 3, 2, BankSharing::Fixed, BankIndex::Vpn,
                              BankReplacement::Lru, 1, {12}),
                 GTestException);
}

} // anonymous namespace
} // namespace gem5::X86ISA

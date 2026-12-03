"""Money past float max: the coin guard is 10**602, far above ~1.8e308, so any
money path that touches a float raises OverflowError for a rich enough player.
These run the real economy helpers and cog formulas at ~600 digits."""
import random
from unittest import mock

import economy
import splurges
from game_common import format_coins

HUGE = 10**601 + 123_456_789


def test_bet_payout_and_bank_roundtrip_at_600_digits():
    G, U = 9601, 1
    economy.add_coins(G, U, HUGE)
    assert economy.get_coins(G, U) == HUGE + economy.STARTING_COINS
    assert economy.transfer_to_house(G, U, HUGE)["ok"]
    paid = economy.casino_payout(G, U, economy.scale(HUGE, 1.5))
    assert paid > HUGE  # house covered it from the stake it just took
    assert isinstance(paid, int)
    res = economy.bank_deposit(G, U, HUGE)
    assert res["ok"]
    assert economy.bank_balance(G, U) >= HUGE
    assert len(format_coins(economy.get_wealth(G, U))) < 20


def test_drains_at_600_digits():
    G, THIEF, VICTIM = 9602, 1, 2
    economy.add_coins(G, VICTIM, HUGE)
    economy.bank_deposit(G, VICTIM, HUGE)
    raid = economy.bank_raid(G, THIEF, 0.25)
    assert raid["accounts"] == 1 and raid["total"] > 0
    assert economy.bank_balance(G, VICTIM) < HUGE


def test_interest_at_600_digits_is_exact_integer_math():
    grown = economy._grow(HUGE, 0.10, 1.0)
    assert HUGE < grown <= economy.MAX_COINS
    assert economy._grow(economy.MAX_COINS, 0.10, 1.0) == economy.MAX_COINS


def test_cog_formulas_at_600_digits():
    import heist
    import loanshark
    assert heist.bank_heist_cost(HUGE) > 0
    for stage in range(loanshark.FINAL_STAGE + 1):
        assert loanshark.collection_demand(1_000, HUGE, stage) >= 0
    assert economy.scale(HUGE, random.uniform(0.05, 0.15)) < HUGE


def test_splurge_escalation_reaches_the_guard_exactly():
    key = next(iter(splurges.SPLURGES))
    assert splurges.price_for(key, 10**6) == splurges.MAX_PRICE
    with mock.patch.object(splurges, "ESCALATION", 2):
        assert splurges.price_for(key, 3) == splurges.SPLURGES[key]["price"] * 8

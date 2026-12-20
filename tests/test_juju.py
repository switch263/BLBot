"""Loot Dig — pin the escalating payout schedule and the slot cooldown gate.
Imports the cog (which imports discord), so it skips where deps are absent."""
from datetime import date

import pytest

pytest.importorskip("discord")

from juju import (  # noqa: E402
    DIG_CAP_FLOOR,
    DIG_MEDIAN_PCT,
    build_cumulative,
    dig_cap,
    median_player_wealth,
    median_wealth,
    NUM_LOOT,
    NUM_JUJU,
    GRID_SIZE,
    KV_NAMESPACE,
    _slot_key,
)


def test_board_composition():
    assert NUM_JUJU == 1
    assert NUM_LOOT == 15
    assert NUM_JUJU + NUM_LOOT == GRID_SIZE == 16


CAPS = [DIG_CAP_FLOOR, 123_456_789_012_345, 10**40 + 7, 10**600]


@pytest.mark.parametrize("cap", CAPS)
def test_cumulative_full_clear_hits_the_cap_exactly(cap):
    cum = build_cumulative(cap)
    assert cum[0] == 0
    assert cum[NUM_LOOT] == cap
    assert len(cum) == NUM_LOOT + 1
    assert all(type(c) is int for c in cum)


@pytest.mark.parametrize("cap", CAPS)
def test_payouts_are_strictly_increasing_and_escalating(cap):
    cum = build_cumulative(cap)
    incs = [cum[n] - cum[n - 1] for n in range(1, NUM_LOOT + 1)]
    # The bank only ever grows.
    assert all(a < b for a, b in zip(cum, cum[1:]))
    # Each tile pays strictly more than the previous (escalating curve).
    assert all(a < b for a, b in zip(incs, incs[1:]))
    # Early tiny, late huge: first tile under 1% of the cap, last over 10%.
    assert incs[0] * 100 < cap
    assert incs[-1] * 10 > cap


def test_cap_never_drops_below_the_floor():
    assert DIG_CAP_FLOOR == 5_000_000_000
    for wealth in (0, 100, 10**9, DIG_CAP_FLOOR):
        assert dig_cap(wealth) == DIG_CAP_FLOOR


def test_cap_tracks_the_economy_above_the_floor():
    import economy

    assert DIG_MEDIAN_PCT == 0.10
    assert dig_cap(10**15) == 10**14
    assert dig_cap(10**30) == 10**29
    # Monotonic: a richer server never digs for less.
    caps = [dig_cap(10**e) for e in range(0, 700, 7)]
    assert caps == sorted(caps)
    # Hundreds of digits in, an exact int out, never past the coin ceiling.
    assert dig_cap(10**600) == 10**599
    assert dig_cap(10**700) == economy.MAX_COINS


def test_median_is_exact_integer_math():
    assert median_wealth([]) == 0
    assert median_wealth([7]) == 7
    assert median_wealth([5, 1, 9]) == 5
    assert median_wealth([1, 2, 3, 10]) == 2          # (2 + 3) // 2
    huge = 10**600
    assert median_wealth([huge, huge + 3]) == huge + 1
    # One whale does not move it.
    assert median_wealth([10, 20, 30, 10**500]) == 25


def test_median_player_wealth_skips_untouched_wallets_and_the_house():
    import economy

    guild = 880_001
    economy.clear_economy(guild)
    start = economy.STARTING_COINS
    economy.add_coins(guild, 1, 1_000)
    economy.add_coins(guild, 2, 50_000)
    assert economy.bank_deposit(guild, 2, 30_000)["ok"]   # banked coins still count
    economy.add_coins(guild, 3, 10**40)                    # the whale
    for uid in (10, 11, 12, 13, 14):                       # looked up, never played
        economy.get_wallet(guild, uid)
    # A bet fattens the house, which is not a player.
    assert economy.transfer_to_house(guild, 3, 10**39)["ok"]
    assert median_player_wealth(guild) == start + 50_000

    # A player who lost everything is broke, not absent: still counted.
    assert economy.transfer_to_house(guild, 1, start + 1_000)["ok"]
    economy.add_coins(guild, 4, 7_000)
    assert median_player_wealth(guild) == ((start + 7_000) + (start + 50_000)) // 2


def test_perfect_play_banks_about_13_percent_of_the_cap():
    """The inflation estimate beside DIG_ECONOMY_PCT rests on this number."""
    from fractions import Fraction

    cum = build_cumulative(10**30)
    value = Fraction(cum[NUM_LOOT])            # all 15 dug: auto-banked
    for n in range(NUM_LOOT - 1, -1, -1):      # n safe tiles dug so far
        tiles_left = GRID_SIZE - n
        dig = Fraction(tiles_left - 1, tiles_left) * value
        value = max(Fraction(cum[n]), dig)
    assert 0.12 < value / cum[NUM_LOOT] < 0.14


def test_cooldown_gate_predicate(monkeypatch):
    import juju
    import economy

    today = date.today().isoformat()
    store = {}
    monkeypatch.setattr(economy, "kv_get",
                        lambda g, u, ns, k, default=None: store.get((g, u, ns, k), default))
    monkeypatch.setattr(economy, "kv_set",
                        lambda g, u, ns, k, v: store.__setitem__((g, u, ns, k), v))

    cog = juju.LootDig.__new__(juju.LootDig)
    # Fresh slot -> allowed.
    assert cog._cooldown_refusal(1, 2) is None
    # Stamp it -> refused this slot.
    cog._stamp(1, 2)
    assert store[(1, 2, KV_NAMESPACE, _slot_key())] == today
    assert cog._cooldown_refusal(1, 2) is not None

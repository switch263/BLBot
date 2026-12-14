"""Escrow: player-funded pots outside every wallet, bank and house bucket, plus
the versioned state that goes with them. The whole job is money conservation —
nothing leaks, nothing pays twice. Runs against the scratch DB conftest points
at; each test uses its own 970_00x guild."""
import sqlite3
from unittest import mock

import pytest

import economy

NS = "tontine"
BIG = 10**596 + 123_456_789  # x1,000s of it stays ~600 digits and under MAX_COINS


def _rows(guild_id: int, namespaces=(economy.ESCROW_NS, economy.ESCROW_STAKE_NS, NS)):
    with sqlite3.connect(economy.DB_FILE) as conn:
        return conn.execute(
            "SELECT user_id, namespace, key FROM cog_kv WHERE guild_id=? AND namespace IN (%s)"
            % ",".join("?" for _ in namespaces),
            (guild_id, *namespaces),
        ).fetchall()


def _fund(guild_id: int, users, coins: int):
    for uid in users:
        economy.add_coins(guild_id, uid, coins)
    economy.get_house_state(guild_id)  # first touch seeds the reserve — measure after


def _build(payers):
    return {"players": list(payers), "phase": "live"}


def _begin(guild_id, users, amount, *, pot_key="pot1", expect_version=None, min_payers=1):
    return economy.escrow_begin(guild_id, NS, "game1", pot_key, amount, users,
                                expect_version=expect_version, min_payers=min_payers,
                                build_state=_build)


@pytest.mark.parametrize("scale_", [1, BIG], ids=["normal", "600-digit"])
def test_conservation_single_winner(scale_):
    G = 970_001 if scale_ == 1 else 970_011
    A, B = 11, 12
    _fund(G, (A, B), 5_000 * scale_)
    total = economy.get_total_economy(G)
    res = _begin(G, [A, B], 2_000 * scale_)
    assert res["ok"] and res["paid"] == [A, B] and res["pot"] == 4_000 * scale_
    assert economy.escrow_balance(G, "pot1") == 4_000 * scale_
    assert economy.get_total_economy(G) == total
    state = economy.escrow_state_read(G, NS, "game1")
    assert state["version"] == 1 and state["players"] == [A, B]
    out = economy.escrow_settle(G, NS, "game1", "pot1", [(A, 4_000 * scale_)], 0,
                                expect_version=1)
    assert out == {"ok": True, "credited": {A: 4_000 * scale_}, "house": 0}
    assert economy.get_total_economy(G) == total
    assert economy.get_coins(G, A) == economy.STARTING_COINS + 7_000 * scale_
    assert economy.get_coins(G, B) == economy.STARTING_COINS + 3_000 * scale_


@pytest.mark.parametrize("scale_", [1, BIG], ids=["normal", "600-digit"])
def test_conservation_three_way_split_with_rake(scale_):
    G = 970_002 if scale_ == 1 else 970_012
    A, B, C = 21, 22, 23
    _fund(G, (A, B, C), 1_000 * scale_)
    house = economy.get_coins(G, economy.get_house_id())
    total = economy.get_total_economy(G)
    buy_in = 1_000 * scale_ + 1  # pot = 3*buy_in, not divisible by the 3-way split cleanly
    res = _begin(G, [A, B, C], buy_in)
    assert res["ok"]
    pot = res["pot"]
    rake = pot // 20
    share = (pot - rake) // 3
    remainder = pot - rake - 3 * share
    payments = [(A, share + remainder), (B, share), (C, share)]
    out = economy.escrow_settle(G, NS, "game1", "pot1", payments, rake, expect_version=1)
    assert out["ok"] and out["house"] == rake
    assert sum(out["credited"].values()) + rake == pot
    assert economy.get_total_economy(G) == total
    assert economy.get_coins(G, economy.get_house_id()) == house + rake


def test_begin_skips_ineligible_and_rolls_back_when_too_few():
    G = 970_003
    RICH, BROKE, SHARE = 31, 32, 33
    MEM, HOUSE = economy.MEMORIAL_USER_ID, economy.get_house_id()
    _fund(G, (RICH, SHARE, MEM), 10_000)
    economy.get_wallet(G, BROKE)  # STARTING_COINS only
    economy.kv_set(G, SHARE, "splurge", economy.SHARES_KEY, 1)
    users = [RICH, BROKE, SHARE, MEM, HOUSE]
    before = {u: economy.get_coins(G, u) for u in users}
    total = economy.get_total_economy(G)

    res = _begin(G, users, 5_000, min_payers=2)
    assert res["ok"] is False and res["error"] == "too_few"
    assert res["skipped"] == {BROKE: "broke", SHARE: "shareholder",
                              MEM: "memorial", HOUSE: "house"}
    assert {u: economy.get_coins(G, u) for u in users} == before
    assert economy.get_total_economy(G) == total
    assert _rows(G) == []

    # With min_payers=1 the lone eligible player pays; the reasons are the same.
    res = _begin(G, users, 5_000, min_payers=1)
    assert res["ok"] and res["paid"] == [RICH]
    assert res["skipped"] == {BROKE: "broke", SHARE: "shareholder",
                              MEM: "memorial", HOUSE: "house"}
    assert economy.get_coins(G, RICH) == before[RICH] - 5_000


def test_pot_full_moves_nothing():
    G = 970_004
    A, B = 41, 42
    _fund(G, (A, B), economy.MAX_COINS)
    total = economy.get_total_economy(G)
    res = _begin(G, [A, B], 6 * 10**601)
    assert res == {"ok": False, "error": "pot_full"}
    assert economy.get_coins(G, A) == economy.MAX_COINS
    assert economy.get_total_economy(G) == total
    assert _rows(G) == []


def test_stale_versions_change_nothing_and_settle_is_once_only():
    G = 970_005
    A, B = 51, 52
    _fund(G, (A, B), 10_000)
    total = economy.get_total_economy(G)
    # begin against a state that doesn't exist yet
    assert _begin(G, [A, B], 1_000, expect_version=3) == {"ok": False, "error": "stale"}
    assert _rows(G) == [] and economy.get_total_economy(G) == total

    assert _begin(G, [A, B], 1_000)["ok"]
    wallets = (economy.get_coins(G, A), economy.get_coins(G, B))
    # begin again "creating" a state that now exists
    assert _begin(G, [A, B], 1_000) == {"ok": False, "error": "stale"}
    assert (economy.get_coins(G, A), economy.get_coins(G, B)) == wallets
    # state_write with the wrong version
    assert economy.escrow_state_write(G, NS, "game1", expect_version=7,
                                      new_state={"x": 1}) == {"ok": False, "error": "stale"}
    assert economy.escrow_state_read(G, NS, "game1")["version"] == 1
    # state_write with the right version bumps it (stamped by the helper)
    res = economy.escrow_state_write(G, NS, "game1", expect_version=1,
                                     new_state={"phase": "day2", "version": 1})
    assert res == {"ok": True, "version": 2}
    assert economy.escrow_state_read(G, NS, "game1") == {"phase": "day2", "version": 2}
    # settle with a stale version
    assert economy.escrow_settle(G, NS, "game1", "pot1", [(A, 2_000)], 0,
                                 expect_version=1)["error"] == "stale"
    assert economy.escrow_balance(G, "pot1") == 2_000
    # the real settle, then a replay
    assert economy.escrow_settle(G, NS, "game1", "pot1", [(A, 2_000)], 0,
                                 expect_version=2)["ok"]
    a_after = economy.get_coins(G, A)
    replay = economy.escrow_settle(G, NS, "game1", "pot1", [(A, 2_000)], 0,
                                   expect_version=2)
    assert replay["ok"] is False and replay["error"] in ("stale", "no_pot")
    assert economy.get_coins(G, A) == a_after
    assert economy.get_total_economy(G) == total


def test_mismatch_moves_nothing():
    G = 970_006
    A, B = 61, 62
    _fund(G, (A, B), 10_000)
    assert _begin(G, [A, B], 1_000)["ok"]
    total = economy.get_total_economy(G)
    wallets = (economy.get_coins(G, A), economy.get_coins(G, B))
    for payments, house in (([(A, 1_999)], 0), ([(A, 1_000), (B, 1_000)], 1), ([], 0)):
        res = economy.escrow_settle(G, NS, "game1", "pot1", payments, house,
                                    expect_version=1)
        assert res["ok"] is False and res["error"] == "mismatch"
    # negative amounts are refused outright rather than clamped into a match
    assert economy.escrow_settle(G, NS, "game1", "pot1", [(A, 3_000), (B, -1_000)], 0,
                                 expect_version=1)["error"] == "invalid_amount"
    assert (economy.get_coins(G, A), economy.get_coins(G, B)) == wallets
    assert economy.escrow_balance(G, "pot1") == 2_000
    assert economy.get_total_economy(G) == total


def test_settle_clears_rows_and_stakes_count_toward_wealth_while_live():
    G = 970_007
    A, B = 71, 72
    _fund(G, (A, B), 10_000)
    wealth = economy.get_wealth(G, A)
    assert _begin(G, [A, B], 3_000)["ok"]
    assert economy.escrow_stake_total(G, A) == 3_000
    assert economy.get_wealth(G, A) == wealth  # moved wallet -> stake, basis unchanged
    # a second pot stacks into the stake total
    assert economy.escrow_begin(G, NS, "game2", "pot2", 500, [A], expect_version=None,
                                min_payers=1, build_state=_build)["ok"]
    assert economy.escrow_stake_total(G, A) == 3_500
    assert economy.escrow_settle(G, NS, "game1", "pot1", [(B, 6_000)], 0,
                                 expect_version=1)["ok"]
    assert economy.escrow_stake_total(G, A) == 500
    assert economy.escrow_stake_total(G, B) == 0
    assert economy.escrow_balance(G, "pot1") == 0
    assert economy.escrow_state_read(G, NS, "game1") is None
    assert all(key == "pot2" or ns == NS and key == "game2" for _, ns, key in _rows(G))
    assert economy.get_wealth(G, A) == wealth - 3_000


def test_clear_economy_mid_game_leaves_nothing():
    G = 970_008
    A, B = 81, 82
    _fund(G, (A, B), 10_000)
    assert _begin(G, [A, B], 1_000)["ok"]
    assert _rows(G)
    assert not set(economy._CLEAR_ECONOMY_KEEP_NAMESPACES) & {
        economy.ESCROW_NS, economy.ESCROW_STAKE_NS, *economy.ESCROW_STATE_NAMESPACES}
    economy.clear_economy(G)
    assert _rows(G) == []
    res = economy.escrow_settle(G, NS, "game1", "pot1", [(A, 2_000)], 0, expect_version=1)
    assert res["ok"] is False and res["error"] in ("stale", "no_pot")
    assert economy.escrow_stake_total(G, A) == 0


@pytest.mark.parametrize("roll", [0.99, 0.0])  # overflow to the pot / dispersed
def test_payee_at_ceiling_is_trimmed_and_overflow_routed(roll):
    G = 970_009 if roll else 970_019
    A, B, BYSTANDER = 91, 92, 93
    _fund(G, (A, B), 10**601)
    economy.add_coins(G, BYSTANDER, 1_000)
    economy.record_game(G, BYSTANDER, "slots", False)  # a casino player for dispersal
    assert _begin(G, [A, B], 10**601)["ok"]
    economy.add_coins(G, A, economy.MAX_COINS)  # A now sits at the ceiling
    economy.pop_ceiling_events(G)
    total = economy.get_total_economy(G)
    with mock.patch.object(economy.random, "random", return_value=roll):
        out = economy.escrow_settle(G, NS, "game1", "pot1", [(A, 2 * 10**601)], 0,
                                    expect_version=1)
    assert out["ok"] and out["credited"] == {A: 0}
    assert economy.get_coins(G, A) == economy.MAX_COINS
    assert economy.get_total_economy(G) == total
    events = economy.pop_ceiling_events(G)
    assert len(events) == 1 and events[0]["source"] == "escrow"
    assert events[0]["lost"] == 2 * 10**601
    if roll == 0.0:
        assert events[0]["dispersed"]  # some went to the other casino players


def test_state_namespace_guard_and_pot_not_empty():
    G = 970_010
    A = 101
    _fund(G, (A,), 10_000)
    for bad in ("bank", "escrow", "escrow_stake", "splurge"):
        with pytest.raises(ValueError):
            economy.escrow_state_write(G, bad, "k", expect_version=None, new_state={})
        with pytest.raises(ValueError):
            economy.escrow_state_read(G, bad, "k")
        with pytest.raises(ValueError):
            economy.escrow_state_all(bad)
        with pytest.raises(ValueError):
            economy.escrow_begin(G, bad, "k", "p", 1, [A], expect_version=None,
                                 min_payers=1, build_state=_build)
        with pytest.raises(ValueError):
            economy.escrow_settle(G, bad, "k", "p", [], 0, expect_version=1)
    assert _begin(G, [A], 1_000)["ok"]
    res = economy.escrow_state_write(G, NS, "game1", expect_version=1, new_state=None,
                                     pot_key="pot1")
    assert res == {"ok": False, "error": "pot_not_empty"}
    assert economy.escrow_state_read(G, NS, "game1")["version"] == 1
    assert any(g == G and k == "game1" for g, k, _ in economy.escrow_state_all(NS))


def test_build_state_exception_rolls_back():
    G = 970_020
    A = 111
    _fund(G, (A,), 10_000)
    before = economy.get_coins(G, A)

    def boom(_payers):
        raise RuntimeError("engine bug")

    with pytest.raises(RuntimeError):
        economy.escrow_begin(G, NS, "game1", "pot1", 1_000, [A], expect_version=None,
                             min_payers=1, build_state=boom)
    assert economy.get_coins(G, A) == before
    assert _rows(G) == []

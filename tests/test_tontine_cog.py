"""The Tontine cog's money and state path, driven through its module-level
functions with a fake clock and no Discord: a full lifecycle conserves money
and pays exactly once, splits and wipeouts divide exactly, begin charges
nobody when too few can pay, pulse is guild-wide and jail-proof, a late pulse
is dead regardless of sweep timing, downtime grace, an admin wipe mid-game,
the caps, and a 600-digit game. Each test uses its own 980_xxx guild."""
import sqlite3

import pytest

import economy
import tontine_rules as t

pytest.importorskip("discord")

import tontine as cog  # noqa: E402

H = 3600
T0 = 1_000_000.0
A, B, C, D = 11, 22, 33, 44
CH, CH2 = 5001, 5002


@pytest.fixture(autouse=True)
def _no_grace(monkeypatch):
    """The tests sweep at coarse, hand-picked moments rather than every
    SWEEP_INTERVAL, which the grace rule would read as downtime. Widen the
    interval so only the downtime test (which restores it) sees grace."""
    monkeypatch.setattr(t, "SWEEP_INTERVAL", 10**9)


def _fund(G, users, coins):
    for uid in users:
        economy.get_wallet(G, uid)
        economy.add_coins(G, uid, coins)
    economy.get_house_state(G)  # first touch seeds the reserve — measure after


def _rows(G):
    with sqlite3.connect(economy.DB_FILE) as conn:
        return conn.execute(
            "SELECT user_id, namespace, key FROM cog_kv WHERE guild_id=? AND namespace IN (?,?,?)",
            (G, economy.ESCROW_NS, economy.ESCROW_STAKE_NS, cog.NS)).fetchall()


def _sweep(G, now, connected=True):
    out = []
    for gid, key, _ in economy.escrow_state_all(cog.NS):
        if gid == G:
            out += cog.sweep_one(G, key, now, connected)
    return out


def _running(G, users=(A, B, C), buy_in=t.MIN_BUY_IN, ch=CH, now=T0, fund=None):
    _fund(G, users, fund if fund is not None else 10 * buy_in)
    assert cog.start_lobby(G, ch, users[0], buy_in, now).ok
    for u in users[1:]:
        assert cog.join_lobby(G, ch, u, now).ok
    res = cog.begin_game(G, ch, users[0], now)
    assert res.ok, res.text
    assert cog.load_game(G, ch).phase == "running"
    return res


def _texts(notices):
    return [n.text for n in notices]


# ---- 1. lifecycle -------------------------------------------------------------

def test_full_lifecycle_conserves_and_pays_winner_once():
    G = 980_001
    _fund(G, (A, B, C), 10 * t.MIN_BUY_IN)
    total = economy.get_total_economy(G)
    wallets = {u: economy.get_coins(G, u) for u in (A, B, C)}
    house = economy.get_coins(G, economy.get_house_id())

    assert cog.start_lobby(G, CH, A, t.MIN_BUY_IN, T0).ok
    assert cog.join_lobby(G, CH, B, T0 + 1).ok
    assert cog.join_lobby(G, CH, C, T0 + 2).ok
    began = T0 + 10
    assert cog.begin_game(G, CH, A, began).ok
    pot = 3 * t.MIN_BUY_IN
    assert economy.escrow_balance(G, t.pot_key(G, CH)) == pot
    assert economy.get_total_economy(G) == total

    assert "still kicking" in cog.pulse_all(G, B, began + 10 * H).text
    assert "still kicking" in cog.pulse_all(G, C, began + 20 * H).text
    deaths = _sweep(G, began + t.PULSE_WINDOW + 1)          # A never pulsed
    assert any(f"<@{A}>" in s and "☠️" in s for s in _texts(deaths))
    assert cog.load_game(G, CH).players[A].alive is False

    end = _sweep(G, began + 10 * H + t.PULSE_WINDOW + 1)    # B's deadline passes
    assert any("THE TONTINE" in s and f"<@{C}>" in s for s in _texts(end))
    assert cog.load_game(G, CH) is None and _rows(G) == []

    payments, rake = t.payouts(pot, (C,))
    assert payments == [(C, pot - rake)]
    assert economy.get_coins(G, C) == wallets[C] - t.MIN_BUY_IN + pot - rake
    assert economy.get_coins(G, A) == wallets[A] - t.MIN_BUY_IN
    assert economy.get_coins(G, economy.get_house_id()) == house + rake
    assert economy.get_total_economy(G) == total
    for uid, won in ((A, 0), (B, 0), (C, 1)):
        assert economy.get_game_stats(G, uid)["tontine"] == {"plays": 1, "wins": won}

    # Nothing left to settle: another sweep, pulse or a replayed settle is inert.
    assert _sweep(G, began + 100 * H) == []
    assert cog.pulse_all(G, C, began + 100 * H).text.startswith("You're not alive")
    assert economy.get_coins(G, C) == wallets[C] - t.MIN_BUY_IN + pot - rake


def test_settle_game_cannot_pay_twice():
    G = 980_011
    _running(G)
    game = cog.load_game(G, CH)
    t.pulse(game, A, T0 + 1)
    events = t.reap(game, T0 + t.PULSE_WINDOW + 2)  # B and C die together
    cog._save(game)
    first = cog.settle_game(G, game, events)
    assert first["ok"] and first["kind"] == "win"
    again = cog.settle_game(G, game, events)
    assert not again["ok"]
    assert economy.get_game_stats(G, A)["tontine"] == {"plays": 1, "wins": 1}


def test_unsettled_finished_game_is_settled_by_the_next_sweep():
    G = 980_012
    _running(G)
    game = cog.load_game(G, CH)
    t.pulse(game, A, T0 + 1)
    t.reap(game, T0 + t.PULSE_WINDOW + 2)
    cog._save(game)                         # "crash" before settling
    notices = _sweep(G, T0 + t.PULSE_WINDOW + 3)
    assert any(f"<@{A}>" in s for s in _texts(notices))
    assert cog.load_game(G, CH) is None and _rows(G) == []


# ---- 2. split -----------------------------------------------------------------

def test_unanimous_split_pays_evenly_and_revoked_vote_does_not_split():
    G = 980_002
    buy_in = 10_001
    _fund(G, (A, B, C), 10 * buy_in)
    total = economy.get_total_economy(G)
    house = economy.get_coins(G, economy.get_house_id())
    _running(G, buy_in=buy_in, fund=0)
    for u in (B, C):
        cog.pulse_all(G, u, T0 + 10 * H)
    _sweep(G, T0 + t.PULSE_WINDOW + 1)                  # A dies
    now = T0 + 11 * H + t.PULSE_WINDOW // 2
    assert "vote to split" in cog.vote_split(G, CH, B, now).text
    assert "withdraw" in cog.vote_split(G, CH, B, now + 1).text
    r = cog.vote_split(G, CH, C, now + 2)
    assert r.ok and r.notices == []
    game = cog.load_game(G, CH)
    assert game.phase == "running" and not t.is_over(game)

    r = cog.vote_split(G, CH, B, now + 3)
    assert "unanimous" in r.text
    assert any("SPLITS" in s for s in _texts(r.notices))
    pot = 3 * buy_in
    payments, rake_plus_dust = t.payouts(pot, (B, C))
    share = payments[0][1]
    assert pot - pot * t.RAKE_PCT // 100 - 2 * share == 1   # an odd coin of dust
    assert economy.get_coins(G, economy.get_house_id()) == house + rake_plus_dust
    assert economy.get_total_economy(G) == total
    assert cog.load_game(G, CH) is None and _rows(G) == []


# ---- 3. wipeout ---------------------------------------------------------------

def test_wipeout_on_identical_deadlines_pays_the_group():
    G = 980_003
    _fund(G, (A, B, C), 10 * t.MIN_BUY_IN)
    total = economy.get_total_economy(G)
    before = {u: economy.get_coins(G, u) for u in (A, B, C)}
    _running(G, fund=0)
    notices = _sweep(G, T0 + t.PULSE_WINDOW + 1)
    assert any("WIPEOUT" in s for s in _texts(notices))
    pot = 3 * t.MIN_BUY_IN
    payments, _ = t.payouts(pot, (A, B, C))
    for uid, amt in payments:
        assert economy.get_coins(G, uid) == before[uid] - t.MIN_BUY_IN + amt
    assert economy.get_total_economy(G) == total
    assert cog.load_game(G, CH) is None


# ---- 4. too few payers --------------------------------------------------------

def test_begin_with_too_few_payers_charges_nobody_and_dissolves():
    G = 980_004
    _fund(G, (A, B, C), 10 * t.MIN_BUY_IN)
    assert cog.start_lobby(G, CH, A, t.MIN_BUY_IN, T0).ok
    assert cog.join_lobby(G, CH, B, T0).ok
    assert cog.join_lobby(G, CH, C, T0).ok
    assert economy.try_deduct(G, C, economy.get_coins(G, C))   # C goes broke
    before = {u: economy.get_coins(G, u) for u in (A, B, C)}
    total = economy.get_total_economy(G)
    r = cog.begin_game(G, CH, A, T0 + 1)
    assert "never got off the ground" in r.text and f"<@{C}>" in r.text
    assert {u: economy.get_coins(G, u) for u in (A, B, C)} == before
    assert economy.get_total_economy(G) == total
    assert cog.load_game(G, CH) is None and _rows(G) == []


def test_only_creator_begins_and_needs_three_names():
    G = 980_014
    _fund(G, (A, B), 10 * t.MIN_BUY_IN)
    cog.start_lobby(G, CH, A, t.MIN_BUY_IN, T0)
    cog.join_lobby(G, CH, B, T0)
    assert not cog.begin_game(G, CH, B, T0).ok
    r = cog.begin_game(G, CH, A, T0)
    assert not r.ok and cog.load_game(G, CH).phase == "lobby"


def test_lobby_auto_begins_or_dissolves_at_expiry_and_creator_leaving_dissolves():
    G = 980_024
    _fund(G, (A, B, C, D), 10 * t.MIN_BUY_IN)
    cog.start_lobby(G, CH, A, t.MIN_BUY_IN, T0)
    for u in (B, C):
        cog.join_lobby(G, CH, u, T0)
    cog.start_lobby(G, CH2, D, t.MIN_BUY_IN, T0)
    assert _sweep(G, T0 + t.LOBBY_SECONDS - 1) == []
    notices = _sweep(G, T0 + t.LOBBY_SECONDS)
    assert any("SEALED" in s for s in _texts(notices))
    assert any("went cold" in s for s in _texts(notices))
    assert cog.load_game(G, CH).phase == "running"
    assert cog.load_game(G, CH2) is None

    G2 = 980_034
    _fund(G2, (A, B), 10 * t.MIN_BUY_IN)
    cog.start_lobby(G2, CH, A, t.MIN_BUY_IN, T0)
    cog.join_lobby(G2, CH, B, T0)
    assert cog.leave_lobby(G2, CH, B, T0).ok and A in cog.load_game(G2, CH).players
    assert "dissolved" in cog.leave_lobby(G2, CH, A, T0).text
    assert cog.load_game(G2, CH) is None


# ---- 5. guild-wide pulse ------------------------------------------------------

def test_one_pulse_refreshes_every_tontine_and_works_from_jail():
    G = 980_005
    _running(G, ch=CH)
    _fund(G, (D,), 10 * t.MIN_BUY_IN)
    _running(G, users=(B, A, D), ch=CH2, fund=0)
    economy.jail_user(G, A, 10 * H, "test", 100, 0)
    assert economy.jail_message(G, A)
    r = cog.pulse_all(G, A, T0 + 5 * H)
    assert r.ephemeral and f"<#{CH}>" in r.text and f"<#{CH2}>" in r.text
    for ch in (CH, CH2):
        assert cog.load_game(G, ch).players[A].last_pulse == T0 + 5 * H
        assert cog.load_game(G, ch).players[B].last_pulse == T0


# ---- 6. late pulse ------------------------------------------------------------

@pytest.mark.parametrize("sweep_first", [False, True], ids=["no-sweep", "swept"])
def test_late_pulse_is_refused_and_dead_regardless_of_sweeps(sweep_first):
    G = 980_006 if not sweep_first else 980_016
    _running(G)
    for u in (B, C):
        cog.pulse_all(G, u, T0 + 10 * H)
    late = T0 + t.PULSE_WINDOW + 1
    if sweep_first:
        _sweep(G, late)
    r = cog.pulse_all(G, A, late)
    game = cog.load_game(G, CH)
    p = game.players[A]
    assert p.alive is False and p.died_at == T0 + t.PULSE_WINDOW
    assert p.last_pulse == T0
    assert game.players[B].alive and game.players[C].alive
    if sweep_first:
        assert r.text.startswith("You're not alive")
    else:
        assert "too late" in r.text
        assert any(f"<@{A}>" in s for s in _texts(r.notices))


def test_late_pulse_states_match_with_or_without_sweep():
    snaps = []
    for G, sweep_first in ((980_026, False), (980_036, True)):
        _running(G)
        for u in (B, C):
            cog.pulse_all(G, u, T0 + 10 * H)
        if sweep_first:
            _sweep(G, T0 + t.PULSE_WINDOW + 1)
        cog.pulse_all(G, A, T0 + t.PULSE_WINDOW + 1)
        g = cog.load_game(G, CH)
        snaps.append({u: (p.alive, p.died_at, p.last_pulse) for u, p in g.players.items()})
    assert snaps[0] == snaps[1]


# ---- 7. downtime grace --------------------------------------------------------

def test_downtime_grace_extends_deadlines_only_when_connected(monkeypatch):
    G = 980_007
    _running(G)
    for u in (A, B, C):
        cog.pulse_all(G, u, T0 + 20 * H)
    _sweep(G, T0 + 40 * H)                  # last sweep before the outage
    monkeypatch.setattr(t, "SWEEP_INTERVAL", 60)
    back = T0 + 46 * H                      # past every T0+44h deadline

    assert _sweep(G, back, connected=False) == []
    game = cog.load_game(G, CH)
    assert all(p.alive and p.last_pulse == T0 + 20 * H for p in game.players.values())

    _sweep(G, back, connected=True)
    game = cog.load_game(G, CH)
    gap = 6 * H - 60
    for p in game.players.values():
        assert p.alive and p.last_pulse == T0 + 20 * H + gap
    assert game.last_sweep == back


# ---- 8. admin wipe ------------------------------------------------------------

def test_clear_economy_mid_game_then_sweep_is_inert():
    G = 980_008
    _running(G)
    economy.clear_economy(G)
    assert _sweep(G, T0 + 100 * H) == []
    assert cog.load_game(G, CH) is None and _rows(G) == []
    assert all(economy.get_coins(G, u) == economy.STARTING_COINS for u in (A, B, C))


def test_orphaned_state_without_a_pot_is_removed_without_payout():
    G = 980_018
    _running(G)
    with sqlite3.connect(economy.DB_FILE) as conn:
        conn.execute("DELETE FROM cog_kv WHERE guild_id=? AND namespace=?",
                     (G, economy.ESCROW_NS))
    before = {u: economy.get_coins(G, u) for u in (A, B, C)}
    assert _sweep(G, T0 + 100 * H) == []
    assert cog.load_game(G, CH) is None
    assert {u: economy.get_coins(G, u) for u in (A, B, C)} == before


# ---- 9. caps and refusals -----------------------------------------------------

def test_per_user_and_per_guild_caps():
    G = 980_009
    _fund(G, (A, B), 100 * t.MIN_BUY_IN)
    for i in range(t.MAX_ACTIVE_PER_USER):
        assert cog.start_lobby(G, 6000 + i, A, t.MIN_BUY_IN, T0).ok
    assert not cog.start_lobby(G, 6100, A, t.MIN_BUY_IN, T0).ok
    assert cog.start_lobby(G, 6100, B, t.MIN_BUY_IN, T0).ok
    assert not cog.join_lobby(G, 6100, A, T0).ok

    creators = [100 + i for i in range(t.MAX_ACTIVE_PER_GUILD)]
    _fund(G, creators, 10 * t.MIN_BUY_IN)
    n = len(cog.guild_games(G))
    for i, uid in enumerate(creators[: t.MAX_ACTIVE_PER_GUILD - n]):
        assert cog.start_lobby(G, 7000 + i, uid, t.MIN_BUY_IN, T0).ok
    assert len(cog.guild_games(G)) == t.MAX_ACTIVE_PER_GUILD
    r = cog.start_lobby(G, 7999, creators[-1], t.MIN_BUY_IN, T0)
    assert not r.ok and "full" in r.text


def test_min_buy_in_memorial_and_unaffordable_refused():
    G = 980_019
    _fund(G, (A,), 10 * t.MIN_BUY_IN)
    assert not cog.start_lobby(G, CH, A, t.MIN_BUY_IN - 1, T0).ok
    assert not cog.start_lobby(G, CH, A, 1000 * t.MIN_BUY_IN, T0).ok
    M = economy.MEMORIAL_USER_ID
    assert not cog.start_lobby(G, CH, M, t.MIN_BUY_IN, T0).ok
    assert cog.start_lobby(G, CH, A, t.MIN_BUY_IN, T0).ok
    assert not cog.start_lobby(G, CH, A, t.MIN_BUY_IN, T0).ok   # channel taken
    assert not cog.join_lobby(G, CH, M, T0).ok
    assert M not in cog.load_game(G, CH).players


def test_shareholder_is_skipped_at_begin():
    G = 980_029
    _fund(G, (A, B, C, D), 10 * t.MIN_BUY_IN)
    cog.start_lobby(G, CH, A, t.MIN_BUY_IN, T0)
    for u in (B, C, D):
        cog.join_lobby(G, CH, u, T0)
    economy.kv_set(G, D, "splurge", economy.SHARES_KEY, 1)
    d_before = economy.get_coins(G, D)
    r = cog.begin_game(G, CH, A, T0)
    assert r.ok and "shareholder" in r.text
    assert D not in cog.load_game(G, CH).players
    assert economy.get_coins(G, D) == d_before
    assert economy.escrow_balance(G, t.pot_key(G, CH)) == 3 * t.MIN_BUY_IN


# ---- 10. 600 digits -----------------------------------------------------------

def test_600_digit_buy_in_lifecycle_conserves_and_fits_messages():
    G = 980_010
    buy_in = 10**596 + 123_456_789
    users = list(range(200, 200 + t.MAX_PLAYERS))
    _fund(G, users, 3 * buy_in)
    total = economy.get_total_economy(G)
    msgs = []
    r = cog.start_lobby(G, CH, users[0], buy_in, T0)
    assert r.ok
    msgs.append(r.text)
    for u in users[1:]:
        r = cog.join_lobby(G, CH, u, T0)
        assert r.ok
        msgs.append(r.text)
    msgs.append(cog.status_text(G, CH, T0))
    r = cog.begin_game(G, CH, users[0], T0)
    assert r.ok
    msgs.append(r.text)
    assert economy.get_total_economy(G) == total
    msgs.append(cog.status_text(G, CH, T0 + 1))
    winner = users[-1]
    r = cog.pulse_all(G, winner, T0 + H)
    msgs.append(r.text)
    msgs += _texts(_sweep(G, T0 + t.PULSE_WINDOW - H))        # warnings for the rest
    notices = _sweep(G, T0 + t.PULSE_WINDOW + 1)
    msgs += _texts(notices)
    assert any("THE TONTINE" in s for s in _texts(notices))
    assert economy.get_total_economy(G) == total
    pot = t.MAX_PLAYERS * buy_in
    (_, amt), = t.payouts(pot, (winner,))[0]
    assert economy.get_coins(G, winner) == 3 * buy_in + economy.STARTING_COINS - buy_in + amt
    for m in msgs:
        assert len(m) < 2000, m[:200]
        assert "e+" not in m and ".0" not in m.replace("…", "")


def test_warnings_ping_only_their_target():
    G = 980_020
    _running(G)
    cog.pulse_all(G, A, T0 + 10 * H)
    notices = _sweep(G, T0 + t.PULSE_WINDOW - H)
    warned = [n for n in notices if n.ping]
    assert {n.ping for n in warned} == {B, C}
    for n in warned:
        assert f"<@{n.ping}>" in n.text
    assert all(n.ping is None for n in notices if n not in warned)
    assert _sweep(G, T0 + t.PULSE_WINDOW - H + 60) == []      # warned once

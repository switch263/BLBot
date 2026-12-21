"""tontine_rules: death as a pure function of timestamps, terminal outcomes,
downtime grace, exact payouts at ~600 digits, and the lobby rules."""
import copy
import json
import random

import pytest

import tontine_rules as t
from amount import MAX_AMOUNT

H = 3600
T0 = 1_000_000.0
A, B, C, D = 11, 22, 33, 44


def _running(uids=(A, B, C), now=T0, buy_in=t.MIN_BUY_IN):
    g = t.new_lobby(1, 2, uids[0], buy_in, now)
    for u in uids[1:]:
        t.join(g, u, now)
    t.begin(g, uids, now)
    return g


def _kinds(events):
    return [e.kind for e in events]


# ---- (a) a late pulse is refused, death at the deadline -------------------

def test_pulse_on_the_deadline_survives():
    g = _running()
    assert t.pulse(g, A, T0 + t.PULSE_WINDOW) == []
    assert g.players[A].last_pulse == T0 + t.PULSE_WINDOW


def test_late_pulse_is_refused_and_died_at_is_the_deadline():
    g = _running()
    t.pulse(g, B, T0 + 10 * H)
    t.pulse(g, C, T0 + 10 * H)
    with pytest.raises(t.TontineError) as ei:
        t.pulse(g, A, T0 + t.PULSE_WINDOW + 1)
    assert not g.players[A].alive
    assert g.players[A].died_at == T0 + t.PULSE_WINDOW
    assert ei.value.events == [t.Event("death", (A,), T0 + t.PULSE_WINDOW)]
    with pytest.raises(t.TontineError):
        t.pulse(g, A, T0 + t.PULSE_WINDOW + 2)


def test_stranger_and_lobby_pulse_refused():
    g = _running()
    with pytest.raises(t.TontineError):
        t.pulse(g, D, T0 + 1)
    lobby = t.new_lobby(1, 3, A, t.MIN_BUY_IN, T0)
    with pytest.raises(t.TontineError):
        t.pulse(lobby, A, T0 + 1)
    assert t.reap(lobby, T0 + 10 * t.PULSE_WINDOW) == []


# ---- (b) deadline order, and reap frequency doesn't matter ----------------

def test_deaths_happen_in_deadline_order():
    g = _running((A, B, C, D))
    t.pulse(g, C, T0 + 1 * H)
    t.pulse(g, A, T0 + 3 * H)
    t.pulse(g, B, T0 + 2 * H)
    t.pulse(g, D, T0 + 9 * H)
    ev = t.reap(g, T0 + 50 * H)
    deaths = [e for e in ev if e.kind == "death"]
    assert [e.user_ids for e in deaths] == [(C,), (B,), (A,)]
    assert [e.at for e in deaths] == sorted(e.at for e in deaths)
    assert ev[-1] == t.Event("win", (D,), T0 + 27 * H)


def _schedule(rng):
    """Random players + a time-sorted list of (time, uid, action)."""
    n = rng.randint(3, 7)
    uids = list(range(100, 100 + n))
    acts = []
    for u in uids:
        tm = T0
        while True:
            # Coarse 10-minute grid so identical deadlines (group deaths)
            # actually occur; gaps straddle the 24h window.
            tm += rng.randint(6, 170) * 600
            if tm > T0 + 6 * 24 * H:
                break
            kind = rng.choices(["pulse", "yes", "no"], [8, 1, 1])[0]
            acts.append((tm, u, kind))
    acts.sort(key=lambda a: (a[0], a[1]))
    return uids, acts


def _play(uids, acts, end, tick=None):
    g = _running(tuple(uids))
    events = []
    clock = T0

    def sweep_until(limit):
        nonlocal clock
        if tick is None:
            return
        while clock + tick <= limit:
            clock += tick
            events.extend(t.reap(g, clock))

    for tm, u, kind in acts:
        sweep_until(tm)
        try:
            if kind == "pulse":
                events.extend(t.pulse(g, u, tm))
            else:
                events.extend(t.vote(g, u, kind == "yes", tm))
        except t.TontineError as e:
            events.extend(e.events)
    sweep_until(end)
    events.extend(t.reap(g, end))
    return g, events


def test_reap_once_equals_reap_every_minute():
    for seed in range(220):
        rng = random.Random(seed)
        uids, acts = _schedule(rng)
        end = T0 + 7 * 24 * H
        g1, ev1 = _play(uids, acts, end)
        g2, ev2 = _play(uids, acts, end, tick=t.SWEEP_INTERVAL)
        assert ev1 == ev2, seed
        assert g1.to_dict() == g2.to_dict(), seed
        # Deaths are non-decreasing in time; at most one terminal event.
        deaths = [e.at for e in ev1 if e.kind == "death"]
        assert deaths == sorted(deaths), seed
        assert sum(e.kind in t.TERMINAL for e in ev1) <= 1, seed
        for e in ev1:
            if e.kind == "death":
                for u in e.user_ids:
                    assert g1.players[u].died_at == e.at


# ---- (c) win stops reaping; group wipeout ----------------------------------

def test_last_alive_wins_even_if_own_deadline_passed_and_reaping_stops():
    g = _running()
    t.pulse(g, B, T0 + 1 * H)
    t.pulse(g, C, T0 + 2 * H)
    ev = t.reap(g, T0 + 100 * H)       # everyone's deadline is past
    assert _kinds(ev) == ["death", "death", "win"]
    assert ev[-1] == t.Event("win", (C,), T0 + 25 * H)
    assert g.players[C].alive and g.players[C].died_at is None
    assert t.is_over(g)
    assert t.reap(g, T0 + 1000 * H) == []
    assert g.players[C].alive
    assert t.outcome_winners(ev) == ("win", (C,))


def test_identical_deadline_group_that_kills_everyone_is_a_wipeout():
    g = _running((A, B, C, D))
    t.pulse(g, A, T0 + 5 * H)          # A dies first, alone
    for u in (B, C, D):
        t.pulse(g, u, T0 + 6 * H)      # B, C, D share a deadline
    t.pulse(g, A, T0 + 5 * H + 1)
    ev = t.reap(g, T0 + 40 * H)
    assert _kinds(ev) == ["death", "death", "wipeout"]
    assert ev[0].user_ids == (A,)
    assert ev[-1] == t.Event("wipeout", (B, C, D), T0 + 30 * H)
    assert t.living(g) == []
    assert t.outcome_winners(ev) == ("wipeout", (B, C, D))
    with pytest.raises(t.TontineError):
        t.pulse(g, B, T0 + 41 * H)


def test_group_leaving_two_is_not_terminal():
    g = _running((A, B, C, D))
    t.pulse(g, C, T0 + 1 * H)
    t.pulse(g, D, T0 + 1 * H)
    ev = t.reap(g, T0 + 24 * H + 1)
    assert ev == [t.Event("death", (A, B), T0 + 24 * H)]
    assert not t.is_over(g)


# ---- (d) split by vote -----------------------------------------------------

def test_death_leaving_only_voters_is_a_split():
    g = _running((A, B, C, D))
    for u in (A, B, C):
        t.pulse(g, u, T0 + 2 * H)
    assert t.vote(g, A, True, T0 + 3 * H) == []
    assert t.vote(g, B, True, T0 + 3 * H) == []
    assert t.vote(g, C, True, T0 + 3 * H) == []   # D holds out
    ev = t.reap(g, T0 + 24 * H + 1)
    assert ev == [t.Event("death", (D,), T0 + 24 * H),
                  t.Event("split", (A, B, C), T0 + 24 * H)]
    assert t.outcome_winners(ev) == ("split", (A, B, C))
    assert t.reap(g, T0 + 100 * H) == []
    with pytest.raises(t.TontineError):
        t.vote(g, A, False, T0 + 100 * H)


def test_votes_are_revocable_and_last_yes_triggers():
    g = _running()
    t.vote(g, A, True, T0 + 1)
    t.vote(g, B, True, T0 + 2)
    t.vote(g, A, False, T0 + 3)
    assert t.vote(g, C, True, T0 + 4) == []
    assert not t.is_over(g)
    ev = t.vote(g, A, True, T0 + 5)
    assert ev == [t.Event("split", (A, B, C), T0 + 5)]
    assert t.is_over(g)


def test_dead_cannot_vote():
    g = _running((A, B, C, D))
    for u in (B, C, D):
        t.pulse(g, u, T0 + H)
    with pytest.raises(t.TontineError):
        t.vote(g, A, True, T0 + 24 * H + 1)


# ---- (e) downtime grace ----------------------------------------------------

def test_grace_extends_living_only_and_is_idempotent():
    g = _running((A, B, C, D))
    for u in (B, C, D):
        t.pulse(g, u, T0 + H)
    t.reap(g, T0 + 24 * H + 1)          # A dies
    g.last_sweep = T0 + 24 * H + 1
    now = g.last_sweep + 600
    gap = t.apply_grace(g, now, True)
    assert gap == 600 - t.SWEEP_INTERVAL
    assert g.players[B].last_pulse == T0 + H + gap
    assert g.players[A].last_pulse == T0 and not g.players[A].alive
    assert g.last_sweep == now
    assert t.apply_grace(g, now, True) == 0
    assert g.players[B].last_pulse == T0 + H + gap


def test_normal_sweep_cadence_grants_nothing():
    g = _running()
    assert t.apply_grace(g, T0 + t.SWEEP_INTERVAL, True) == 0
    assert t.apply_grace(g, T0 + 2 * t.SWEEP_INTERVAL - 5, True) == 0
    assert g.players[A].last_pulse == T0


def test_disconnected_stretch_is_granted_on_next_connected_call():
    g = _running()
    before = copy.deepcopy(g)
    for k in range(1, 30):
        assert t.apply_grace(g, T0 + k * 60, False) == 0
    assert g == before
    gap = t.apply_grace(g, T0 + 3 * H, True)
    assert gap == 3 * H - t.SWEEP_INTERVAL
    assert all(p.last_pulse == T0 + gap for p in g.players.values())


def test_grace_saves_players_from_an_outage():
    g = _running()
    # Bot down from T0+60 to T0+30h; nobody could pulse.
    now = T0 + 30 * H
    t.apply_grace(g, now, True)
    assert t.reap(g, now) == []
    assert len(t.living(g)) == 3


# ---- (f) payouts conserve exactly -----------------------------------------

def test_payouts_conserve_exactly_at_any_size():
    rng = random.Random(7)
    pots = [0, 1, 2, 99, 100, 101, 10**6 + 3, MAX_AMOUNT]
    pots += [rng.randrange(1, 10**rng.randint(1, 602)) for _ in range(200)]
    for pot in pots:
        for n in range(1, 26):
            winners = tuple(range(1, n + 1))
            pays, house = t.payouts(pot, winners)
            amounts = [a for _, a in pays]
            assert [u for u, _ in pays] == list(winners)
            assert sum(amounts) + house == pot
            assert len(set(amounts)) == 1
            assert house >= pot * t.RAKE_PCT // 100
            assert house - pot * t.RAKE_PCT // 100 < n   # only the remainder
            assert all(isinstance(a, int) for a in amounts + [house])


def test_payouts_rejects_nonsense():
    with pytest.raises(ValueError):
        t.payouts(100, ())
    with pytest.raises(ValueError):
        t.payouts(-1, (A,))


# ---- (g) serialisation -----------------------------------------------------

def test_round_trip_with_600_digit_buy_in():
    big = t.max_buy_in(MAX_AMOUNT)
    assert len(str(big)) >= 600
    g = _running(buy_in=big)
    t.pulse(g, A, T0 + 5 * H)
    t.vote(g, B, True, T0 + 6 * H)
    t.warnings_due(g, T0 + 23 * H)
    g.bump()
    text = json.dumps(g.to_dict())
    back = t.Game.from_dict(json.loads(text))
    assert back == g
    assert back.buy_in == big and isinstance(back.buy_in, int)
    assert list(back.players) == list(g.players)
    assert back.to_dict()["version"] == 1


def test_lobby_round_trip():
    g = t.new_lobby(1, 2, A, t.MIN_BUY_IN, T0)
    t.join(g, B, T0 + 1)
    assert t.Game.from_dict(json.loads(json.dumps(g.to_dict()))) == g


# ---- (h) lobby rules -------------------------------------------------------

def test_buy_in_bounds():
    with pytest.raises(t.TontineError):
        t.new_lobby(1, 2, A, t.MIN_BUY_IN - 1, T0)
    cap = t.max_buy_in(MAX_AMOUNT)
    assert cap == MAX_AMOUNT // t.MAX_PLAYERS
    assert cap * t.MAX_PLAYERS <= MAX_AMOUNT
    t.new_lobby(1, 2, A, cap, T0)
    with pytest.raises(t.TontineError):
        t.new_lobby(1, 2, A, cap + 1, T0)
    with pytest.raises(t.TontineError):
        t.new_lobby(1, 2, A, 10**6, T0, max_coins=10**6 * t.MAX_PLAYERS - 1)
    g = t.new_lobby(1, 2, A, t.MIN_BUY_IN, T0)
    assert list(g.players) == [A] and g.phase == "lobby"


def test_max_coins_mirror_matches_amount_guard():
    assert t.MAX_COINS == MAX_AMOUNT


def test_join_rules():
    g = t.new_lobby(1, 2, 0, t.MIN_BUY_IN, T0)
    with pytest.raises(t.TontineError):
        t.join(g, 0, T0)
    for u in range(1, t.MAX_PLAYERS):
        t.join(g, u, T0)
    assert len(g.players) == t.MAX_PLAYERS
    with pytest.raises(t.TontineError):
        t.join(g, 999, T0)
    g2 = t.new_lobby(1, 3, A, t.MIN_BUY_IN, T0)
    assert not t.lobby_expired(g2, T0 + t.LOBBY_SECONDS - 1)
    assert t.lobby_expired(g2, T0 + t.LOBBY_SECONDS)
    with pytest.raises(t.TontineError):
        t.join(g2, B, T0 + t.LOBBY_SECONDS)


def test_leave_and_creator_dissolves():
    g = t.new_lobby(1, 2, A, t.MIN_BUY_IN, T0)
    t.join(g, B, T0)
    assert t.leave(g, B) is False
    assert list(g.players) == [A]
    with pytest.raises(t.TontineError):
        t.leave(g, B)
    assert t.leave(g, A) is True
    running = _running()
    with pytest.raises(t.TontineError):
        t.leave(running, B)


def test_begin_drops_unpaid_and_refuses_short_table():
    g = t.new_lobby(1, 2, A, t.MIN_BUY_IN, T0)
    for u in (B, C, D):
        t.join(g, u, T0 + u)
    before = copy.deepcopy(g)
    with pytest.raises(t.TontineError):
        t.begin(g, [A, C], T0 + 100)
    assert g == before                  # refused begin changes nothing
    t.begin(g, [D, B, A], T0 + 100)     # paid order doesn't matter
    assert list(g.players) == [A, B, D]  # join order kept, C dropped
    assert g.phase == "running" and g.began_at == T0 + 100
    assert g.last_sweep == T0 + 100
    assert all(p.last_pulse == T0 + 100 and p.alive for p in g.players.values())
    with pytest.raises(t.TontineError):
        t.join(g, C, T0 + 101)
    with pytest.raises(t.TontineError):
        t.begin(g, [A, B, D], T0 + 101)


def test_begin_rejects_payment_from_outsider():
    g = t.new_lobby(1, 2, A, t.MIN_BUY_IN, T0)
    t.join(g, B, T0)
    t.join(g, C, T0)
    with pytest.raises(ValueError):
        t.begin(g, [A, B, C, D], T0)


def test_count_active():
    lobby = t.new_lobby(1, 2, A, t.MIN_BUY_IN, T0)
    live = _running((A, B, C))
    dead = _running((A, B, C, D))
    for u in (B, C, D):
        t.pulse(dead, u, T0 + H)
    t.reap(dead, T0 + 25 * H)
    assert t.count_active([lobby, live, dead], A) == 2
    assert t.count_active([lobby, live, dead], B) == 2
    assert t.count_active([lobby], D) == 0


def test_keys():
    assert t.pot_key(1, 55) == "tontine:55"
    assert t.state_key(55) == "game:55"


# ---- (i) bump --------------------------------------------------------------

def test_bump_returns_old_version():
    g = t.new_lobby(1, 2, A, t.MIN_BUY_IN, T0)
    assert g.bump() == 0
    assert g.bump() == 1
    assert g.version == 2


# ---- (j) warnings ----------------------------------------------------------

def test_warnings_once_per_deadline_and_again_after_pulse():
    g = _running()
    dl = T0 + t.PULSE_WINDOW
    assert t.warnings_due(g, dl - t.WARN_BEFORE - 1) == []
    assert t.warnings_due(g, dl - t.WARN_BEFORE) == [A, B, C]
    assert t.warnings_due(g, dl - 60) == []
    assert g.players[A].warned_for == dl
    t.pulse(g, A, dl - 30)
    assert t.warnings_due(g, dl - 20) == []          # A's new deadline is far
    new_dl = dl - 30 + t.PULSE_WINDOW
    assert t.warnings_due(g, new_dl - H) == [A]
    assert t.warnings_due(g, new_dl - H + 1) == []


def test_no_warning_at_or_past_the_deadline():
    g = _running()
    assert t.warnings_due(g, T0 + t.PULSE_WINDOW) == []
    assert t.warnings_due(g, t.new_lobby(1, 3, A, t.MIN_BUY_IN, T0).created_at) == []


def test_sweep_jitter_does_not_rewarn_or_stretch_the_clock():
    """The live loop never ticks exactly SWEEP_INTERVAL apart. Those few
    milliseconds must not be granted as downtime: they moved every deadline a
    hair each sweep, so `warned_for != dl` held forever and the reminder
    re-fired every minute."""
    g = _running()
    dl = t.deadline(g.players[A])
    now, warned = T0, []
    while now < dl - 120:
        now += t.SWEEP_INTERVAL + 0.004
        t.apply_grace(g, now, True)
        warned += t.warnings_due(g, now)
    assert sorted(warned) == [A, B, C]
    assert t.deadline(g.players[A]) == dl


def test_short_grace_inside_the_warning_window_does_not_rewarn():
    g = _running()
    dl = t.deadline(g.players[A])
    assert t.warnings_due(g, dl - H) == [A, B, C]
    for p in g.players.values():          # a ten-minute outage, forgiven
        p.last_pulse += 600
    assert t.warnings_due(g, dl - H + 660) == []
    for p in g.players.values():          # a long one: the old reminder is stale
        p.last_pulse += t.WARN_BEFORE
    assert t.warnings_due(g, dl + 600) == [A, B, C]

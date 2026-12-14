"""butterfly engine (/timemachine): the exact optimal-play RTP, the policy that
achieves it, rewind semantics, and the table's shape."""
import random
from bisect import bisect_left
from collections import defaultdict
from fractions import Fraction
from functools import lru_cache

import pytest

import butterfly as b
from amount import scale

SIM_GAMES = 300_000   # sd of the optimal final multiplier is ~3.82 -> SE ~0.007
NAIVE_GAMES = 100_000  # naive strategies are ~0.17 RTP; the gap is huge


def _ev(mult) -> b.Event:
    return b.Event("test", Fraction(mult), "?", "test")


def _by_mult(mult) -> b.Event:
    kind = next(k for k in b.EVENTS if k.mult == Fraction(mult))
    return b.Event(kind.key, kind.mult, kind.emoji, kind.lines[0])


# ---- 1. the RTP band, exactly ---------------------------------------------------

def test_optimal_rtp_is_in_the_band():
    assert Fraction(94, 100) <= b.optimal_rtp() <= Fraction(96, 100)


def test_no_rewind_rtp_is_mean_to_the_length():
    assert b.optimal_rtp(rewinds=0) == b.MEAN ** b.LENGTH
    assert b.MEAN == Fraction(sum(k.weight * k.mult for k in b.EVENTS), b.TOTAL_WEIGHT)


def test_rtp_strictly_increases_with_rewinds():
    r0, r1, r2 = (b.optimal_rtp(rewinds=k) for k in range(3))
    assert r0 < r1 < r2
    assert r2 > 2 * r0   # rewinds have to feel powerful


def test_one_rewind_dp_matches_direct_enumeration():
    # Independent recompute of W[1][n] for a short timeline, straight from
    # the definition: enumerate every sequence, no state merging.
    n = 3
    mean = b.MEAN
    total = Fraction(0)
    for seq in _all_sequences(n):
        prob, prod, best, prefix = Fraction(1), Fraction(1), Fraction(0), Fraction(1)
        for i, (mult, w) in enumerate(seq, start=1):
            best = max(best, prefix * mean ** (n - i + 1))
            prefix *= mult
            prob *= Fraction(w, b.TOTAL_WEIGHT)
            prod *= mult
        total += prob * max(prod, best)
    assert b.optimal_rtp(rewinds=1, length=n) == total


def _all_sequences(n):
    if n == 0:
        yield ()
        return
    for rest in _all_sequences(n - 1):
        for pair in b._DISTINCT:
            yield rest + (pair,)


def test_falling_back_before_an_earlier_rewind_never_helps():
    """The DP assumes a second rewind stays inside the suffix the first one
    re-rolled. The real game lets it land earlier. Compute the k=2 game WITH
    that option, exactly, and pin it equal — so optimal_rtp() is the true
    ceiling, not a ceiling on a restricted game."""
    n, T = b.LENGTH, b.TOTAL_WEIGHT
    # After the first rewind (1 left): suffix value with 0 rewinds after is
    # M1 = max(lock, best in-suffix rewind); a fall-back to j earlier is the
    # constant c = prefix_{j-1} * MEAN**(n-j+1). Value = E[max(P*M1, c)].
    tables = {}
    for m in range(1, n + 1):
        dist = defaultdict(int)
        for (p, bv, _, _), c in b._leaves(1, m):
            dist[max(p, bv)] += c
        ys = sorted(dist)
        cnt, mass = [0], [0]
        for y in ys:
            cnt.append(cnt[-1] + dist[y])
            mass.append(mass[-1] + dist[y] * y)
        tables[m] = (ys, cnt, mass)

    def after_first_rewind(prefix, c, m):
        ys, cnt, mass = tables[m]
        floor = max(c, Fraction(0))
        if prefix == 0:
            return floor
        cut = bisect_left(ys, c / prefix) if c > 0 else 0
        return (cnt[cut] * floor + prefix * (mass[-1] - mass[cut])) / T ** m

    states = {(Fraction(1), Fraction(-1), Fraction(-1)): 1}
    for j in range(n):
        m = n - j
        nxt = defaultdict(int)
        for (p, c, best), k in states.items():
            best = max(best, after_first_rewind(p, c, m))
            c2 = max(c, p * b.MEAN ** m)
            for mult, w in b._DISTINCT:
                nxt[(p * mult, c2, best)] += k * w
        states = nxt
    general = Fraction(sum(k * max(p, best) for (p, _, best), k in states.items()), T ** n)
    assert general == b.optimal_rtp(rewinds=2)


# ---- 2. simulating best_move from the outside ---------------------------------

@lru_cache(maxsize=None)
def _cached_move(kinds, rewinds_left):
    return b.best_move([b._KINDS[k] for k in kinds], rewinds_left)[0]


def _play(rng, strategy):
    tl = b.Timeline(rng=rng)
    while tl.rewinds_left:
        pos = strategy(tl)
        if pos is None:
            break
        tl.rewind(pos)
    tl.lock()
    return tl.multiplier


def _simulate(strategy, games, seed):
    rng = random.Random(seed)
    return [_play(rng, strategy) for _ in range(games)]


def _optimal(tl):
    return _cached_move(tuple(e.kind for e in tl.events), tl.rewinds_left)


@pytest.fixture(scope="module")
def optimal_results():
    return _simulate(_optimal, SIM_GAMES, seed=20261214)


def test_simulated_best_move_matches_exact_rtp(optimal_results):
    mean = sum(optimal_results) / len(optimal_results)
    assert abs(mean - b.optimal_rtp()) < Fraction(2, 100)


def test_best_move_beats_naive_strategies(optimal_results):
    optimal = sum(optimal_results) / len(optimal_results)
    never = _simulate(lambda tl: None, NAIVE_GAMES, seed=1)
    restart = _simulate(lambda tl: 1, NAIVE_GAMES, seed=2)
    assert optimal > sum(never) / len(never)
    assert optimal > sum(restart) / len(restart)


def test_simulated_tail_matches_exact_tail(optimal_results):
    hits = sum(1 for x in optimal_results if x >= 10)
    assert abs(Fraction(hits, len(optimal_results)) - b.tail_probability(10)) < Fraction(2, 1000)


# ---- 3. best_move edge cases -------------------------------------------------

def test_dead_timeline_with_rewinds_left_always_rewinds():
    rng = random.Random(5)
    for _ in range(300):
        events = b.roll_timeline(rng)
        death = rng.randrange(b.LENGTH)
        events[death] = _by_mult(0)
        for k in (1, 2):
            pos, worth = b.best_move(events, k)
            assert pos is not None and 1 <= pos <= death + 1
            assert worth > 0


def test_no_rewinds_left_always_locks():
    rng = random.Random(6)
    for _ in range(300):
        events = b.roll_timeline(rng)
        assert b.best_move(events, 0) == (None, b.value(events))


def test_best_move_value_matches_its_own_definition():
    events = [_ev("0.5"), _ev("2"), _ev("0.8"), _ev("1"), _ev("0"), _ev("3")]
    pos, worth = b.best_move(events, 2)
    prefix = b.value(events[:pos - 1])
    assert worth == prefix * b.optimal_rtp(rewinds=1, length=b.LENGTH - pos + 1)
    assert pos <= 5


def test_perfect_timeline_locks():
    events = [_by_mult(5)] * b.LENGTH
    assert b.best_move(events, 2) == (None, Fraction(15625))


def test_best_move_rejects_negative_rewinds():
    with pytest.raises(ValueError):
        b.best_move([_ev(1)] * b.LENGTH, -1)


# ---- 4. rewind semantics -------------------------------------------------------

def test_rewind_keeps_prefix_and_rerolls_suffix():
    tl = b.Timeline(rng=random.Random(9))
    before = list(tl.events)
    old = tl.multiplier
    suffix = tl.rewind(4)
    assert tl.events[:3] == before[:3]
    assert all(a is c for a, c in zip(tl.events[:3], before[:3]))
    assert len(suffix) == b.LENGTH - 3
    assert tl.events[3:] == suffix
    assert len(tl.events) == b.LENGTH
    assert tl.rewinds_left == b.REWINDS - 1
    assert tl.history == [(4, old, tl.multiplier)]


def test_rewind_to_one_is_a_full_reroll():
    tl = b.Timeline(rng=random.Random(10))
    assert len(tl.rewind(1)) == b.LENGTH


def test_rewinds_exhaust_but_do_not_auto_lock():
    tl = b.Timeline(rng=random.Random(11))
    tl.rewind(b.LENGTH)
    tl.rewind(b.LENGTH)
    assert tl.rewinds_left == 0
    assert not tl.locked and not tl.done
    with pytest.raises(ValueError):
        tl.rewind(1)
    tl.lock()
    assert tl.done


@pytest.mark.parametrize("position", [0, b.LENGTH + 1, -1, True, 2.0, "3"])
def test_rewind_rejects_out_of_range(position):
    tl = b.Timeline(rng=random.Random(12))
    before = list(tl.events)
    with pytest.raises(ValueError):
        tl.rewind(position)
    assert tl.events == before and tl.rewinds_left == b.REWINDS


def test_locked_timeline_cannot_rewind():
    tl = b.Timeline(rng=random.Random(13))
    tl.lock()
    with pytest.raises(ValueError):
        tl.rewind(1)
    assert tl.rewinds_left == b.REWINDS


def test_seeded_rng_is_deterministic_and_default_is_os_entropy():
    a = b.Timeline(rng=random.Random(14))
    c = b.Timeline(rng=random.Random(14))
    assert a.events == c.events
    assert isinstance(b.Timeline().rng, random.SystemRandom)
    assert len(b.roll_timeline()) == b.LENGTH


# ---- 5. table shape --------------------------------------------------------------

def test_max_value_and_one_death():
    assert b.MAX_VALUE == 15625
    assert max(k.mult for k in b.EVENTS) ** b.LENGTH == 15625
    assert sum(1 for k in b.EVENTS if k.mult == 0) == 1
    assert any(0 < k.mult < 1 for k in b.EVENTS)


def test_table_shape():
    assert 7 <= len(b.EVENTS) <= 9
    assert len({k.key for k in b.EVENTS}) == len(b.EVENTS)
    for k in b.EVENTS:
        assert isinstance(k.weight, int) and k.weight > 0
        assert isinstance(k.mult, Fraction)
        assert k.emoji


def test_big_coin_tail_is_at_least_one_percent():
    assert b.tail_probability(10) >= Fraction(1, 100)


def test_flavor_lines():
    for k in b.EVENTS:
        assert len(k.lines) >= 4
        for line in k.lines:
            assert line.strip() and len(line) <= 120


def test_roll_event_picks_a_real_line():
    rng = random.Random(15)
    for _ in range(200):
        e = b.roll_event(rng)
        kind = b._KINDS[e.kind]
        assert e.mult == kind.mult and e.emoji == kind.emoji and e.text in kind.lines


# ---- 6. money ----------------------------------------------------------------------

def test_scale_huge_bet_by_a_timeline():
    events = [_by_mult(m) for m in ("1.5", "0.8", "1.2", "5", "0.5", "3")]
    v = b.value(events)
    assert v == Fraction(54, 5)
    paid = scale(10 ** 600, v)
    assert isinstance(paid, int) and paid == 108 * 10 ** 599
    assert scale(10 ** 600, b.value(events[:4] + [_by_mult(0)])) == 0

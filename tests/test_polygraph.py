"""polygraph engine: the house-safety math (perfect-Bayesian accuracy vs the
ladder), the dealing procedure it models, the seal, and the Case state
machine."""
import itertools
import random
from collections import Counter
from fractions import Fraction
from functools import lru_cache
from math import comb

import pytest

import amount
import polygraph as pg

SIM_ROUNDS = 120_000


@pytest.fixture(scope="module")
def dealt():
    rng = random.Random(20261214)
    return [pg.deal(rng) for _ in range(SIM_ROUNDS)]


@lru_cache(maxsize=None)
def _post_sorted(keys):
    return pg.posterior(keys)


def _post(statements):
    """posterior() via a cache keyed on the sorted triple (posterior is
    order-equivariant, so this is exact — and keeps the 100k sims fast)."""
    keys = tuple(sorted(statements))
    by_key = dict(zip(keys, _post_sorted(keys)))
    return tuple(by_key[k] for k in statements)


def _truth(key, trunk):
    return pg.STATEMENTS[key].predicate(trunk)


# ---- (a) the safety property --------------------------------------------------

def test_optimal_accuracy_band():
    p = pg.optimal_accuracy()
    assert isinstance(p, Fraction)
    assert Fraction(50, 100) <= p <= Fraction(68, 100)


def test_ladder_bounds_every_stopping_strategy():
    p = pg.optimal_accuracy()
    assert len(pg.LADDER) == pg.MAX_RUNGS == 10
    for k, mult in enumerate(pg.LADDER, start=1):
        assert isinstance(mult, Fraction)
        assert (mult * 100).denominator == 1, f"rung {k} isn't a 2-decimal value"
        ev = mult * p ** k
        assert Fraction(90, 100) <= ev <= Fraction(96, 100), (k, float(ev))


def test_ladder_strictly_increasing_and_profitable():
    assert pg.LADDER[0] > 1
    assert all(a < b for a, b in zip(pg.LADDER, pg.LADDER[1:]))


def test_optimal_accuracy_matches_independent_ordered_enumeration():
    """Recompute from scratch over ORDERED deals with the 1/6 shuffle made
    explicit — the definition in the ticket, sharing no code with the module
    beyond the statement predicates."""
    keys = list(pg.STATEMENTS)
    joint: dict[tuple, Fraction] = {}
    for trunk in itertools.product(range(1, 7), repeat=3):
        t = pg.Trunk(*trunk)
        true = [k for k in keys if _truth(k, t)]
        false = [k for k in keys if not _truth(k, t)]
        w = Fraction(1, 216 * comb(len(true), 2) * len(false) * 6)
        for a, b in itertools.combinations(true, 2):
            for f in false:
                for order in itertools.permutations((a, b, f)):
                    obs = (order, order.index(f))
                    joint[obs] = joint.get(obs, 0) + w
    assert sum(joint.values()) == 1
    best: dict[tuple, Fraction] = {}
    for (order, lie), w in joint.items():
        best[order] = max(best.get(order, Fraction(0)), w)
    assert sum(best.values()) == pg.optimal_accuracy()
    # and posterior() agrees with the same joint table on a sample of deals
    for order in list(best)[:: max(1, len(best) // 200)]:
        total = sum(joint.get((order, i), 0) for i in range(3))
        assert pg.posterior(order) == tuple(joint.get((order, i), 0) / total
                                            for i in range(3))


# ---- (b) posterior ----------------------------------------------------------------

def test_posterior_sums_to_one(dealt):
    for rnd in dealt[:500]:
        post = pg.posterior(rnd.statements)
        assert sum(post) == 1
        assert all(isinstance(x, Fraction) and 0 <= x <= 1 for x in post)


def test_posterior_matches_monte_carlo_of_the_deal():
    """Simulate the dealing procedure itself (not deal(), so a bug shared by
    deal and posterior can't hide) and compare the lie frequencies of the
    most common observations against posterior, within 4.5 standard errors."""
    rng = random.Random(99)
    keys = list(pg.STATEMENTS)
    truth = {t: [k for k in keys if _truth(k, t)] for t in pg.TRUNKS}
    by_set, lies = Counter(), Counter()
    for _ in range(600_000):
        t = rng.choice(pg.TRUNKS)
        true = truth[t]
        lie = rng.choice([k for k in keys if k not in true])
        s = frozenset(rng.sample(true, 2) + [lie])
        by_set[s] += 1
        lies[(s, lie)] += 1
    for s, n in by_set.most_common(4):
        assert n >= 400
        triple = tuple(sorted(s))
        for k, p in zip(triple, pg.posterior(triple)):
            emp = lies[(s, k)] / n
            se = (float(p) * (1 - float(p)) / n) ** 0.5
            assert abs(emp - float(p)) <= 4.5 * se + 1e-9, (triple, k, emp, float(p))


def test_posterior_rejects_impossible_deals():
    keys = list(pg.STATEMENTS)
    with pytest.raises(ValueError):
        pg.posterior(keys[:2])
    with pytest.raises(ValueError):
        pg.posterior((keys[0], keys[0], keys[1]))
    with pytest.raises(ValueError):
        pg.posterior((keys[0], keys[1], "nope"))


# ---- (c) simulated players ----------------------------------------------------------

def test_argmax_player_hits_optimal_accuracy(dealt):
    hits = 0
    for rnd in dealt:
        post = _post(rnd.statements)
        hits += max(range(3), key=post.__getitem__) == rnd.lie
    assert abs(hits / len(dealt) - float(pg.optimal_accuracy())) < 0.01


def test_blind_guess_is_a_third(dealt):
    rng = random.Random(7)
    hits = sum(rng.randrange(3) == rnd.lie for rnd in dealt)
    assert abs(hits / len(dealt) - 1 / 3) < 0.01


# ---- (d) dealing ----------------------------------------------------------------------

def test_every_deal_has_exactly_one_lie_at_lie(dealt):
    for rnd in dealt[:20_000]:
        assert len(rnd.statements) == 3 and len(set(rnd.statements)) == 3
        assert rnd.lie in (0, 1, 2)
        truths = [_truth(k, rnd.trunk) for k in rnd.statements]
        assert truths.count(False) == 1
        assert truths[rnd.lie] is False


def test_lie_position_is_uniform(dealt):
    c = Counter(r.lie for r in dealt)
    for i in range(3):
        assert abs(c[i] / len(dealt) - 1 / 3) < 0.01


def test_deal_defaults_to_os_entropy():
    assert pg.deal().trunk in pg.TRUNKS


def test_deal_is_reproducible_under_a_seed():
    a = [pg.deal(random.Random(3)) for _ in range(3)]
    b = [pg.deal(random.Random(3)) for _ in range(3)]
    assert a == b


# ---- (e) the statement pool -----------------------------------------------------------

def test_statement_truth_rates_in_band():
    for key, s in pg.STATEMENTS.items():
        rate = Fraction(sum(s.predicate(t) for t in pg.TRUNKS), len(pg.TRUNKS))
        assert Fraction(15, 100) <= rate <= Fraction(85, 100), (key, float(rate))


def test_every_trunk_can_be_dealt():
    for t in pg.TRUNKS:
        n_true = sum(s.predicate(t) for s in pg.STATEMENTS.values())
        assert n_true >= 2 and len(pg.STATEMENTS) - n_true >= 1, t


def test_pool_size_and_trunks():
    assert 20 <= len(pg.STATEMENTS) <= 28
    assert len(pg.TRUNKS) == 216 == len(set(pg.TRUNKS))
    for key, s in pg.STATEMENTS.items():
        assert s.key == key


# ---- (f) the Case state machine ---------------------------------------------------------

def _case(seed=0):
    return pg.Case(rng=random.Random(seed))


def _wrong(rnd):
    return (rnd.lie + 1) % 3


def test_fresh_case():
    c = _case()
    assert (c.phase, c.rung, c.round, c.history) == ("ready", 0, None, [])
    assert c.standing == 0 and c.multiplier == 0 and not c.done


def test_catch_then_cash_out():
    c = _case()
    rnd = c.next_round()
    assert c.phase == "question" and c.round is rnd
    assert c.answer(rnd.lie) is True
    assert (c.phase, c.rung, c.round) == ("ready", 1, None)
    assert c.history == [(rnd, rnd.lie, True)]
    assert c.standing == pg.LADDER[0] and c.multiplier == 0
    assert c.cash_out() == pg.LADDER[0]
    assert c.phase == "cashed" and c.done and c.multiplier == pg.LADDER[0]


def test_wrong_answer_busts():
    c = _case()
    c.next_round()
    c.answer(c.round.lie)
    rnd = c.next_round()
    assert c.standing == pg.LADDER[0]
    assert c.answer(_wrong(rnd)) is False
    assert c.phase == "busted" and c.done
    assert c.multiplier == 0 and c.standing == 0 and c.rung == 1
    assert c.history[-1] == (rnd, _wrong(rnd), False)


def test_forfeit_busts():
    c = _case()
    c.next_round()
    c.answer(c.round.lie)
    rnd = c.next_round()
    c.forfeit()
    assert c.phase == "busted" and c.multiplier == 0 and c.round is None
    assert c.history[-1] == (rnd, None, False)


def test_auto_cash_at_top_rung():
    c = _case()
    for k in range(1, pg.MAX_RUNGS + 1):
        c.next_round()
        assert c.answer(c.round.lie)
        assert c.rung == k
        if k < pg.MAX_RUNGS:
            assert c.phase == "ready" and c.standing == pg.LADDER[k - 1]
    assert c.phase == "cashed" and c.multiplier == pg.LADDER[-1]
    with pytest.raises(ValueError):
        c.next_round()


def test_cash_out_impossible_while_question_open():
    c = _case()
    c.next_round()
    c.answer(c.round.lie)
    c.next_round()
    with pytest.raises(ValueError):
        c.cash_out()
    assert c.phase == "question" and c.rung == 1


@pytest.mark.parametrize("setup,illegal", [
    ("ready0", "answer"), ("ready0", "cash_out"), ("ready0", "forfeit"),
    ("ready1", "answer"), ("ready1", "forfeit"),
    ("question", "next_round"), ("question", "cash_out"),
    ("busted", "next_round"), ("busted", "answer"), ("busted", "cash_out"),
    ("busted", "forfeit"),
    ("cashed", "next_round"), ("cashed", "answer"), ("cashed", "cash_out"),
    ("cashed", "forfeit"),
])
def test_illegal_transitions_raise(setup, illegal):
    c = _case()
    if setup in ("ready1", "busted", "cashed"):
        c.next_round()
        c.answer(c.round.lie)
    if setup == "question":
        c.next_round()
    elif setup == "busted":
        c.next_round()
        c.answer(_wrong(c.round))
    elif setup == "cashed":
        c.cash_out()
    before = (c.phase, c.rung, c.round, list(c.history))
    with pytest.raises(ValueError):
        if illegal == "answer":
            c.answer(0)
        else:
            getattr(c, illegal)()
    assert (c.phase, c.rung, c.round, c.history) == before


@pytest.mark.parametrize("bad", [-1, 3, "0", 1.0, None, True])
def test_answer_rejects_bad_index(bad):
    c = _case()
    c.next_round()
    with pytest.raises(ValueError):
        c.answer(bad)
    assert c.phase == "question"


def test_default_rng_is_system_random():
    assert isinstance(pg.Case().rng, random.SystemRandom)


# ---- (g) the seal -----------------------------------------------------------------

def test_seal_verifies(dealt):
    for rnd in dealt[:200]:
        assert len(rnd.salt) == 16 and int(rnd.salt, 16) >= 0
        assert len(rnd.seal) == 16
        assert rnd.seal == pg.seal_of(rnd.trunk, rnd.salt)
        assert pg.verify(rnd.trunk, rnd.salt, rnd.seal)
        other = pg.Trunk(rnd.trunk.cans % 6 + 1, rnd.trunk.cartons, rnd.trunk.tapes)
        assert not pg.verify(other, rnd.salt, rnd.seal)


def test_seal_format_is_pinned():
    import hashlib
    expect = hashlib.sha256(b"3-1-6:00ff00ff00ff00ff").hexdigest()[:16]
    assert pg.seal_of((3, 1, 6), "00ff00ff00ff00ff") == expect


# ---- (h) texts ---------------------------------------------------------------------

def test_texts_unique_nonempty_short():
    texts = [s.text for s in pg.STATEMENTS.values()]
    assert len(set(texts)) == len(texts)
    for t in texts:
        assert t.strip() and len(t) <= 80, t


# ---- (i) big coins ------------------------------------------------------------------

def test_top_rung_is_big_and_scales_huge_bets():
    assert pg.LADDER[-1] >= 200
    for mult in pg.LADDER:
        paid = amount.scale(10 ** 600, mult)
        assert isinstance(paid, int)
        assert paid == 10 ** 600 * mult.numerator // mult.denominator

"""prophecy engine: the exhaustive house-edge proof, brute-force checks of the
bitmask pricing and the streaming reveal, validation, and the seal."""
import random
from fractions import Fraction
from itertools import combinations, product

import pytest

import prophecy as p
from amount import scale

ALL_FUTURES = list(product((False, True), repeat=p.NIGHTS))
KEYS = list(p.CLAUSES)


def _brute_count(keys):
    """Joint count straight from the predicates — no bitmasks involved."""
    preds = [p.CLAUSES[k].predicate for k in keys]
    return sum(1 for f in ALL_FUTURES if all(pr(f) for pr in preds))


def _legal_combos():
    for r in range(p.MIN_CLAUSES, p.MAX_CLAUSES + 1):
        for combo in combinations(KEYS, r):
            if p.validate(combo) is None:
                yield combo


# ---- (a) the house edge, exhaustively ----------------------------------------

def test_every_legal_prophecy_rtp_within_band():
    legal = 0
    for combo in _legal_combos():
        r = p.rtp(combo)
        assert Fraction(90, 100) <= r <= p.EDGE, (combo, r)
        legal += 1
    assert legal > 1000     # the sweep actually covered something


def test_multiplier_is_edge_over_p_floored_to_cents():
    for combo in _legal_combos():
        m = p.multiplier(combo)
        exact = p.EDGE / p.probability(combo)
        assert isinstance(m, Fraction)
        assert (m * 100).denominator == 1
        assert m <= exact < m + Fraction(1, 100), combo


# ---- (b) pricing agrees with brute force -------------------------------------

def test_single_clause_probability_matches_brute_force():
    for k in KEYS:
        assert p.probability([k]) == Fraction(_brute_count([k]), p.FUTURES), k


def test_sampled_combo_probability_matches_brute_force():
    rng = random.Random(1234)
    for _ in range(300):
        combo = rng.sample(KEYS, rng.randint(1, p.MAX_CLAUSES))
        assert p.probability(combo) == Fraction(_brute_count(combo), p.FUTURES), combo


def test_index_roundtrip():
    for i in range(p.FUTURES):
        assert p.index_of(p.nights_of(i)) == i


# ---- (c) validation ----------------------------------------------------------

def test_validate_rejections():
    assert p.validate([]) is not None
    assert p.validate(KEYS[:p.MAX_CLAUSES + 1]) is not None
    assert p.validate(["not_a_clause"]) is not None
    assert p.validate([None]) is not None
    assert p.validate(["palindrome", "palindrome"]) is not None
    assert p.validate(["nine_plus", "three_or_fewer"]) == \
        "That can't happen. Even the prophet knows it."
    # P == 1/2 is legal; just above it isn't.
    assert p.validate(["first_burns"]) is None
    assert p.probability(["first_burns"]) == p.MAX_PROBABILITY


def test_multiplier_raises_on_illegal():
    for bad in ([], ["nope"], ["palindrome", "palindrome"],
                ["nine_plus", "three_or_fewer"]):
        with pytest.raises(ValueError):
            p.multiplier(bad)


def test_validate_rejects_too_likely(monkeypatch):
    # No shipped clause exceeds 1/2 on its own, so tighten the cap to hit it.
    monkeypatch.setattr(p, "MAX_PROBABILITY", Fraction(1, 4))
    assert "Add a clause" in p.validate(["first_burns"])


# ---- (d) streaming reveal ----------------------------------------------------

def _brute_status(key, prefix):
    pred = p.CLAUSES[key].predicate
    outcomes = {pred(prefix + tail)
                for tail in product((False, True), repeat=p.NIGHTS - len(prefix))}
    if outcomes == {True}:
        return True
    if outcomes == {False}:
        return False
    return None


def test_status_matches_brute_force():
    rng = random.Random(99)
    for _ in range(400):
        key = rng.choice(KEYS)
        n = rng.randint(0, p.NIGHTS)
        prefix = tuple(rng.random() < 0.5 for _ in range(n))
        assert p.status(key, prefix) == _brute_status(key, prefix), (key, prefix)


def test_status_at_full_length_equals_judge():
    rng = random.Random(7)
    for _ in range(200):
        nights = p.nights_of(rng.randrange(p.FUTURES))
        verdicts = p.judge(KEYS, nights)
        for k in KEYS:
            assert p.status(k, nights) is verdicts[k]


def test_fulfilled_is_all_of_judge():
    rng = random.Random(8)
    for _ in range(200):
        nights = p.nights_of(rng.randrange(p.FUTURES))
        combo = rng.sample(KEYS, 3)
        assert p.fulfilled(combo, nights) == all(p.judge(combo, nights).values())


def test_judge_rejects_wrong_length():
    with pytest.raises(ValueError):
        p.judge(KEYS, (True,) * (p.NIGHTS - 1))


# ---- (e) the seal ------------------------------------------------------------

def test_seal_verifies_and_binds_the_future():
    rng = random.Random(42)
    for _ in range(50):
        fut = p.roll(rng)
        assert len(fut.nights) == p.NIGHTS
        assert len(fut.salt) == 16 and len(fut.seal) == 16
        assert fut.verify()
        assert p.seal_of(fut.nights, fut.salt) == fut.seal
        flipped = (not fut.nights[0],) + fut.nights[1:]
        assert p.seal_of(flipped, fut.salt) != fut.seal
        assert not fut._replace(nights=flipped).verify()


def test_roll_default_rng_works():
    assert p.roll().verify()


# ---- (f) payout range --------------------------------------------------------

def test_big_payouts_exist_and_are_bounded():
    mults = [p.multiplier(c) for c in _legal_combos()]
    assert max(mults) >= 1000
    assert max(mults) <= p.EDGE * p.FUTURES


# ---- (g) labels --------------------------------------------------------------

def test_labels_fit_a_discord_select():
    labels = [c.label for c in p.CLAUSES.values()]
    assert len(labels) <= 25
    assert len(set(labels)) == len(labels)
    for k, c in p.CLAUSES.items():
        assert c.key == k
        assert c.label and len(c.label) <= 60
        assert c.emoji


# ---- (h) huge stakes ---------------------------------------------------------

def test_scale_huge_bet_by_multiplier():
    bet = 10 ** 600
    for combo in [("palindrome", "mercy_bookends", "midnight", "late_start"),
                  ("first_burns",), ("doom_majority", "odd_dooms")]:
        m = p.multiplier(combo)
        paid = scale(bet, m)
        assert isinstance(paid, int)
        assert paid == bet * m.numerator // m.denominator

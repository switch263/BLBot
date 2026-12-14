"""mindreader engine: the house-safety math (baseline edge, hunch budget,
tripwire) plus the sealing, profile and context plumbing around it."""
import copy
import random
from fractions import Fraction
from math import comb

import pytest

import mindreader as m

L, R = m.LEFT, m.RIGHT


def _play(profile, presses, hunches=0, seed=0):
    """Play one full reading with a fixed press sequence; returns the Reading."""
    rd = m.Reading(profile, hunches=hunches, rng=random.Random(seed))
    for p in presses:
        rd.answer(p)
    rd.finish()
    return rd


def _train(profile, readings, press=L, hunches=0, seed=1):
    for i in range(readings):
        _play(profile, [press] * m.ROUNDS, hunches=hunches, seed=seed + i)
    return profile


def _always_left_profile():
    return _train(m.Profile(), 20)


# ---- 1. baseline edge --------------------------------------------------------

def test_baseline_rtp_is_a_modest_house_edge():
    assert Fraction(9, 10) < m.rtp() < Fraction(97, 100)


def test_rtp_matches_independent_recompute():
    n = m.ROUNDS
    expected = sum(Fraction(comb(n, k), 2 ** n) * Fraction(str(mult))
                   for k, mult in m.PAYTABLE.items())
    assert m.rtp() == expected


# ---- 2. coin-flipper profits about half the time -----------------------------

def test_profit_at_is_eight():
    assert m.PROFIT_AT == 8


def test_coin_flipper_profits_about_half_the_time():
    n = m.ROUNDS
    p = Fraction(sum(comb(n, k) for k in range(m.PROFIT_AT, n + 1)), 2 ** n)
    assert Fraction(45, 100) < p < Fraction(55, 100)


# ---- 3. paytable shape ---------------------------------------------------------

def test_paytable_strictly_increases_with_slips():
    slips = sorted(m.PAYTABLE)
    mults = [m.PAYTABLE[s] for s in slips]
    assert all(a < b for a, b in zip(mults, mults[1:]))


def test_nothing_pays_below_seven_slips():
    assert all(m.multiplier(k) == 0 for k in range(0, 7))


def test_max_slips_is_the_top_payout_and_keys_in_range():
    assert m.multiplier(15) == max(m.PAYTABLE.values())
    assert all(0 <= k <= m.ROUNDS for k in m.PAYTABLE)


# ---- 4. predictability is punished ----------------------------------------------

def test_predictable_player_gets_less_than_random():
    assert m.rtp(p_slip=Fraction(2, 5)) < m.rtp()


def test_rtp_strictly_increasing_in_p_slip():
    ps = [Fraction(3, 10), Fraction(2, 5), Fraction(1, 2), Fraction(3, 5), Fraction(7, 10)]
    vals = [m.rtp(p_slip=p) for p in ps]
    assert all(a < b for a, b in zip(vals, vals[1:]))


# ---- 5. THE safety property ------------------------------------------------------

@pytest.mark.parametrize("h", range(1, m.MAX_HUNCHES + 1))
def test_head_start_worth_less_than_the_losses_that_unlock_it(h):
    # A perfect cheater with a budget of h gains at most rtp(head_start=h) -
    # rtp() bets in expectation. Unlocking h costs h * CREDIT_PER_HUNCH bets
    # of prior house winnings. Gain strictly below cost means the house's
    # lifetime take against any one player is non-negative in expectation.
    gain = m.rtp(head_start=h) - m.rtp()
    assert gain < h * m.CREDIT_PER_HUNCH


# ---- 6. hunch_budget -------------------------------------------------------------

@pytest.mark.parametrize("take", [0, -1, -10**9])
def test_no_budget_without_house_profit(take):
    assert m.hunch_budget(take, 100) == 0


@pytest.mark.parametrize("bet", [0, -5])
def test_no_budget_for_nonpositive_bet(bet):
    assert m.hunch_budget(10**6, bet) == 0


def test_budget_thresholds_at_half_a_bet():
    bet = 1000
    assert m.hunch_budget(bet // 2 - 1, bet) == 0
    assert m.hunch_budget(bet // 2, bet) == 1
    assert m.hunch_budget(bet, bet) == 2
    assert m.hunch_budget(bet * 3 // 2, bet) == 3


def test_budget_caps_at_max_hunches():
    assert m.hunch_budget(10**12, 10) == m.MAX_HUNCHES


def test_budget_is_stake_proof():
    assert m.hunch_budget(10**6, 10**12) == 0


def test_budget_handles_600_digit_ints():
    assert m.hunch_budget(10**600, 10**599) == 3
    assert m.hunch_budget(10**598, 10**600) == 0


# ---- 7. envelope commitment --------------------------------------------------------

def test_seal_is_idempotent_until_answered():
    rd = m.Reading(_always_left_profile(), hunches=3, rng=random.Random(5))
    a = rd.seal()
    b = rd.seal()
    assert a is b
    assert a == b


def test_seal_verifies_for_guess_and_not_the_other():
    env = m.Reading(m.Profile(), rng=random.Random(5)).seal()
    other = R if env.guess == L else L
    assert m.verify(env.guess, env.salt, env.seal)
    assert not m.verify(other, env.salt, env.seal)


@pytest.mark.parametrize("press", [L, R])
def test_answer_uses_the_sealed_guess(press):
    rd = m.Reading(m.Profile(), rng=random.Random(9))
    env = rd.seal()
    rnd = rd.answer(press)
    assert rnd.envelope == env
    assert rnd.read == (press == env.guess)


def test_new_seal_after_answer_has_new_salt():
    rd = m.Reading(m.Profile(), rng=random.Random(9))
    first = rd.seal()
    rd.answer(L)
    assert rd.seal().salt != first.salt


# ---- 8. no budget -> coin flips only ---------------------------------------------------

def test_zero_hunches_means_every_envelope_is_a_coin_flip():
    profile = _train(m.Profile(), 14)  # 14 * 15 = 210 LEFT presses learned
    assert profile.predict([]) is not None   # she *does* know the habit
    rd = m.Reading(profile, hunches=0, rng=random.Random(3))
    for _ in range(m.ROUNDS):
        assert rd.seal().hunch is None
        rd.answer(L)


# ---- 9. she learns a habit ---------------------------------------------------------------

def test_always_left_player_is_read_almost_every_round():
    profile = _train(m.Profile(), 10, hunches=3)
    rd = m.Reading(profile, hunches=3, rng=random.Random(77))
    for _ in range(m.ROUNDS):
        rd.answer(L)
    assert rd.reads >= 13

    tells = profile.tells()
    assert tells
    assert tells[0].symbol == L


def test_describe_tell_for_every_learned_tell():
    profile = _train(m.Profile(), 10)
    for t in profile.tells(limit=100):
        text = m.describe_tell(t)
        assert isinstance(text, str) and text


@pytest.mark.parametrize("key", ["any", "open", "c2:LR", "o1:Lh", "o1:Rm", "o2:LhRm"])
def test_describe_tell_every_key_kind(key):
    text = m.describe_tell(m.Tell(key, L, 0.8, 20))
    assert isinstance(text, str) and text


# ---- 10. tripwire ----------------------------------------------------------------------------

@pytest.mark.parametrize("h", [1, 2, 3])
def test_tripwire_drops_hunches_after_h_misses(h):
    profile = copy.deepcopy(_always_left_profile())
    rd = m.Reading(profile, hunches=h, rng=random.Random(11))
    coin = random.Random(12)
    hunch_rounds = 0
    for _ in range(m.ROUNDS):
        env = rd.seal()
        if env.hunch is not None:
            hunch_rounds += 1
            press = R if env.guess == L else L   # the oracle dodges
        else:
            press = coin.choice(m.SYMBOLS)
        rd.answer(press)
    assert hunch_rounds == h
    assert rd.hunch_deficit == h
    assert rd.trusting_hunches is False


# ---- 11. simulation agrees with the bound ------------------------------------------------------

def test_oracle_cannot_beat_head_start_ceiling_and_coin_flipper_is_unhurt():
    base = _always_left_profile()
    seeds = random.Random(2024)
    n = 4000
    oracle_total = 0.0
    coin_total = 0.0
    for _ in range(n):
        # oracle
        rd = m.Reading(copy.deepcopy(base), hunches=3,
                       rng=random.Random(seeds.getrandbits(32)))
        flip = random.Random(seeds.getrandbits(32))
        while not rd.done:
            env = rd.seal()
            if env.hunch is not None:
                rd.answer(R if env.guess == L else L)
            else:
                rd.answer(flip.choice(m.SYMBOLS))
        oracle_total += rd.multiplier

        # coin-flip player
        rd = m.Reading(copy.deepcopy(base), hunches=3,
                       rng=random.Random(seeds.getrandbits(32)))
        flip = random.Random(seeds.getrandbits(32))
        while not rd.done:
            rd.answer(flip.choice(m.SYMBOLS))
        coin_total += rd.multiplier

    assert oracle_total / n < float(m.rtp(head_start=3)) + 0.15
    assert abs(coin_total / n - float(m.rtp())) < 0.10


# ---- 12. forfeit / finish -----------------------------------------------------------------------

def test_forfeit_awards_unplayed_rounds_to_her():
    rd = m.Reading(m.Profile(), rng=random.Random(4))
    for p in (L, R, L, R):
        rd.answer(p)
    slips_before = rd.slips
    rd.forfeit()
    assert rd.done
    assert rd.reads == m.ROUNDS - rd.slips
    assert rd.slips == slips_before
    with pytest.raises(RuntimeError):
        rd.seal()


def test_finish_is_idempotent_and_folds_totals():
    profile = m.Profile()
    rd = m.Reading(profile, rng=random.Random(4))
    for p in (L, R, L, R):
        rd.answer(p)
    rd.forfeit()
    rd.finish()
    rd.finish()
    assert profile.games == 1
    assert profile.reads == rd.reads
    assert profile.slips == rd.slips


# ---- 13. profile persistence ---------------------------------------------------------------------

def test_profile_json_round_trip():
    profile = m.Profile()
    rng = random.Random(8)
    for i in range(5):
        _play(profile, [rng.choice(m.SYMBOLS) for _ in range(m.ROUNDS)], seed=i)
    back = m.Profile.from_json(profile.to_json())
    assert back.counts == profile.counts
    assert (back.games, back.reads, back.slips) == (
        profile.games, profile.reads, profile.slips)


@pytest.mark.parametrize("raw", [
    None, "", "not json", "[]",
    '{"counts": {"any": "zz"}}',
    '{"counts": {"any": [1]}}',
])
def test_from_json_garbage_yields_blank_usable_profile(raw):
    p = m.Profile.from_json(raw)
    assert p.games == 0
    assert p.counts == {}
    _play(p, [L] * m.ROUNDS)   # still usable
    assert p.games == 1


def test_profile_json_stays_small_after_many_readings():
    profile = m.Profile()
    rng = random.Random(31)
    for i in range(300):
        bias = rng.random()
        presses = [L if rng.random() < bias else R for _ in range(m.ROUNDS)]
        _play(profile, presses, hunches=rng.randint(0, 3), seed=i)
    assert len(profile.to_json()) < 6000


# ---- 14. count cap --------------------------------------------------------------------------------

def test_counts_never_exceed_cap():
    profile = m.Profile()
    for _ in range(m.COUNT_CAP * 5):
        profile.learn([], L)
    for _ in range(m.COUNT_CAP * 2):
        profile.learn([], R)
    for pair in profile.counts.values():
        assert sum(pair) <= m.COUNT_CAP


# ---- 15. contexts -----------------------------------------------------------------------------------

def test_contexts_empty_history():
    assert m.contexts([]) == ["any", "open"]


def test_contexts_two_round_history():
    got = m.contexts([(L, True), (R, False)])
    assert sorted(got) == sorted(["any", "c1:R", "c2:LR", "o1:Rm", "o2:LhRm"])
    assert len(got) == 5


def test_contexts_order_is_capped():
    rng = random.Random(6)
    history = [(rng.choice(m.SYMBOLS), rng.random() < 0.5) for _ in range(14)]
    cs = [k for k in m.contexts(history) if k.startswith("c")]
    assert cs
    assert max(int(k[1:].split(":")[0]) for k in cs) == m.MAX_ORDER
    assert len(cs) == m.MAX_ORDER


# ---- 16. bad input ------------------------------------------------------------------------------------

def test_answer_rejects_unknown_press():
    rd = m.Reading(m.Profile(), rng=random.Random(1))
    with pytest.raises(ValueError):
        rd.answer("X")

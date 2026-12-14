"""The interrogation engine behind `/interrogate` ("The Interrogation").

Pure module — no Discord, no DB, no economy (same contract as items.py and
mindreader.py), so the whole game can be reasoned about and tested without a
client.

THE GAME. Greasy Dale got pulled over, and something is in his trunk: some
number of 🥫 cans of beans, 🚬 cartons of smokes and 📼 VHS tapes, each an
independent 1..6 — 216 possible trunks (`TRUNKS`). Before every question the
trunk is sealed (`Round.seal`, a sha256 commitment) so nobody can say it was
swapped after the fact. Dale then makes three statements about it. Two are
true. ONE IS A LIE. The player names the lie:

  * caught him — climb a rung of the `LADDER`; then either cash out at that
    rung's multiplier or press on to the next question,
  * wrong — busted, the whole stake is gone,
  * ten catches (`MAX_RUNGS`) — cashed out automatically at the top rung.

There is no paytable roll: the only randomness is the trunk and which
statements Dale picks. Everything else is reasoning. Statements overlap and
contradict ("more cans than tapes" next to "same number of cans as tapes"
gives the lie away), and some are simply long shots, so a sharp player beats
the 1-in-3 blind guess by a mile. But the trunk underdetermines the answer
often enough that even perfect reasoning misses a lot.

WHY THE HOUSE CAN'T BE FARMED. A deduction game is only safe if it's priced
against the BEST possible deducer, not a typical one, and that player is
computable exactly:

  1. The dealing procedure is public (`deal`): uniform trunk, two distinct
     true statements uniformly from those true of it, one false statement
     uniformly from those false of it, uniform shuffle. So for any three
     statements shown, Bayes gives the exact probability each one is the lie
     (`posterior`) — enumerating all 216 trunks, and weighting each by how
     likely it was to produce that exact deal (trunks with many true
     statements are LESS likely to produce any particular pair of them).
  2. Nobody can do better than always naming the most probable lie, so the
     best achievable accuracy on one question is `optimal_accuracy()` = p,
     the sum over every observable deal of its largest joint probability.
     Exact `Fraction` arithmetic, no sampling.
  3. Rounds are independent: a fresh trunk every question, and what earlier
     rounds revealed says nothing about the next one. So the chance of
     surviving k questions is at most p**k under ANY strategy, and the
     ladder is priced so `LADDER[k-1] * p**k` sits in [0.90, 0.96] for every
     k. Any stopping rule's expected return is a weighted average of those
     terms (weights summing to at most 1) — so no strategy returns more
     than 96% of the stake. Tests pin the inequality against the live
     statement pool: edit a statement, shift p, and the suite fails loudly.

⚠️ THE ONE RULE THAT KEEPS (3) TRUE: cashing out is only possible BEFORE the
next round's statements are dealt. If a player could read the three
statements and THEN choose to walk, they would only ever answer the easy
rounds; their accuracy on rounds they play would exceed p and the ladder
bound would be gone. So `Case` deals statements only on `next_round()`, and
the `"question"` phase has exactly two exits: `answer()` or `forfeit()`
(walking out mid-question is a bust). A cog that times out a question must
forfeit; a cog that times out between rounds may cash out — that's a choice
the player could have made anyway.

PROVABLY SEALED. `Round.seal` = first 16 hex of
sha256("<cans>-<cartons>-<tapes>:<salt>") is shown with the statements; the
trunk and salt are revealed after the answer (`verify`). The 64-bit salt is
what stops anyone brute-forcing a mere 216 trunks against the seal.
"""
import hashlib
import itertools
import random
from fractions import Fraction
from functools import lru_cache
from math import comb
from typing import Callable, NamedTuple

DIE = range(1, 7)

# For the cog: how each pile renders, in trunk order.
EVIDENCE = (("cans", "🥫"), ("cartons", "🚬"), ("tapes", "📼"))


class Trunk(NamedTuple):
    cans: int
    cartons: int
    tapes: int


TRUNKS = tuple(Trunk(*t) for t in itertools.product(DIE, repeat=3))


class Statement(NamedTuple):
    key: str
    text: str                           # Dale, first person, <= 80 chars
    predicate: Callable[[Trunk], bool]  # true of a trunk?


def _s(key, text, predicate):
    return key, Statement(key, text, predicate)


# Every statement is true of 15%..85% of trunks and every trunk makes at least
# two true and one false (tests pin both). Edits here move optimal_accuracy();
# the LADDER test will tell you if the prices need to move with it.
STATEMENTS = dict([
    _s("cans_over_tapes", "More cans than tapes, I swear on my truck.",
       lambda x: x.cans > x.tapes),
    _s("smokes_over_cans", "Got more cartons of smokes than cans of beans back there.",
       lambda x: x.cartons > x.cans),
    _s("tapes_over_smokes", "More VHS tapes than smoke cartons. I'm a man of culture.",
       lambda x: x.tapes > x.cartons),
    _s("smokes_over_tapes", "Smokes outnumber the tapes. Priorities, officer.",
       lambda x: x.cartons > x.tapes),
    _s("haul_eleven", "Whole haul's eleven items or better.",
       lambda x: sum(x) >= 11),
    _s("no_sixes", "Not a single six of anything.",
       lambda x: 6 not in x),
    _s("cans_even", "Even number of bean cans. I like 'em in pairs.",
       lambda x: x.cans % 2 == 0),
    _s("tapes_odd", "Odd number of tapes. One's missing its case, don't ask.",
       lambda x: x.tapes % 2 == 1),
    _s("piles_match", "Two of them piles are the same size. Coincidence.",
       lambda x: len(set(x)) < 3),
    _s("cans_four", "At least four cans of beans. A man's gotta eat.",
       lambda x: x.cans >= 4),
    _s("smokes_two", "Two cartons of smokes, tops. I'm cutting back.",
       lambda x: x.cartons <= 2),
    _s("tapes_three", "Three tapes or more. Got weekend plans, officer.",
       lambda x: x.tapes >= 3),
    _s("lonely_one", "One of them piles is a lonely single item.",
       lambda x: 1 in x),
    _s("total_even", "Total count comes out even. I'm tidy like that.",
       lambda x: sum(x) % 2 == 0),
    _s("beans_smokes_six", "Beans and smokes together? Six or fewer, honest.",
       lambda x: x.cans + x.cartons <= 6),
    _s("tapes_biggest", "Tapes are the biggest pile, no ties. Don't judge me.",
       lambda x: x.tapes > x.cans and x.tapes > x.cartons),
    _s("smokes_three_four", "Three or four cartons of smokes. Not five. Never five.",
       lambda x: x.cartons in (3, 4)),
    _s("big_spread", "Biggest pile beats the smallest by three or more.",
       lambda x: max(x) - min(x) >= 3),
    _s("cans_eq_tapes", "Same number of bean cans as tapes. It's a system.",
       lambda x: x.cans == x.tapes),
    _s("smokes_x_tapes", "Cartons times tapes is over twelve. Did the math myself.",
       lambda x: x.cartons * x.tapes > 12),
    _s("seven_tops", "Seven things total, tops. Practically an empty trunk.",
       lambda x: sum(x) <= 7),
    _s("cans_prime", "Bean cans are a prime number. Two, three or five. Look it up.",
       lambda x: x.cans in (2, 3, 5)),
    _s("tapes_extreme", "Either one tape or six tapes. Nothing in between.",
       lambda x: x.tapes in (1, 6)),
    _s("beans_smokes_seven", "Beans plus smokes makes exactly seven. Lucky number.",
       lambda x: x.cans + x.cartons == 7),
])

_KEYS = tuple(STATEMENTS)
_INDEX = {k: i for i, k in enumerate(_KEYS)}

# Precomputed truth table: trunk -> frozenset of statement indices true of it.
_TRUE = {t: frozenset(i for i, k in enumerate(_KEYS) if STATEMENTS[k].predicate(t))
         for t in TRUNKS}


def _deal_weight(trunk: Trunk) -> Fraction:
    """P(trunk) * P(one specific true pair) * P(one specific false statement)
    under `deal`, before the shuffle. Varies by trunk: the more statements a
    trunk makes true, the less likely any particular pair of them is."""
    n_true = len(_TRUE[trunk])
    n_false = len(_KEYS) - n_true
    return Fraction(1, len(TRUNKS) * comb(n_true, 2) * n_false)


_WEIGHT = {t: _deal_weight(t) for t in TRUNKS}

# ---- the ladder ---------------------------------------------------------------

MAX_RUNGS = 10

# LADDER[k-1] = cash-out multiplier after k catches. Priced at roughly
# 0.93 / p**k for p = optimal_accuracy() (~0.5599); the hard constraint (tests pin it)
# is 0.90 <= LADDER[k-1] * p**k <= 0.96 for every k. See the module docstring.
LADDER = tuple(Fraction(s) for s in (
    "1.66", "2.97", "5.30", "9.46", "16.90",
    "30.18", "53.90", "96.27", "171.93", "307.07",
))


# ---- sealing ------------------------------------------------------------------

def seal_of(trunk, salt: str) -> str:
    cans, cartons, tapes = trunk
    return hashlib.sha256(f"{cans}-{cartons}-{tapes}:{salt}".encode()).hexdigest()[:16]


def verify(trunk, salt: str, seal: str) -> bool:
    """True if `seal` really is the commitment to (`trunk`, `salt`)."""
    return seal_of(trunk, salt) == seal


# ---- dealing ------------------------------------------------------------------

class Round(NamedTuple):
    trunk: Trunk
    statements: tuple[str, str, str]    # keys, in display order
    lie: int                            # index into statements, 0..2
    salt: str                           # 16 hex chars, revealed after
    seal: str                           # shown before the answer


def deal(rng=None) -> Round:
    """Deal one question. The procedure IS the probability model `posterior`
    and `optimal_accuracy` enumerate — change one, change the other.
    Defaults to OS entropy: the salt is revealed after every answer, and ~312
    revealed 64-bit outputs of the module Mersenne Twister would let a player
    rebuild its state and predict the next trunk. Tests inject a seeded rng."""
    rng = rng or random.SystemRandom()
    trunk = rng.choice(TRUNKS)
    true_keys = [k for i, k in enumerate(_KEYS) if i in _TRUE[trunk]]
    false_keys = [k for i, k in enumerate(_KEYS) if i not in _TRUE[trunk]]
    shown = rng.sample(true_keys, 2) + [rng.choice(false_keys)]
    order = [0, 1, 2]
    rng.shuffle(order)
    statements = tuple(shown[i] for i in order)
    lie = order.index(2)
    salt = f"{rng.getrandbits(64):016x}"
    return Round(trunk, statements, lie, salt, seal_of(trunk, salt))


# ---- the perfect detective ------------------------------------------------------

def _joint(idx: tuple[int, int, int]) -> list[Fraction]:
    """Unnormalised P(this exact deal, lie at position i) for i = 0..2, up to
    the shuffle's constant 1/6 (the same for every position)."""
    out = [Fraction(0)] * 3
    for t in TRUNKS:
        truth = _TRUE[t]
        false_at = [i for i in range(3) if idx[i] not in truth]
        if len(false_at) == 1:
            out[false_at[0]] += _WEIGHT[t]
    return out


def posterior(statements) -> tuple[Fraction, Fraction, Fraction]:
    """Exact probability each of the three shown statements is the lie, given
    the dealing procedure. Raises ValueError for a deal `deal` can never
    produce (unknown or repeated keys, or no trunk with exactly one of them
    false)."""
    statements = tuple(statements)
    if len(statements) != 3 or len(set(statements)) != 3:
        raise ValueError("need three distinct statements")
    try:
        idx = tuple(_INDEX[k] for k in statements)
    except KeyError as e:
        raise ValueError(f"unknown statement {e.args[0]!r}") from None
    joint = _joint(idx)
    total = sum(joint)
    if total == 0:
        raise ValueError("no trunk can produce that deal")
    return tuple(j / total for j in joint)


@lru_cache(maxsize=None)
def optimal_accuracy() -> Fraction:
    """Exact probability that a perfect Bayesian names the lie: the sum, over
    every observable deal, of its largest joint probability. Ordering doesn't
    change which statement is likeliest, so it sums over unordered triples
    (the six orderings of a triple each carry 1/6 of its weight)."""
    best: dict[frozenset, dict[int, Fraction]] = {}
    for t in TRUNKS:
        truth = _TRUE[t]
        w = _WEIGHT[t]
        falses = [i for i in range(len(_KEYS)) if i not in truth]
        for a, b in itertools.combinations(sorted(truth), 2):
            for f in falses:
                by_lie = best.setdefault(frozenset((a, b, f)), {})
                by_lie[f] = by_lie.get(f, 0) + w
    return sum((max(v.values()) for v in best.values()), Fraction(0))


# ---- one game -------------------------------------------------------------------

READY, QUESTION, BUSTED, CASHED = "ready", "question", "busted", "cashed"


class Case:
    """One interrogation, rung 0 to cash-out or bust.

    Phases:
      "ready"    — no question on the table. At rung 0 this is the pre-game;
                   at rung >= 1 it's between questions, the ONLY time
                   cash_out() is allowed.
      "question" — statements dealt, awaiting an answer. Exactly two exits:
                   answer() or forfeit(). Never cash_out — see the module
                   docstring: cashing out after seeing the statements would
                   let a player answer only the easy ones and break the
                   ladder's bound.
      "busted" / "cashed" — over.

    `history` is a list of (Round, picked_index, correct); a forfeited
    question is recorded with picked_index None. Illegal transitions raise
    ValueError. `rng` is injectable for tests; live games use the OS entropy
    pool so trunks and salts can't be reconstructed."""

    def __init__(self, rng=None):
        self.rng = rng or random.SystemRandom()
        self.phase = READY
        self.rung = 0
        self.round: Round | None = None
        self.history: list[tuple[Round, int | None, bool]] = []

    @property
    def done(self) -> bool:
        return self.phase in (BUSTED, CASHED)

    @property
    def multiplier(self) -> Fraction:
        """The final multiplier on the stake: LADDER[rung-1] once cashed,
        0 when busted (and 0 while the case is still open)."""
        if self.phase == CASHED:
            return LADDER[self.rung - 1]
        return Fraction(0)

    @property
    def standing(self) -> Fraction:
        """The rung currently held — what cashing out pays at the next
        opportunity. 0 at rung 0 or once busted."""
        if self.phase == BUSTED or self.rung == 0:
            return Fraction(0)
        return LADDER[self.rung - 1]

    def _require(self, phase: str, action: str) -> None:
        if self.phase != phase:
            raise ValueError(f"can't {action} while {self.phase}")

    def next_round(self) -> Round:
        self._require(READY, "deal a question")
        self.round = deal(self.rng)
        self.phase = QUESTION
        return self.round

    def answer(self, index: int) -> bool:
        self._require(QUESTION, "answer")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index <= 2:
            raise ValueError("index must be 0, 1 or 2")
        rnd = self.round
        correct = index == rnd.lie
        self.history.append((rnd, index, correct))
        self.round = None
        if not correct:
            self.phase = BUSTED
        else:
            self.rung += 1
            self.phase = CASHED if self.rung >= MAX_RUNGS else READY
        return correct

    def cash_out(self) -> Fraction:
        self._require(READY, "cash out")
        if self.rung < 1:
            raise ValueError("nothing to cash out at rung 0")
        self.phase = CASHED
        return self.multiplier

    def forfeit(self) -> None:
        """Walked out mid-question: busted, same as a wrong answer."""
        self._require(QUESTION, "forfeit")
        self.history.append((self.round, None, False))
        self.round = None
        self.phase = BUSTED

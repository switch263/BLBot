"""The prophecy engine behind `/prophecy` — "Doomsday Prophet".

Pure module — no Discord, no DB, no economy (same contract as items.py,
splurges.py and mindreader.py), so the whole game can be reasoned about and
tested without a client.

THE GAME. The end of the world takes NIGHTS (12) nights, and each night is an
independent fair coin: DOOM 🔥 or MERCY 🌈. That is 4096 possible futures,
all equally likely. Before the player says anything, the future is rolled and
sealed (`roll`). The player then writes their own prophecy by picking 1 to 4
clauses from CLAUSES — "Doom outnumbers mercy", "It reads the same
backwards", "No two dooms in a row" — and stakes coins on ALL of them coming
true. The nights are revealed one by one (`status` says when a clause is
already locked in or already dead), and the prophecy pays `multiplier(keys)`
times the bet if every clause holds.

THE PRICE IS THE EXACT ODDS. There is no paytable to get wrong. Each clause's
satisfying futures are precomputed at import as a 4096-bit int (bit i set iff
future i satisfies it), so a prophecy's joint probability is just

    P = popcount(mask_1 & mask_2 & ...) / 4096

— exact, with every dependency between clauses accounted for, because it is
a count over the whole space and not a product of marginals. Multiplying
marginals is the plausible-looking bug this design exists to rule out:
"Doom outnumbers mercy" and "Nine or more dooms" are far from independent.

WHY THE HOUSE CAN'T BE FARMED.

  1. Every legal prophecy pays EDGE / P floored to the cent, so its return
     to player P * multiplier is <= EDGE (95%) — for every combination, by
     construction, not on average. And since P <= MAX_PROBABILITY (1/2), the
     floor costs at most P * 0.01 <= 0.005, so RTP sits in [94.5%, 95%]:
     the edge is the same whether you play it safe or chase 3000x.
     `tests/test_prophecy.py` checks this exhaustively over every 1..4
     clause combination.
  2. The future is committed BEFORE the clauses are chosen: the seal
     (sha256 of the night string and a 64-bit salt) is shown up front, the
     salt after, so the prophet can't steer the nights toward a losing
     prophecy and the player can check she didn't (`Future.verify`).
     Choosing clauses after the roll gives the player nothing, because the
     roll is hidden; live games draw nights and salt from the OS entropy pool
     so neither can be reconstructed from previously revealed salts.
  3. MAX_PROBABILITY refuses near-certain prophecies — a 99% "win" at 0.95x
     still loses money, but it would let players farm play/win stats cheaply.
     Impossible prophecies (P == 0) are refused too; there is no price for
     them.
"""
import hashlib
import random
from fractions import Fraction
from itertools import groupby
from typing import Callable, NamedTuple

NIGHTS = 12
FUTURES = 1 << NIGHTS           # 4096 equally likely futures
DOOM, MERCY = True, False
GLYPHS = {DOOM: "🔥", MERCY: "🌈"}
LETTERS = {DOOM: "D", MERCY: "M"}

MIN_CLAUSES = 1
MAX_CLAUSES = 4
EDGE = Fraction(95, 100)
MAX_PROBABILITY = Fraction(1, 2)


# ---- futures -----------------------------------------------------------------
#
# Future index i <-> nights: night n (0-based) is bit (NIGHTS - 1 - n) of i,
# i.e. the FIRST night is the MOST significant bit. That ordering makes "every
# future starting with this prefix" a contiguous block of indices, so status()
# can build its prefix mask with one shift.

def nights_of(index: int) -> tuple[bool, ...]:
    return tuple(bool((index >> (NIGHTS - 1 - n)) & 1) for n in range(NIGHTS))


def index_of(nights) -> int:
    i = 0
    for night in nights:
        i = (i << 1) | (1 if night else 0)
    return i


def _check_nights(nights, full: bool = True) -> tuple[bool, ...]:
    nights = tuple(nights)
    if full and len(nights) != NIGHTS:
        raise ValueError(f"a future is exactly {NIGHTS} nights, got {len(nights)}")
    if len(nights) > NIGHTS:
        raise ValueError(f"at most {NIGHTS} nights, got {len(nights)}")
    if not all(isinstance(x, bool) for x in nights):
        raise ValueError("nights are bools: True = doom, False = mercy")
    return nights


def bits_of(nights) -> str:
    """The 12-char D/M string the seal commits to."""
    return "".join(LETTERS[x] for x in _check_nights(nights))


def render_nights(nights) -> str:
    """Emoji strip for a full future or a revealed prefix."""
    return "".join(GLYPHS[x] for x in _check_nights(nights, full=False))


# ---- clause helpers ----------------------------------------------------------

def _dooms(n) -> int:
    return sum(n)


def _longest_run(n, value: bool) -> int:
    return max((len(list(g)) for v, g in groupby(n) if v == value), default=0)


def _flips(n) -> int:
    return sum(a != b for a, b in zip(n, n[1:]))


def _doom_blocks(n) -> int:
    return sum(1 for v, _ in groupby(n) if v)


class Clause(NamedTuple):
    key: str
    emoji: str
    label: str                                   # <= 60 chars, select-option safe
    predicate: Callable[[tuple[bool, ...]], bool]


_CLAUSE_LIST = [
    Clause("first_burns", "🌅", "The first night burns",
           lambda n: n[0]),
    Clause("last_mercy", "🕊️", "The last night is spared",
           lambda n: not n[-1]),
    Clause("mirror_ends", "🪞", "The last night mirrors the first",
           lambda n: n[0] == n[-1]),
    Clause("odd_dooms", "🎲", "Doom strikes an odd number of times",
           lambda n: _dooms(n) % 2 == 1),
    Clause("doom_majority", "☠️", "Doom outnumbers mercy",
           lambda n: _dooms(n) > NIGHTS // 2),
    Clause("back_half_hotter", "📈", "The back six burn hotter than the front six",
           lambda n: _dooms(n[6:]) > _dooms(n[:6])),
    Clause("mercy_streak4", "🌈", "Mercy holds a four-night streak",
           lambda n: _longest_run(n, MERCY) >= 4),
    Clause("midnight", "🕛", "Both midnight nights (6 and 7) burn",
           lambda n: n[5] and n[6]),
    Clause("even_split", "⚖️", "Exactly six of each",
           lambda n: _dooms(n) == NIGHTS // 2),
    Clause("doom_run4", "🔥", "Four dooms in a row, at least",
           lambda n: _longest_run(n, DOOM) >= 4),
    Clause("late_start", "😴", "Doom sleeps in: the first four nights are mercy",
           lambda n: not any(n[:4])),
    Clause("every_third", "⏰", "Doom on every third night, like clockwork",
           lambda n: n[2] and n[5] and n[8] and n[11]),
    Clause("halfway_flip", "🔄", "Doom leads at the halfway mark, mercy wins the war",
           lambda n: _dooms(n[:6]) > 3 and _dooms(n) < NIGHTS // 2),
    Clause("no_double_doom", "🧯", "No two dooms in a row",
           lambda n: not any(a and b for a, b in zip(n, n[1:]))),
    Clause("nine_plus", "🌋", "Nine or more dooms. Everybody dies",
           lambda n: _dooms(n) >= 9),
    Clause("three_or_fewer", "🛌", "Three dooms or fewer. The world shrugs",
           lambda n: _dooms(n) <= 3),
    Clause("flip_flop", "🤡", "The sky changes its mind 9+ times",
           lambda n: _flips(n) >= 9),
    Clause("one_bender", "🍺", "Doom comes in one single unbroken bender",
           lambda n: _doom_blocks(n) == 1),
    Clause("doom_run6", "💀", "Six dooms in a row. Absolute carnage",
           lambda n: _longest_run(n, DOOM) >= 6),
    Clause("palindrome", "🔁", "It reads the same backwards",
           lambda n: n == n[::-1]),
    Clause("mercy_bookends", "📚", "Three nights of mercy at each end",
           lambda n: not any(n[:3]) and not any(n[-3:])),
]

CLAUSES: dict[str, Clause] = {c.key: c for c in _CLAUSE_LIST}


def _build_mask(predicate) -> int:
    mask = 0
    for i in range(FUTURES):
        if predicate(nights_of(i)):
            mask |= 1 << i
    return mask


MASKS: dict[str, int] = {k: _build_mask(c.predicate) for k, c in CLAUSES.items()}
_ALL = (1 << FUTURES) - 1


# ---- pricing -----------------------------------------------------------------

def _joint_count(keys) -> int:
    mask = _ALL
    for k in keys:
        mask &= MASKS[k]
    return mask.bit_count()


def probability(keys) -> Fraction:
    """Exact joint probability that every clause in `keys` comes true."""
    keys = list(keys)
    for k in keys:
        if k not in CLAUSES:
            raise ValueError(f"unknown clause {k!r}")
    return Fraction(_joint_count(keys), FUTURES)


def validate(keys) -> str | None:
    """Player-facing refusal for an illegal prophecy, or None if it's legal."""
    keys = list(keys)
    if len(keys) < MIN_CLAUSES:
        return f"A prophecy needs at least {MIN_CLAUSES} clause."
    if len(keys) > MAX_CLAUSES:
        return f"Too many clauses. The prophet stops listening after {MAX_CLAUSES}."
    for k in keys:
        if not isinstance(k, str) or k not in CLAUSES:
            return "The prophet doesn't know that clause."
    if len(set(keys)) != len(keys):
        return "You said the same thing twice. Saying it louder doesn't make it truer."
    p = probability(keys)
    if p == 0:
        return "That can't happen. Even the prophet knows it."
    if p > MAX_PROBABILITY:
        return "Too safe — any drunk could call that. Add a clause."
    return None


def multiplier(keys) -> Fraction:
    """EDGE / P floored to 2 decimal places, so always <= EDGE / P.
    Raises ValueError for an illegal prophecy."""
    error = validate(keys)
    if error:
        raise ValueError(error)
    count = _joint_count(keys)
    # EDGE / P * 100 = EDGE * 100 * FUTURES / count, floored exactly in ints.
    hundredths = (EDGE * 100 * FUTURES) // count
    return Fraction(hundredths, 100)


def rtp(keys) -> Fraction:
    """Expected return per coin staked on this prophecy (always <= EDGE)."""
    return probability(keys) * multiplier(keys)


# ---- judging -----------------------------------------------------------------

def judge(keys, nights) -> dict[str, bool]:
    """Clause key -> did it come true, for a full future."""
    nights = _check_nights(nights)
    return {k: bool(CLAUSES[k].predicate(nights)) for k in keys}


def fulfilled(keys, nights) -> bool:
    return all(judge(keys, nights).values())


def status(key: str, prefix) -> bool | None:
    """For the streaming reveal: given the first len(prefix) nights, True if
    the clause is already guaranteed, False if it's already dead, None if the
    remaining nights still decide it."""
    prefix = _check_nights(prefix, full=False)
    free = NIGHTS - len(prefix)
    start = index_of(prefix) << free
    window = ((1 << (1 << free)) - 1) << start   # every future with this prefix
    hit = MASKS[key] & window
    if hit == 0:
        return False
    if hit == window:
        return True
    return None


# ---- the sealed future -------------------------------------------------------

def seal_of(nights, salt: str) -> str:
    return hashlib.sha256(f"{bits_of(nights)}:{salt}".encode()).hexdigest()[:16]


class Future(NamedTuple):
    nights: tuple[bool, ...]
    salt: str               # revealed AFTER the prophecy is judged
    seal: str               # shown BEFORE the player picks clauses

    def verify(self) -> bool:
        """True if `seal` really is the commitment to (`nights`, `salt`)."""
        return seal_of(self.nights, self.salt) == self.seal


def roll(rng=None) -> Future:
    """Roll and seal a future. `rng` is injectable for tests; live games use
    the OS entropy pool so revealed salts never leak generator state."""
    rng = rng or random.SystemRandom()
    nights = nights_of(rng.getrandbits(NIGHTS))
    salt = f"{rng.getrandbits(64):016x}"
    return Future(nights, salt, seal_of(nights, salt))

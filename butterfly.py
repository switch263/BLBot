"""The engine behind `/timemachine` — Florida Man's Time Machine.

Pure module — no Discord, no DB, no economy (same contract as items.py and
mindreader.py), so the whole game can be reasoned about and tested without a
client.

THE GAME. A Florida man has stolen a time machine, and the player has bet on
his next six adventures. The whole TIMELINE is dealt face-up at once: LENGTH
events, each a multiplier from the EVENTS table (a lottery scratcher, a
hurricane, a gator that ends him). The timeline pays the PRODUCT of its
multipliers, so one death anywhere wipes it out and a run of ×5s is worth
15,625×.

Then he gets REWINDS trips back in time. A rewind to position i keeps every
event before i and re-rolls event i AND EVERYTHING AFTER IT — the butterfly
effect. Rewinding to 1 is a whole new timeline. A dead timeline can be rewound
to at or before the death; that is what the machine is for. When the player
is happy (or out of rewinds) they lock the timeline and it pays.

WHY THE HOUSE CAN'T BE FARMED. Unlike a slot machine, this game has real
decisions and the player sees everything — so the house edge cannot be "the
RNG says so"; it has to survive the best possible play. It does, provably:

  * The future is the only hidden thing, and it is i.i.d. from a fixed table,
    so the best a player can ever do is an exact expectation. A rewind to i
    with k rewinds left keeps prefix product P and draws a fresh suffix of
    length n = LENGTH - i + 1, which is worth P * W[k-1][n] under optimal
    play from there, where

      W[0][n] = MEAN ** n
      W[k][n] = E_seq[ max(prod(seq),
                           max over i of prod(seq[:i-1]) * W[k-1][n-i+1]) ]

    — lock now, or take the best rewind. `_w` computes this EXACTLY in
    Fractions by enumerating every sequence (merged on the state that
    matters), so `optimal_rtp()` is not an estimate: it is the ceiling on
    what any strategy, any amount of cleverness, any bot, can get back.
  * Rewinding later to a position BEFORE an earlier rewind ("fall back")
    is a move the recurrence above doesn't model. It is never better for
    this table — a test computes the general k=2 game with fall-backs and
    pins it equal to `optimal_rtp()` — because a prefix you chose to keep
    once is one you'd keep again.
  * The tuned table puts that ceiling at ~95.25%. Perfect play loses ~5% per
    bet in expectation, forever. Anything less than perfect loses more: a
    player who never rewinds gets ~17.5%.

`best_move()` is the perfect time traveller: the optimal rewind (or lock) for
any timeline, and what playing perfectly from there is worth. The cog shows
it after the game; the tests simulate it to check the DP from the outside.

RANDOMNESS IS OS ENTROPY. The player sees every rolled event before choosing
a rewind, so a predictable generator (the module-level Mersenne Twister can
be reconstructed from its outputs) would let them preview a re-roll before
paying for it. Every roller defaults to `random.SystemRandom()`; tests inject
a seeded `random.Random`.

All multipliers are Fractions built from decimal strings, and every number
here is exact. The cog applies a result with `amount.scale(bet, value)`.
"""
import random
from bisect import bisect_left
from collections import defaultdict
from fractions import Fraction
from functools import lru_cache
from typing import NamedTuple

LENGTH = 6
REWINDS = 2


class Kind(NamedTuple):
    key: str
    weight: int
    mult: Fraction
    emoji: str
    lines: tuple[str, ...]


class Event(NamedTuple):
    """One rolled event in a timeline: its kind, multiplier and flavor line."""
    kind: str
    mult: Fraction
    emoji: str
    text: str


def _kind(key, weight, mult, emoji, *lines) -> Kind:
    return Kind(key, weight, Fraction(mult), emoji, tuple(lines))


# Tuned (exact, see tests): optimal RTP with 0/1/2 rewinds = ~17.5% / ~50.3% /
# ~95.25%, and perfect play ends at 10x or better ~1.42% of the time.
# Retune these and tests/test_butterfly.py must still pass: the RTP band,
# the >=10x tail, and the no-fall-back proof all depend on the table.
EVENTS: tuple[Kind, ...] = (
    _kind("gator", 30, "0", "💀",
          "Tried to ride a gator into the Jurassic. The gator won. You die in this timeline.",
          "Microwaved a lithium battery to 'charge the flux thing'. You die in this timeline.",
          "Challenged a 1987 cop to a fistfight over a lawn flamingo. You die in this timeline.",
          "Licked a cane toad for directions. You die in this timeline."),
    _kind("busted", 25, "0.5", "🚔",
          "Arrested in 1952 for wearing jorts in public. Half the stash went to bail.",
          "Tried to pay for gas with a 2031 dollar. Counterfeiting charge.",
          "Booked for public indecency in four separate decades.",
          "Pulled over doing 88 in a Dollar General parking lot."),
    _kind("hurricane", 20, "0.8", "🌀",
          "Parked the time machine on the beach during a Cat 4. Hosed.",
          "Got rolled by a manatee and lost a flip-flop full of cash.",
          "Sunburned so bad the pawn shop paid him less for his own skin.",
          "Spent the afternoon fighting a pelican over a hot dog. Lost the dog."),
    _kind("swamp", 15, "1", "🐊",
          "Wrestled a gator to a draw. Nobody learned anything.",
          "Went back to 1999 and just ate at Waffle House. Fair enough.",
          "Shot fireworks at the moon. The moon did not care.",
          "Stood in a Publix for six hours. Time machine needed a nap."),
    _kind("scratcher", 10, "1.2", "🎟️",
          "Bought tomorrow's scratcher yesterday. Won twenty bucks, felt like a god.",
          "Sold a Furby to a 1970s pawn shop as alien tech.",
          "Found a wallet in a swamp. Kept the wallet, released the swamp.",
          "Hustled a retiree at shuffleboard using future knowledge of shuffleboard."),
    _kind("yacht", 6, "1.5", "🛥️",
          "Stole a yacht, sold the yacht, stole it back.",
          "Bet on the 1972 Dolphins. Bookie is still crying about it.",
          "Flipped a stolen jet ski to a guy who flips stolen jet skis.",
          "Shorted a mullet salon right before 1992."),
    _kind("crypto", 3, "2", "🪙",
          "Bought Bitcoin in 2010 with a pizza coupon. Diamond hands, meth brain.",
          "Patented the Snuggie in 1981 and drank the royalties.",
          "Invented the airboat a decade early. Deafened a county, banked the cash.",
          "Mined crypto on a gas station hot dog roller. Somehow it worked."),
    _kind("dino", 3, "3", "🦖",
          "Sold a live velociraptor to a roadside zoo. Cash only, no questions.",
          "Smuggled dinosaur eggs back to a Miami nightclub. Bottle service forever.",
          "Taught a T. rex to bite tourists for tips. Split the tips 90/10.",
          "Charged admission to watch him fistfight a pterodactyl."),
    _kind("spain", 1, "5", "🏝️",
          "Bought Florida from Spain for a six-pack of Natty Light. Absolute legend.",
          "Founded Miami in 1820 and kept the deed in his cargo shorts.",
          "Invented air conditioning, then charged the whole state rent for it.",
          "Became king of a sandbar, then the sandbar became Palm Beach."),
)

TOTAL_WEIGHT = sum(k.weight for k in EVENTS)
MEAN = sum(k.weight * k.mult for k in EVENTS) / TOTAL_WEIGHT
MAX_VALUE = max(k.mult for k in EVENTS) ** LENGTH

_KINDS = {k.key: k for k in EVENTS}
_WEIGHTS = [k.weight for k in EVENTS]
_DISTINCT = tuple((k.mult, k.weight) for k in EVENTS)


def roll_event(rng=None) -> Event:
    """One fresh event from the table, with a flavor line picked for it."""
    rng = rng or random.SystemRandom()
    kind = rng.choices(EVENTS, weights=_WEIGHTS)[0]
    return Event(kind.key, kind.mult, kind.emoji, rng.choice(kind.lines))


def roll_timeline(rng=None, length: int = LENGTH) -> list[Event]:
    rng = rng or random.SystemRandom()
    return [roll_event(rng) for _ in range(length)]


def value(events) -> Fraction:
    """The timeline's multiplier: the product of its events (0 if any died)."""
    total = Fraction(1)
    for e in events:
        total *= e.mult
    return total


class Timeline:
    """One game. Rewinds re-roll a suffix; `lock()` ends it. Not auto-locked
    when rewinds run out — the cog locks explicitly."""

    def __init__(self, rng=None, rewinds: int = REWINDS, events=None):
        self.rng = rng or random.SystemRandom()
        self.events: list[Event] = list(events) if events is not None else roll_timeline(rng)
        self.rewinds_left = rewinds
        self.locked = False
        self.history: list[tuple[int, Fraction, Fraction]] = []

    @property
    def multiplier(self) -> Fraction:
        return value(self.events)

    @property
    def done(self) -> bool:
        return self.locked

    def rewind(self, position: int) -> list[Event]:
        """Keep events before `position` (1-indexed), re-roll it and everything
        after. Returns the new suffix."""
        if self.locked:
            raise ValueError("timeline is locked")
        if self.rewinds_left <= 0:
            raise ValueError("no rewinds left")
        if (not isinstance(position, int) or isinstance(position, bool)
                or not 1 <= position <= len(self.events)):
            raise ValueError(f"position must be 1..{len(self.events)}")
        old = self.multiplier
        suffix = roll_timeline(self.rng, len(self.events) - position + 1)
        self.events = self.events[:position - 1] + suffix
        self.rewinds_left -= 1
        self.history.append((position, old, self.multiplier))
        return suffix

    def lock(self) -> None:
        self.locked = True


# ---- exact optimal play -------------------------------------------------------
#
# Sequences are enumerated cut by cut, merging every partial sequence that
# shares the state that matters for the rest of the walk (prefix product and
# the best rewind seen so far). Counts are integer weight products over
# TOTAL_WEIGHT ** n, so nothing is rounded anywhere.

def _rewind_better(option: Fraction, best: Fraction) -> bool:
    # Ties go to the LATER position (rewind as little as possible). best_move
    # and the tail walk both use this, so they describe the same policy.
    return option >= best


@lru_cache(maxsize=None)
def _leaves(k: int, n: int) -> tuple:
    """Every fresh n-event suffix played with k >= 1 rewinds, merged into
    ((prefix product, best-rewind prefix, best-rewind suffix length), count)."""
    states = {(Fraction(1), Fraction(-1), None, 0): 1}
    for j in range(n):
        m = n - j
        cont = _w(k - 1, m)
        nxt = defaultdict(int)
        for (p, bv, bp, bm), c in states.items():
            opt = p * cont
            if _rewind_better(opt, bv):
                bv, bp, bm = opt, p, m
            for mult, w in _DISTINCT:
                nxt[(p * mult, bv, bp, bm)] += c * w
        states = nxt
    return tuple(states.items())


@lru_cache(maxsize=None)
def _w(k: int, n: int) -> Fraction:
    """W[k][n]: expected final product of a fresh n-event suffix with k
    rewinds left under optimal play, relative to a prefix product of 1."""
    if n == 0:
        return Fraction(1)
    if k == 0:
        return MEAN ** n
    total = sum(c * max(p, bv) for (p, bv, _, _), c in _leaves(k, n))
    return Fraction(total, TOTAL_WEIGHT ** n)


def optimal_rtp(rewinds: int = REWINDS, length: int = LENGTH) -> Fraction:
    """Exact return-to-player of perfect play: the most any strategy can get
    back per coin bet, in expectation."""
    if rewinds < 0 or length < 0:
        raise ValueError("rewinds and length must be >= 0")
    return _w(rewinds, length)


def best_move(events, rewinds_left: int) -> tuple[int | None, Fraction]:
    """The perfect time traveller's move on this timeline: the position to
    rewind to (None = lock it in) and the expected final multiplier of playing
    optimally from here. Lock wins ties."""
    if rewinds_left < 0:
        raise ValueError("rewinds_left must be >= 0")
    now = value(events)
    if rewinds_left == 0:
        return None, now
    n = len(events)
    best, pos, prefix = Fraction(-1), None, Fraction(1)
    for i in range(1, n + 1):
        opt = prefix * _w(rewinds_left - 1, n - i + 1)
        if _rewind_better(opt, best):
            best, pos = opt, i
        prefix *= events[i - 1].mult
    if now >= best:
        return None, now
    return pos, best


@lru_cache(maxsize=None)
def _products(n: int) -> tuple[list[Fraction], list[int]]:
    """Sorted distinct products of n events, and suffix sums of their counts."""
    dist = {Fraction(1): 1}
    for _ in range(n):
        nxt = defaultdict(int)
        for p, c in dist.items():
            for mult, w in _DISTINCT:
                nxt[p * mult] += c * w
        dist = nxt
    values = sorted(dist)
    at_least = [0] * (len(values) + 1)
    for idx in range(len(values) - 1, -1, -1):
        at_least[idx] = at_least[idx + 1] + dist[values[idx]]
    return values, at_least


@lru_cache(maxsize=None)
def _policy(k: int, n: int):
    """_leaves(k, n) split by what best_move does there: locked products
    (sorted, with suffix-summed counts) and rewinds grouped by (prefix, len)."""
    locks, rewinds = defaultdict(int), defaultdict(int)
    for (p, bv, bp, bm), c in _leaves(k, n):
        if p >= bv:
            locks[p] += c
        else:
            rewinds[(bp, bm)] += c
    values = sorted(locks)
    at_least = [0] * (len(values) + 1)
    for idx in range(len(values) - 1, -1, -1):
        at_least[idx] = at_least[idx + 1] + locks[values[idx]]
    return values, at_least, tuple(rewinds.items())


@lru_cache(maxsize=None)
def _tail(k: int, n: int, threshold: Fraction) -> Fraction:
    if threshold <= 0:
        return Fraction(1)
    if k == 0:
        values, at_least = _products(n)
        return Fraction(at_least[bisect_left(values, threshold)], TOTAL_WEIGHT ** n)
    values, at_least, rewinds = _policy(k, n)
    total = Fraction(at_least[bisect_left(values, threshold)])
    for (bp, bm), c in rewinds:
        # A rewind is only chosen when it beats locking, so its prefix is > 0.
        total += c * _tail(k - 1, bm, threshold / bp)
    return total / TOTAL_WEIGHT ** n


def tail_probability(threshold, rewinds: int = REWINDS, length: int = LENGTH) -> Fraction:
    """Exact P(final multiplier >= threshold) when every move is best_move's."""
    if rewinds < 0 or length < 0:
        raise ValueError("rewinds and length must be >= 0")
    return _tail(rewinds, length, Fraction(threshold))

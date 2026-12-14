"""The mind-reading engine behind `/psychic` (cogs/psychic.py).

Pure module — no Discord, no DB, no economy (same contract as items.py and
splurges.py), so the whole game can be reasoned about and tested without a
client.

THE GAME. Madame Brenda seals a guess — LEFT or RIGHT — in an envelope, the
player presses a button, the envelope opens. Guess matches the press: she READ
you. It doesn't: you SLIPPED her. Fifteen rounds; the payout depends only on
how many times you slipped (PAYTABLE).

There is no dice roll deciding who wins. The opponent is a predictor that
learns one specific human: every press a player has ever made feeds a
per-player Profile of "in situation X, this person goes LEFT a/(a+b) of the
time". People are terrible at being random — they alternate too much, they
open the same way every game, they switch sides after getting caught — and
the Profile is exactly that list of habits. `Profile.tells()` reads it back to
them.

WHY THE HOUSE CAN'T BE FARMED. This is matching pennies, and in matching
pennies ANY guess that isn't a coin flip can be beaten by someone who knows
how the guess is made — and this code is not secret. A player who mirrors the
Profile from their own click log knows every "hunch" in advance and presses
the other button. Two rules bound that, and tests pin both:

  1. Against coin-flip guesses nothing beats true randomness, and true
     randomness returns `rtp()` < 1. That is the baseline house edge, and no
     strategy can touch it.
  2. Brenda only plays hunches with money the house has ALREADY WON from that
     player at this game. `hunch_budget(house_take, bet)` is how many net
     wrong hunches she may spend this reading: one per CREDIT_PER_HUNCH of a
     bet the house is up on the player, at most MAX_HUNCHES. Once her hunches
     are that many misses in the hole she drops them and flips coins for the
     rest of the reading. So the best a perfect cheater can do is a head
     start of `budget` free slips — and a head start of h slips is worth less
     than the h * CREDIT_PER_HUNCH bets of prior losses it took to unlock.
     The house's lifetime result against any one player is therefore
     non-negative in expectation, whatever they do. It is stake-proof by
     construction: credit earned on 1-coin readings unlocks nothing against a
     billion-coin bet.

In flavour terms: the more you've paid her, the better she knows you.

PROVABLY SEALED. The guess is committed before the click as
sha256("<guess>:<salt>") — `Envelope.seal` is shown up front, the salt is
revealed after, and anyone can check she didn't peek (`verify`).
"""
import hashlib
import json
import random
from fractions import Fraction
from math import comb
from typing import NamedTuple

LEFT, RIGHT = "L", "R"
SYMBOLS = (LEFT, RIGHT)
ARROWS = {LEFT: "⬅️", RIGHT: "➡️"}

ROUNDS = 15

# slips -> multiplier on the bet. Anything not listed pays nothing.
# Tuned against true randomness (slips ~ Binomial(15, 1/2)): ~94.4% RTP,
# a coin-flipper profits exactly half the time.
PAYTABLE = {
    7: 0.4,
    8: 1.2,
    9: 1.5,
    10: 2.0,
    11: 3.0,
    12: 4.0,
    13: 8.0,
    14: 20.0,
    15: 50.0,
}
PROFIT_AT = min(s for s, m in PAYTABLE.items() if m > 1)

# Hunch budget: see the module docstring, rule 2.
MAX_HUNCHES = 3
CREDIT_PER_HUNCH = Fraction(1, 2)   # of the current bet, in prior house winnings

# Predictor knobs. A context needs MIN_EVIDENCE observations before Brenda
# trusts it; strength is |p - 1/2| shrunk toward 0 on thin evidence.
MIN_EVIDENCE = 5
SHRINK = 6
MIN_STRENGTH = 0.06
MAX_ORDER = 4          # longest run of previous presses used as a context
COUNT_CAP = 48         # a context's counts are halved past this, so she
                       # follows a player who changes their habits

# What counts as a habit worth reading back in /tells.
TELL_MIN_EVIDENCE = 8
TELL_MIN_PCT = 0.62


def multiplier(slips: int) -> float:
    """Bet multiplier for a finished reading with `slips` slips."""
    return PAYTABLE.get(slips, 0.0)


def rtp(p_slip=Fraction(1, 2), head_start: int = 0) -> Fraction:
    """Exact expected multiplier when `head_start` rounds are guaranteed
    slips and each remaining round slips independently with `p_slip`.
    rtp() is the coin-flip baseline; rtp(head_start=h) is the best a perfect
    hunch-dodger achieves with a budget of h."""
    p = Fraction(p_slip)
    n = ROUNDS - head_start
    total = Fraction(0)
    for k in range(n + 1):
        mult = PAYTABLE.get(head_start + k)
        if mult:
            total += comb(n, k) * p**k * (1 - p)**(n - k) * Fraction(str(mult))
    return total


def hunch_budget(house_take: int, bet: int) -> int:
    """How many net wrong hunches Brenda may spend on a reading at `bet`,
    given the house's lifetime net winnings from this player at this game
    (`house_take` = bets collected - payouts made; may be negative).
    Exact integer math — both amounts can be hundreds of digits long."""
    if bet <= 0 or house_take <= 0:
        return 0
    per_hunch = CREDIT_PER_HUNCH * bet
    return int(min(MAX_HUNCHES, Fraction(house_take) / per_hunch))


# ---- the profile: what she knows about one player ---------------------------

class Hunch(NamedTuple):
    guess: str      # the press she expects
    key: str        # the context that produced it
    p: float        # how often the player makes that press in that context
    n: int          # observations behind it


class Tell(NamedTuple):
    key: str
    symbol: str     # the favoured press
    pct: float      # raw frequency of it, 0..1
    n: int


def contexts(history) -> list[str]:
    """Every situation key that applies to the NEXT press, given this
    reading's history so far: a list of (press, was_read) pairs.

      any        — always (overall side bias)
      open       — first press of a reading
      c<k>:XYZ   — the last k presses, k = 1..MAX_ORDER
      o1:Xh      — last press and whether she read it (h) or missed it (m)
      o2:XhYm    — the last two, same encoding
    """
    keys = ["any"]
    n = len(history)
    if n == 0:
        keys.append("open")
        return keys
    presses = "".join(c for c, _ in history)
    for k in range(1, MAX_ORDER + 1):
        if n >= k:
            keys.append(f"c{k}:{presses[-k:]}")
    tags = [f"{c}{'h' if read else 'm'}" for c, read in history[-2:]]
    keys.append(f"o1:{tags[-1]}")
    if n >= 2:
        keys.append(f"o2:{tags[0]}{tags[1]}")
    return keys


class Profile:
    """Per-player habit counts, persisted as JSON by the cog.
    counts[key] = [times they pressed LEFT, times they pressed RIGHT]."""

    def __init__(self, counts=None, games: int = 0, reads: int = 0, slips: int = 0):
        self.counts: dict[str, list[int]] = counts or {}
        self.games = games
        self.reads = reads
        self.slips = slips

    # -- persistence --

    def to_json(self) -> str:
        return json.dumps({"v": 1, "counts": self.counts, "games": self.games,
                           "reads": self.reads, "slips": self.slips},
                          separators=(",", ":"))

    @classmethod
    def from_json(cls, raw) -> "Profile":
        """Tolerant: anything missing, malformed or the wrong shape yields a
        blank profile rather than an exception — a corrupt row must never
        make the game unplayable."""
        try:
            data = json.loads(raw) if raw else {}
            counts = {}
            for key, pair in (data.get("counts") or {}).items():
                a, b = pair
                counts[str(key)] = [max(0, int(a)), max(0, int(b))]
            return cls(counts, int(data.get("games", 0)),
                       int(data.get("reads", 0)), int(data.get("slips", 0)))
        except (ValueError, TypeError, AttributeError):
            return cls()

    # -- learning & predicting --

    def learn(self, history, press: str) -> None:
        """Record `press` against every context that applied before it."""
        idx = SYMBOLS.index(press)
        for key in contexts(history):
            pair = self.counts.setdefault(key, [0, 0])
            pair[idx] += 1
            if pair[0] + pair[1] > COUNT_CAP:
                pair[0] //= 2
                pair[1] //= 2

    def predict(self, history) -> Hunch | None:
        """Her strongest opinion about the next press, or None if she has no
        read worth acting on (the caller flips a coin). Deterministic."""
        best, best_strength = None, MIN_STRENGTH
        for key in contexts(history):
            a, b = self.counts.get(key, (0, 0))
            n = a + b
            if n < MIN_EVIDENCE:
                continue
            p_left = (a + 1) / (n + 2)
            strength = abs(p_left - 0.5) * n / (n + SHRINK)
            if strength > best_strength:
                guess = LEFT if p_left > 0.5 else RIGHT
                best = Hunch(guess, key, max(p_left, 1 - p_left), n)
                best_strength = strength
        return best

    def tells(self, limit: int = 5) -> list[Tell]:
        """The player's most damning habits, strongest first."""
        found = []
        for key, (a, b) in self.counts.items():
            n = a + b
            if n < TELL_MIN_EVIDENCE:
                continue
            pct = max(a, b) / n
            if pct < TELL_MIN_PCT:
                continue
            strength = (pct - 0.5) * n / (n + SHRINK)
            found.append((strength, Tell(key, LEFT if a >= b else RIGHT, pct, n)))
        found.sort(key=lambda t: (-t[0], t[1].key))
        return [t for _, t in found[:limit]]


def _arrows(presses: str) -> str:
    return "".join(ARROWS[c] for c in presses)


def describe_tell(tell: Tell) -> str:
    """One habit, in plain words, for /tells."""
    kind, _, body = tell.key.partition(":")
    go = ARROWS[tell.symbol]
    pct = f"**{tell.pct:.0%}**"
    tail = f"{go} {pct} of the time *({tell.n} sightings)*"
    if kind == "any":
        return f"You just plain favour {tail}"
    if kind == "open":
        return f"You open a reading with {tail}"
    if kind.startswith("c"):
        return f"After {_arrows(body)} you go {tail}"
    if kind == "o1":
        how = "she reads your" if body[1] == "h" else "you slip her with"
        return f"After {how} {ARROWS[body[0]]}, you go {tail}"
    if kind == "o2":
        steps = " then ".join(
            f"{ARROWS[body[i]]} ({'read' if body[i + 1] == 'h' else 'slipped'})"
            for i in (0, 2))
        return f"After {steps}, you go {tail}"
    return f"In situation `{tell.key}` you go {tail}"


# ---- one reading -------------------------------------------------------------

def seal_of(guess: str, salt: str) -> str:
    return hashlib.sha256(f"{guess}:{salt}".encode()).hexdigest()[:12]


def verify(guess: str, salt: str, seal: str) -> bool:
    """True if `seal` really is the commitment to (`guess`, `salt`)."""
    return seal_of(guess, salt) == seal


class Envelope(NamedTuple):
    guess: str
    salt: str
    seal: str               # shown BEFORE the press
    hunch: Hunch | None     # None = this guess was a coin flip


class Round(NamedTuple):
    press: str
    envelope: Envelope
    read: bool              # True = she guessed it


class Reading:
    """One fifteen-round game. Drive it with seal() -> answer(press) until
    `done`, then finish() once to fold the totals into the profile.

    `hunches` is this reading's hunch budget (see hunch_budget). `rng` is
    injectable for tests; live games use the OS entropy pool so the coin
    flips and salts can't be reconstructed from anything a player can see.
    """

    def __init__(self, profile: Profile, hunches: int = 0, rng=None):
        self.profile = profile
        self.hunches = max(0, min(MAX_HUNCHES, int(hunches)))
        self.rng = rng or random.SystemRandom()
        self.rounds: list[Round] = []
        self.hunch_deficit = 0      # wrong hunches minus right ones
        self.forfeited = False
        self._envelope: Envelope | None = None
        self._finished = False

    # -- state --

    @property
    def history(self) -> list[tuple[str, bool]]:
        return [(r.press, r.read) for r in self.rounds]

    @property
    def round_no(self) -> int:
        """1-based number of the round about to be played."""
        return len(self.rounds) + 1

    @property
    def slips(self) -> int:
        return sum(1 for r in self.rounds if not r.read)

    @property
    def reads(self) -> int:
        """Rounds she won. Rounds never played (a forfeit) count as hers."""
        if self.forfeited:
            return ROUNDS - self.slips
        return sum(1 for r in self.rounds if r.read)

    @property
    def done(self) -> bool:
        return self.forfeited or len(self.rounds) >= ROUNDS

    @property
    def trusting_hunches(self) -> bool:
        """Is she still allowed to act on what she knows this reading?"""
        return self.hunch_deficit < self.hunches

    @property
    def multiplier(self) -> float:
        return multiplier(self.slips)

    # -- play --

    def seal(self) -> Envelope:
        """Commit to a guess for the next round. Idempotent until answer():
        re-rendering the board must never re-roll the envelope."""
        if self.done:
            raise RuntimeError("reading is over")
        if self._envelope is None:
            hunch = self.profile.predict(self.history) if self.trusting_hunches else None
            guess = hunch.guess if hunch else self.rng.choice(SYMBOLS)
            salt = f"{self.rng.getrandbits(64):016x}"
            self._envelope = Envelope(guess, salt, seal_of(guess, salt), hunch)
        return self._envelope

    def answer(self, press: str) -> Round:
        """Open the envelope against the player's press."""
        if press not in SYMBOLS:
            raise ValueError(f"press must be one of {SYMBOLS}")
        env = self.seal()
        read = env.guess == press
        if env.hunch is not None:
            self.hunch_deficit += -1 if read else 1
        self.profile.learn(self.history, press)
        rnd = Round(press, env, read)
        self.rounds.append(rnd)
        self._envelope = None
        return rnd

    def forfeit(self) -> None:
        """The player walked away mid-reading: every unplayed round is hers.
        Slips already earned still count toward the payout."""
        if not self.done:
            self.forfeited = True
            self._envelope = None

    def finish(self) -> None:
        """Fold this reading into the profile's lifetime totals. Idempotent."""
        if self._finished:
            return
        self._finished = True
        self.profile.games += 1
        self.profile.reads += self.reads
        self.profile.slips += self.slips

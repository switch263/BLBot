"""The rules engine behind The Tontine (the tontine cog).

Pure module — no Discord, no DB, no economy (same contract as items.py and
mindreader.py). The cog persists a `Game` as JSON (`to_dict` / `from_dict`,
with `version` + `bump()` for compare-and-swap writes) and moves every coin
through economy helpers; this file only decides who is alive, who won, and how
a pot divides.

THE GAME. One tontine per channel. Someone opens a lobby at a buy-in and names
go on a list. When it begins, everyone who can still afford the buy-in is
charged (by the cog) and becomes a living player; anyone who can't is dropped.
From then on every living player must PULSE at least once every PULSE_WINDOW
(24h) — miss your deadline and you're dead. The last one alive takes the pot,
minus a RAKE_PCT house rake. The living may also vote to split: the moment
every living player has a yes vote standing, the pot divides evenly between
them. Votes can be withdrawn until they trigger. If the last few alive all
miss the very same deadline together, that group is wiped out as one — and it
splits the pot, since none of them outlived the others.

WHY THE LOBBY HOLDS NO MONEY. Coins are only taken at `begin`. A lobby that
held stakes for up to LOBBY_SECONDS would be a free 24-hour hiding place: coins
parked in it are neither wallet nor bank, so the wealth tax, tax seizures and
loanshark collections would all miss them, and dissolving the lobby would hand
them straight back. A lobby is just a list of names.

DEATH IS A PURE FUNCTION OF TIMESTAMPS. `reap(game, now)` kills exactly the
players whose deadline (last pulse + PULSE_WINDOW) is strictly before `now`,
in deadline order, and records `died_at` as the deadline they missed — never
the wall time the sweep happened to notice. The order of deaths, the moment a
game ends, and who wins therefore do not depend on how often or how late the
sweep loop ran: reaping once at the end or every minute along the way leaves
an identical game. `pulse` and `vote` reap before they act, so a player can't
pulse their way back from a deadline that already passed just because the
loop hadn't got to them yet. The tests pin this with a property test over
random schedules.

THE GRACE RULE. The one thing that is NOT the player's fault is the bot being
down. `apply_grace(game, now, connected)` measures how long it has been since
the last sweep, beyond the normal SWEEP_INTERVAL, and pushes every living
player's last pulse forward by that gap — nobody can pulse while the bot is
offline, so nobody's clock should run while it is. The gap is only granted
while connected; while disconnected nothing changes and the gap keeps
accruing, so the whole outage is granted on the first connected sweep after
it. The cog should call `apply_grace(..., connected=True)` before reaping —
including before `pulse` / `vote`, so the first command after a restart
doesn't reap people the sweep would have forgiven. It is idempotent for the
same `now`.

PULSE IS GUILD-WIDE. One pulse refreshes every tontine a player is alive in,
anywhere in the guild (the cog fans it out). The game lives in a channel, but
survival must not depend on being able to post there — otherwise whoever
controls the channel could lock or archive it and let everyone's clock run
out.

Money is arbitrary precision (amounts can be ~600 digits): every money
expression here is integer `*`, `//`, `-`. No floats touch money; only
timestamps are floats.
"""
from dataclasses import dataclass, field
from typing import NamedTuple

MIN_PLAYERS = 3
MAX_PLAYERS = 25
PULSE_WINDOW = 24 * 3600
LOBBY_SECONDS = 24 * 3600
WARN_BEFORE = 2 * 3600
SWEEP_INTERVAL = 60
# A sweep has to be at least this late before the lateness counts as downtime.
GRACE_MIN_GAP = SWEEP_INTERVAL
RAKE_PCT = 3
MIN_BUY_IN = 10_000
MAX_ACTIVE_PER_USER = 3
MAX_ACTIVE_PER_GUILD = 10

# Mirrors economy.MAX_COINS (and amount.MAX_AMOUNT); a test pins them equal.
# Kept duplicated so this module stays pure. The cog should still pass
# economy.MAX_COINS explicitly.
MAX_COINS = 10**602 - 1

TERMINAL = ("win", "split", "wipeout")


class TontineError(Exception):
    """A refusal. The message is player-facing: short and in-character."""


@dataclass
class Player:
    user_id: int
    joined_at: float
    last_pulse: float | None = None          # None in the lobby
    alive: bool = True
    died_at: float | None = None             # the deadline they missed
    vote_split: bool = False
    warned_for: float | None = None          # the deadline already warned about

    def to_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "joined_at": self.joined_at,
            "last_pulse": self.last_pulse,
            "alive": self.alive,
            "died_at": self.died_at,
            "vote_split": self.vote_split,
            "warned_for": self.warned_for,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Player":
        return cls(
            user_id=int(d["user_id"]),
            joined_at=float(d["joined_at"]),
            last_pulse=_opt_float(d.get("last_pulse")),
            alive=bool(d.get("alive", True)),
            died_at=_opt_float(d.get("died_at")),
            vote_split=bool(d.get("vote_split", False)),
            warned_for=_opt_float(d.get("warned_for")),
        )


def _opt_float(v):
    return None if v is None else float(v)


@dataclass
class Game:
    guild_id: int
    channel_id: int
    creator_id: int
    buy_in: int
    created_at: float
    phase: str = "lobby"                     # "lobby" | "running"
    began_at: float | None = None
    players: dict[int, Player] = field(default_factory=dict)  # join order
    version: int = 0
    last_sweep: float | None = None

    def to_dict(self) -> dict:
        """JSON-safe. buy_in goes out as a digit string (it may be ~600
        digits); players as a list, preserving join order."""
        return {
            "guild_id": self.guild_id,
            "channel_id": self.channel_id,
            "creator_id": self.creator_id,
            "buy_in": str(self.buy_in),
            "created_at": self.created_at,
            "phase": self.phase,
            "began_at": self.began_at,
            "players": [p.to_dict() for p in self.players.values()],
            "version": self.version,
            "last_sweep": self.last_sweep,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Game":
        players = [Player.from_dict(p) for p in d.get("players", [])]
        return cls(
            guild_id=int(d["guild_id"]),
            channel_id=int(d["channel_id"]),
            creator_id=int(d["creator_id"]),
            buy_in=int(d["buy_in"]),
            created_at=float(d["created_at"]),
            phase=d.get("phase", "lobby"),
            began_at=_opt_float(d.get("began_at")),
            players={p.user_id: p for p in players},
            version=int(d.get("version", 0)),
            last_sweep=_opt_float(d.get("last_sweep")),
        )

    def bump(self) -> int:
        """Advance the version; returns the OLD one for the CAS write."""
        old = self.version
        self.version += 1
        return old


class Event(NamedTuple):
    kind: str                    # "death" | "win" | "split" | "wipeout"
    user_ids: tuple[int, ...]
    at: float


# ---- keys -------------------------------------------------------------------

def pot_key(guild_id, channel_id) -> str:
    return f"tontine:{channel_id}"


def state_key(channel_id) -> str:
    return f"game:{channel_id}"


# ---- lobby ------------------------------------------------------------------

def max_buy_in(max_coins: int) -> int:
    """Largest buy-in whose full table still fits under the coin guard."""
    return max_coins // MAX_PLAYERS


def new_lobby(guild_id, channel_id, creator_id, buy_in, now,
              max_coins: int = MAX_COINS) -> Game:
    if isinstance(buy_in, bool) or not isinstance(buy_in, int):
        raise TontineError("The buy-in has to be a number of coins.")
    if buy_in < MIN_BUY_IN:
        raise TontineError(f"The undertaker doesn't get out of bed for less "
                           f"than {MIN_BUY_IN:,} a head.")
    if buy_in > max_buy_in(max_coins):
        raise TontineError("No pot that big fits in the coffin.")
    game = Game(guild_id=guild_id, channel_id=channel_id,
                creator_id=creator_id, buy_in=buy_in, created_at=now)
    game.players[creator_id] = Player(user_id=creator_id, joined_at=now)
    return game


def lobby_expired(game: Game, now) -> bool:
    return game.created_at + LOBBY_SECONDS <= now


def join(game: Game, uid, now) -> None:
    if game.phase != "lobby":
        raise TontineError("Too late — the pact is already sealed.")
    if lobby_expired(game, now):
        raise TontineError("This lobby has gone cold.")
    if uid in game.players:
        raise TontineError("You've already signed in blood.")
    if len(game.players) >= MAX_PLAYERS:
        raise TontineError("The crypt is full.")
    game.players[uid] = Player(user_id=uid, joined_at=now)


def leave(game: Game, uid) -> bool:
    """Leave the lobby. True means the creator walked and the lobby
    dissolves (the cog deletes it); the roster is left as-is in that case."""
    if game.phase != "lobby":
        raise TontineError("There's no backing out once the money's in.")
    if uid not in game.players:
        raise TontineError("You never signed.")
    if uid == game.creator_id:
        return True
    del game.players[uid]
    return False


def begin(game: Game, paid_ids, now) -> None:
    """Seal the pact. The roster becomes exactly `paid_ids` (in join order);
    unpaid names are dropped. Raises TontineError if fewer than MIN_PLAYERS
    paid — the game is left untouched, so the cog refunds and carries on.
    The cog should check `len(paid_ids)` before charging anyone."""
    if game.phase != "lobby":
        raise TontineError("The pact is already sealed.")
    paid = set(paid_ids)
    unknown = paid - set(game.players)
    if unknown:
        # Programming error, not a player refusal: coins were taken from
        # someone who isn't on the list.
        raise ValueError(f"paid_ids not in lobby: {sorted(unknown)}")
    if len(paid) < MIN_PLAYERS:
        raise TontineError(f"A tontine needs at least {MIN_PLAYERS} paying "
                           f"souls.")
    game.players = {uid: p for uid, p in game.players.items() if uid in paid}
    for p in game.players.values():
        p.last_pulse = now
        p.alive = True
        p.died_at = None
        p.vote_split = False
        p.warned_for = None
    game.phase = "running"
    game.began_at = now
    game.last_sweep = now


# ---- running ----------------------------------------------------------------

def deadline(player: Player) -> float:
    return player.last_pulse + PULSE_WINDOW


def living(game: Game) -> list[int]:
    return [uid for uid, p in game.players.items() if p.alive]


def is_over(game: Game) -> bool:
    """A running game whose terminal event has already happened (the cog
    deletes settled games, but between reap and settle it may still exist).
    Derived from state, so it survives a JSON round trip."""
    if game.phase != "running":
        return False
    alive = living(game)
    if len(alive) <= 1:
        return True
    return all(game.players[u].vote_split for u in alive)


def apply_grace(game: Game, now, connected: bool) -> float:
    """Downtime grace — see the module docstring."""
    if not connected or game.phase != "running" or is_over(game):
        return 0
    if game.last_sweep is None:
        game.last_sweep = now
        return 0
    gap = max(0, now - game.last_sweep - SWEEP_INTERVAL)
    if gap < GRACE_MIN_GAP:
        # Loop jitter, not downtime. Granting it nudged every deadline by a
        # few milliseconds a sweep, which re-fired the pulse reminder forever.
        gap = 0
    if gap:
        for p in game.players.values():
            if p.alive:
                p.last_pulse += gap
    # Never move the sweep clock backwards: a skewed `now` would otherwise
    # re-open a gap that was already granted.
    game.last_sweep = max(game.last_sweep, now)
    return gap


def reap(game: Game, now) -> list[Event]:
    """Kill every living player whose deadline < now, in deadline order,
    identical deadlines as one group. Emits a "death" event per group, then
    at most one terminal event ("win" / "wipeout" / "split") and stops."""
    if game.phase != "running" or is_over(game):
        return []
    due: dict[float, list[int]] = {}
    for uid, p in game.players.items():
        if p.alive and deadline(p) < now:
            due.setdefault(deadline(p), []).append(uid)
    events: list[Event] = []
    for dl in sorted(due):
        group = tuple(due[dl])           # join order within a group
        for uid in group:
            p = game.players[uid]
            p.alive = False
            p.died_at = dl
        events.append(Event("death", group, dl))
        alive = living(game)
        if not alive:
            events.append(Event("wipeout", group, dl))
            break
        if len(alive) == 1:
            events.append(Event("win", tuple(alive), dl))
            break
        if all(game.players[u].vote_split for u in alive):
            events.append(Event("split", tuple(alive), dl))
            break
    return events


def _living_player(game: Game, uid) -> Player:
    if game.phase != "running":
        raise TontineError("The tontine hasn't begun.")
    if is_over(game):
        raise TontineError("It's over. The pot has been spoken for.")
    p = game.players.get(uid)
    if p is None:
        raise TontineError("You're not in this tontine.")
    if not p.alive:
        raise TontineError("You're dead. The dead don't pulse.")
    return p


def pulse(game: Game, uid, now) -> list[Event]:
    """Reap first, then refresh uid's clock. If uid is dead, absent, or the
    game just ended, the reap still happened — the cog must persist it — and
    TontineError is raised. Read the reap's events off `exc.events`."""
    events = reap(game, now)
    try:
        p = _living_player(game, uid)
    except TontineError as e:
        e.events = events
        raise
    p.last_pulse = now
    return events


def vote(game: Game, uid, yes: bool, now) -> list[Event]:
    """Reap first, then set uid's split vote. Appends a "split" event if
    this vote makes it unanimous among the living."""
    events = reap(game, now)
    try:
        p = _living_player(game, uid)
    except TontineError as e:
        e.events = events
        raise
    p.vote_split = bool(yes)
    alive = living(game)
    if yes and all(game.players[u].vote_split for u in alive):
        events.append(Event("split", tuple(alive), now))
    return events


def warnings_due(game: Game, now) -> list[int]:
    """Living uids within WARN_BEFORE of their deadline who haven't been
    warned about this deadline yet. Marks them warned.

    "This deadline" is not float equality: downtime grace slides a deadline
    forward, and a slide shorter than the warning window is still the deadline
    the player was already pinged about. A pulse moves it by far more than
    WARN_BEFORE, so the next one always warns again."""
    if game.phase != "running" or is_over(game):
        return []
    out = []
    for uid, p in game.players.items():
        if not p.alive:
            continue
        dl = deadline(p)
        already = p.warned_for is not None and abs(dl - p.warned_for) < WARN_BEFORE
        if 0 < dl - now <= WARN_BEFORE and not already:
            p.warned_for = dl
            out.append(uid)
    return out


# ---- settlement -------------------------------------------------------------

def outcome_winners(events) -> tuple[str, tuple[int, ...]] | None:
    for ev in reversed(list(events)):
        if ev.kind in TERMINAL:
            return ev.kind, tuple(ev.user_ids)
    return None


def payouts(pot: int, winners: tuple[int, ...]) -> tuple[list[tuple[int, int]], int]:
    """Split `pot` between `winners` after the rake. Returns
    ([(uid, amount), ...], house). sum(amounts) + house == pot exactly; the
    house also keeps the indivisible remainder."""
    if pot < 0:
        raise ValueError("negative pot")
    if not winners:
        raise ValueError("no winners")
    rake = pot * RAKE_PCT // 100
    share = (pot - rake) // len(winners)
    house = pot - share * len(winners)
    return [(uid, share) for uid in winners], house


def count_active(games: list[Game], uid) -> int:
    """Lobbies and live games `uid` is still in (alive, or on a lobby list).
    Finished-but-unsettled games don't count."""
    n = 0
    for g in games:
        p = g.players.get(uid)
        if p is None:
            continue
        if g.phase == "lobby" or (g.phase == "running" and p.alive
                                  and not is_over(g)):
            n += 1
    return n

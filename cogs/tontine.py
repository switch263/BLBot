"""The Tontine — a multi-day, player-funded, last-one-alive pot, one per channel.

`/tontine start <buy_in>` opens a lobby in the channel; others `/tontine join`.
When it begins (the creator's `/tontine begin`, or automatically when the
lobby times out) everyone who can still afford the buy-in is charged into an
escrow pot and the clock starts: every living player must `/tontine pulse`
(or `!pulse`) at least every 24h, from ANY channel, or die. Last one alive
takes the pot minus a 3% house rake; the living may unanimously vote to
`split` instead, and a group that dies on the very same deadline splits it.

Division of labour:
  * tontine_rules.py — the pure engine: who is alive, who won, how a pot
    divides. Death is a function of timestamps, never of loop timing.
  * economy.py escrow_* — every coin and every state write, under a version
    CAS: begin and settle move money in the same transaction as the state
    write, so a pot can't be paid twice or lost.
  * this file — module-level, Discord-free functions that load state, run the
    engine, persist with the CAS and render text (tests drive these with a
    fake clock), plus a thin Cog that adds the per-guild lock, the sweep loop
    and the sends.

Concurrency: every command and every sweep step holds that guild's
asyncio.Lock, reloads the state, mutates, writes back with the CAS and only
then releases. Nothing is cached between steps. Sends happen after the lock
is released and after the money has moved — a failed send never blocks or
rolls back a payout.

Survival never depends on a channel: pulse is guild-wide and takes no channel,
split/status work from anywhere, and announcements fall back to #game-spam if
the tontine's own channel is gone or locked.
"""
import asyncio
import logging
import random
import time
from dataclasses import dataclass, field

import discord
from discord import app_commands
from discord.ext import commands, tasks

import economy
import tontine_rules as t
from config import ADMIN_CHANNEL_ID
from game_common import casino_prelude, format_coins

logger = logging.getLogger(__name__)

NS = "tontine"
GAME_KEY = "tontine"

MSG_LIMIT = 2000
ROSTER_SHOWN = 15          # player lines shown before "…and N more"

TRY_AGAIN = "⏳ The undertaker's ledger moved under me — try that again."
MEMORIAL_MSG = "🕊️ kev2tall is beyond the reach of any tontine. He already won the long game."

_SKIP_REASONS = {
    "broke": "couldn't cover the buy-in",
    "shareholder": "owns a piece of the house (shareholders don't play)",
    "memorial": "is beyond the reach of any tontine",
    "house": "is the house",
}

# Hand-written. Crude about the dead, never about anyone's family.
DEATH_LINES = [
    "Flatlined. The pot didn't even notice.",
    "Missed the pulse. Somewhere a vulture just got a raise.",
    "Too busy to pulse, now too dead to complain about it.",
    "Taken out by the deadliest force known to man: not checking Discord.",
    "Rolled over and stayed there. The survivors are pretending to be sad.",
    "Clocked out permanently. Their buy-in sends its regards to whoever's left.",
    "Forgot they were alive, and the universe took the hint.",
    "Dead as their portfolio. One less mouth at the trough.",
]

WIN_LINES = [
    "Outlived every last one of them out of pure spite.",
    "Last rat on the ship gets the cheese.",
    "Stubbornness 1, everyone else 0.",
    "Never had a hobby, never missed a pulse. It paid.",
]

SPLIT_LINES = [
    "Nobody had the stomach to outlast the others, so they carved up the corpse.",
    "A truce among cowards. The pot gets sawn into equal pieces.",
    "They all blinked at once. Even split, zero dignity.",
]

WIPEOUT_LINES = [
    "They all dropped dead on the same tick — the dumbest synchronized swim in history.",
    "Nobody outlived anybody. The pot gets split among the corpses' wallets.",
    "A mass no-show. The undertaker is charging bulk rates.",
]


# ---- result types -----------------------------------------------------------

@dataclass
class Notice:
    """A message for a tontine's channel (the cog falls back to #game-spam).
    `ping` is the only user it may mention; None = mention nobody."""
    channel_id: int
    text: str
    ping: int | None = None


@dataclass
class Result:
    """What a command hands back: a reply to the caller plus any public
    notices the operation produced (deaths, settlement, lobby events)."""
    text: str
    ok: bool = True
    ephemeral: bool = False
    notices: list[Notice] = field(default_factory=list)


def _err(text: str) -> Result:
    return Result(text=_clip(text), ok=False, ephemeral=True)


class _WriteFailed(Exception):
    def __init__(self, error: str):
        super().__init__(error)
        self.error = error


def _clip(text: str, limit: int = MSG_LIMIT) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _mentions(uids, limit: int = 10) -> str:
    uids = list(uids)
    shown = ", ".join(f"<@{u}>" for u in uids[:limit])
    if len(uids) > limit:
        shown += f" …and {len(uids) - limit} more"
    return shown


# ---- state access -----------------------------------------------------------

def _parse(state: dict | None) -> t.Game | None:
    if state is None:
        return None
    try:
        game = t.Game.from_dict(state)
    except (KeyError, TypeError, ValueError):
        logger.error("tontine: unreadable state %r", state)
        return None
    # The economy stamps the version; trust the stored one, not the payload's.
    game.version = state["version"]
    return game


def load_game(guild_id: int, channel_id: int) -> t.Game | None:
    return _parse(economy.escrow_state_read(guild_id, NS, t.state_key(channel_id)))


def guild_games(guild_id: int) -> list[t.Game]:
    out = []
    for gid, _key, state in economy.escrow_state_all(NS):
        if gid != guild_id:
            continue
        game = _parse(state)
        if game is not None:
            out.append(game)
    return out


def _save(game: t.Game) -> None:
    res = economy.escrow_state_write(game.guild_id, NS, t.state_key(game.channel_id),
                                     expect_version=game.version, new_state=game.to_dict())
    if not res.get("ok"):
        raise _WriteFailed(res.get("error", "db"))
    game.version = res["version"]


def _delete(game: t.Game) -> None:
    # pot_key guard: the economy refuses to drop a state whose pot still holds
    # coins, so a mistaken delete can never strand money.
    res = economy.escrow_state_write(game.guild_id, NS, t.state_key(game.channel_id),
                                     expect_version=game.version, new_state=None,
                                     pot_key=t.pot_key(game.guild_id, game.channel_id))
    if not res.get("ok"):
        raise _WriteFailed(res.get("error", "db"))


def _with_retry(fn, *args, **kwargs):
    """Run a reload-mutate-write step; a `stale` CAS retries once from a fresh
    reload, anything else (or a second stale) raises _WriteFailed."""
    try:
        return fn(*args, **kwargs)
    except _WriteFailed as e:
        if e.error != "stale":
            raise
    return fn(*args, **kwargs)


def _guarded(fn, *args, **kwargs) -> Result:
    """_with_retry for player commands: a write that can't land becomes a
    'try again' reply instead of an exception."""
    try:
        return _with_retry(fn, *args, **kwargs)
    except _WriteFailed as e:
        logger.warning("tontine: %s write failed: %s", fn.__name__, e.error)
        return _err(TRY_AGAIN)


# ---- rendering --------------------------------------------------------------

def _death_notices(game: t.Game, events) -> list[Notice]:
    out = []
    for ev in events:
        if ev.kind != "death":
            continue
        who = _mentions(ev.user_ids)
        verb = "missed their pulse" if len(ev.user_ids) > 1 else "missed the pulse"
        out.append(Notice(game.channel_id, _clip(
            f"☠️ {who} {verb} (due <t:{int(ev.at)}:R>) in the tontine in <#{game.channel_id}>. "
            f"{random.choice(DEATH_LINES)}")))
    return out


def _warning_notice(game: t.Game, uid: int) -> Notice:
    dl = int(t.deadline(game.players[uid]))
    return Notice(game.channel_id, (
        f"⏳ <@{uid}> — your pulse in the tontine in <#{game.channel_id}> is due "
        f"<t:{dl}:R>. Run `/tontine pulse` (or `!pulse`) from any channel or you're dead."),
        ping=uid)


def _settle_text(s: dict) -> str:
    kind, winners, cid = s["kind"], s["winners"], s["channel_id"]
    pot, house, credited = s["pot"], s["house"], s["credited"]
    tail = (f"\n-# Pot **{format_coins(pot)}** · the house keeps **{format_coins(house)}** "
            f"({t.RAKE_PCT}% rake plus any indivisible dust).")
    if kind == "win":
        uid = winners[0]
        return _clip(f"⚰️ **THE TONTINE IN <#{cid}> IS OVER.** <@{uid}> is the last one breathing "
                     f"and takes **{format_coins(credited.get(uid, 0))}**. "
                     f"{random.choice(WIN_LINES)}{tail}")
    share = format_coins(max(credited.values(), default=0))
    if kind == "split":
        head = (f"🤝 **THE TONTINE IN <#{cid}> SPLITS.** {_mentions(winners)} voted unanimously "
                f"and each walk off with **{share}**. {random.choice(SPLIT_LINES)}")
    else:
        head = (f"💀 **WIPEOUT IN <#{cid}>.** {_mentions(winners)} died on the same deadline, "
                f"so the pot splits between them: **{share}** each. {random.choice(WIPEOUT_LINES)}")
    return _clip(head + tail)


def _roster_lines(game: t.Game) -> list[str]:
    lines = []
    for uid, p in game.players.items():
        if game.phase == "lobby":
            mark = " (creator)" if uid == game.creator_id else ""
            lines.append(f"• <@{uid}>{mark}")
        elif p.alive:
            vote = " ✋" if p.vote_split else ""
            lines.append(f"🫀 <@{uid}> — due <t:{int(t.deadline(p))}:R>{vote}")
        else:
            lines.append(f"☠️ <@{uid}> — died <t:{int(p.died_at or 0)}:R>")
    if len(lines) > ROSTER_SHOWN:
        extra = len(lines) - ROSTER_SHOWN
        lines = lines[:ROSTER_SHOWN] + [f"…and {extra} more"]
    return lines


def render_status(game: t.Game, now: float) -> str:
    cid = game.channel_id
    if game.phase == "lobby":
        starts = int(game.created_at + t.LOBBY_SECONDS)
        head = [
            f"⚰️ **Tontine lobby** in <#{cid}>, opened by <@{game.creator_id}>",
            f"Buy-in **{format_coins(game.buy_in)}** a head · "
            f"{len(game.players)}/{t.MAX_PLAYERS} signed (needs {t.MIN_PLAYERS})",
            f"Auto-starts <t:{starts}:R>, or when the creator runs `/tontine begin`. "
            f"No coins are taken until it starts.",
        ]
    else:
        pot = economy.escrow_balance(game.guild_id, t.pot_key(game.guild_id, cid))
        alive = t.living(game)
        votes = sum(1 for u in alive if game.players[u].vote_split)
        began = int(game.began_at or now)
        state = "OVER — settling" if t.is_over(game) else "RUNNING"
        head = [
            f"⚰️ **The Tontine** in <#{cid}> — {state} (began <t:{began}:R>)",
            f"Buy-in **{format_coins(game.buy_in)}** · Pot **{format_coins(pot)}** · "
            f"{t.RAKE_PCT}% house rake",
            f"Alive {len(alive)}/{len(game.players)} · split votes ✋ {votes}/{len(alive)} · "
            f"pulse every 24h with `/tontine pulse` from any channel",
        ]
    return _clip("\n".join(head + _roster_lines(game)))


# ---- settlement -------------------------------------------------------------

def _outcome_from_state(game: t.Game) -> tuple[str, tuple[int, ...]] | None:
    """The terminal outcome read off a finished-but-unsettled game (e.g. the
    process died between persisting the reap and settling). Agrees with the
    reap's terminal event by construction."""
    if not t.is_over(game):
        return None
    alive = t.living(game)
    if len(alive) == 1:
        return "win", tuple(alive)
    if alive:
        return "split", tuple(alive)
    last = max(p.died_at for p in game.players.values() if p.died_at is not None)
    return "wipeout", tuple(u for u, p in game.players.items() if p.died_at == last)


def settle_game(guild_id: int, game: t.Game, events) -> dict:
    """Pay out a finished game exactly once. The CAS on game.version is the
    double-payout guard: escrow_settle deletes the state in the same
    transaction it pays, so any second attempt is `stale` / `no_pot`."""
    outcome = t.outcome_winners(events) or _outcome_from_state(game)
    if outcome is None:
        return {"ok": False, "error": "not_over"}
    kind, winners = outcome
    pkey = t.pot_key(guild_id, game.channel_id)
    pot = economy.escrow_balance(guild_id, pkey)
    if pot <= 0:
        logger.warning("tontine: settle found no pot for %s/%s", guild_id, game.channel_id)
        return {"ok": False, "error": "no_pot"}
    payments, house = t.payouts(pot, winners)
    res = economy.escrow_settle(guild_id, NS, t.state_key(game.channel_id), pkey,
                                payments, house, expect_version=game.version)
    if not res.get("ok"):
        logger.warning("tontine: settle of %s/%s refused: %s",
                       guild_id, game.channel_id, res.get("error"))
        return res
    credited = res["credited"]
    for uid in game.players:
        economy.record_game(guild_id, uid, GAME_KEY,
                            won=credited.get(uid, 0) > game.buy_in)
    out = {"ok": True, "kind": kind, "winners": winners, "pot": pot,
           "payments": payments, "credited": credited, "house": house,
           "channel_id": game.channel_id}
    out["text"] = _settle_text(out)
    return out


def _finish_if_over(game: t.Game, events) -> list[Notice]:
    if not t.is_over(game):
        return []
    s = settle_game(game.guild_id, game, events)
    return [Notice(game.channel_id, s["text"])] if s.get("ok") else []


# ---- lobby ------------------------------------------------------------------

def start_lobby(guild_id: int, channel_id: int, user_id: int, buy_in: int,
                now: float) -> Result:
    return _guarded(_start_lobby, guild_id, channel_id, user_id, buy_in, now)


def _start_lobby(guild_id, channel_id, user_id, buy_in, now) -> Result:
    if economy.is_memorial(user_id):
        return _err(MEMORIAL_MSG)
    if load_game(guild_id, channel_id) is not None:
        return _err("There's already a tontine in this channel — see `/tontine status`.")
    games = guild_games(guild_id)
    if len(games) >= t.MAX_ACTIVE_PER_GUILD:
        return _err(f"The graveyard's full — this server already has "
                    f"{t.MAX_ACTIVE_PER_GUILD} tontines going.")
    if t.count_active(games, user_id) >= t.MAX_ACTIVE_PER_USER:
        return _err(f"You're already in {t.MAX_ACTIVE_PER_USER} tontines. "
                    f"Die in one first.")
    try:
        game = t.new_lobby(guild_id, channel_id, user_id, buy_in, now,
                           max_coins=economy.MAX_COINS)
    except t.TontineError as e:
        return _err(str(e))
    if economy.get_coins(guild_id, user_id) < buy_in:
        return _err(f"You can't cover your own buy-in of **{format_coins(buy_in)}**.")
    res = economy.escrow_state_write(guild_id, NS, t.state_key(channel_id),
                                     expect_version=None, new_state=game.to_dict())
    if not res.get("ok"):
        raise _WriteFailed(res.get("error", "db"))
    starts = int(now + t.LOBBY_SECONDS)
    return Result(_clip(
        f"⚰️ **A TONTINE OPENS.** <@{user_id}> puts up **{format_coins(buy_in)}** a head.\n"
        f"Sign in blood with `/tontine join` (or `!tontine join`) in this channel — "
        f"{t.MIN_PLAYERS} to {t.MAX_PLAYERS} souls. No coins move until it begins: "
        f"<t:{starts}:R>, or sooner if <@{user_id}> runs `/tontine begin`.\n"
        f"Once it's sealed, every survivor must `/tontine pulse` at least every 24h from "
        f"any channel or die. Last one alive takes the pot, minus a {t.RAKE_PCT}% house rake."))


def join_lobby(guild_id: int, channel_id: int, user_id: int, now: float) -> Result:
    return _guarded(_join_lobby, guild_id, channel_id, user_id, now)


def _join_lobby(guild_id, channel_id, user_id, now) -> Result:
    if economy.is_memorial(user_id):
        return _err(MEMORIAL_MSG)
    game = load_game(guild_id, channel_id)
    if game is None:
        return _err("There's no tontine in this channel. Open one with `/tontine start`.")
    if game.phase == "lobby" and user_id not in game.players:
        if t.count_active(guild_games(guild_id), user_id) >= t.MAX_ACTIVE_PER_USER:
            return _err(f"You're already in {t.MAX_ACTIVE_PER_USER} tontines. "
                        f"Die in one first.")
        if economy.get_coins(guild_id, user_id) < game.buy_in:
            return _err(f"The buy-in is **{format_coins(game.buy_in)}** and your wallet "
                        f"can't cover it. Coins are taken when it begins.")
    try:
        t.join(game, user_id, now)
    except t.TontineError as e:
        return _err(str(e))
    _save(game)
    return Result(_clip(
        f"🩸 <@{user_id}> signs the pact. {len(game.players)}/{t.MAX_PLAYERS} souls "
        f"at **{format_coins(game.buy_in)}** a head."))


def leave_lobby(guild_id: int, channel_id: int, user_id: int, now: float) -> Result:
    return _guarded(_leave_lobby, guild_id, channel_id, user_id, now)


def _leave_lobby(guild_id, channel_id, user_id, now) -> Result:
    game = load_game(guild_id, channel_id)
    if game is None:
        return _err("There's no tontine in this channel.")
    try:
        dissolve = t.leave(game, user_id)
    except t.TontineError as e:
        return _err(str(e))
    if dissolve:
        _delete(game)
        return Result(f"🚪 <@{user_id}> walked out of their own tontine. The lobby is "
                      f"dissolved — nobody had paid anything yet.")
    _save(game)
    return Result(f"🚪 <@{user_id}> lost their nerve and left the lobby. "
                  f"{len(game.players)} still signed.")


def begin_game(guild_id: int, channel_id: int, user_id: int, now: float) -> Result:
    """The creator's `/tontine begin`."""
    return _guarded(_begin_cmd, guild_id, channel_id, user_id, now)


def _begin_cmd(guild_id, channel_id, user_id, now) -> Result:
    game = load_game(guild_id, channel_id)
    if game is None:
        return _err("There's no tontine in this channel.")
    if game.phase != "lobby":
        return _err("The pact is already sealed.")
    if user_id != game.creator_id:
        return _err(f"Only <@{game.creator_id}> can seal this pact. It auto-starts "
                    f"<t:{int(game.created_at + t.LOBBY_SECONDS)}:R>.")
    if len(game.players) < t.MIN_PLAYERS:
        return _err(f"Only {len(game.players)} signed — a tontine needs at least "
                    f"{t.MIN_PLAYERS}. Round up more victims.")
    return _begin(game, now)


def _begin(game: t.Game, now: float) -> Result:
    """Charge the lobby and seal the pact (manual or automatic). On too_few
    the lobby is deleted — it held no money, so there is nothing to refund."""
    gid, cid = game.guild_id, game.channel_id

    def build_state(paid_ids):
        sealed = t.Game.from_dict(game.to_dict())
        t.begin(sealed, paid_ids, now)
        return sealed.to_dict()

    res = economy.escrow_begin(gid, NS, t.state_key(cid), t.pot_key(gid, cid), game.buy_in,
                               list(game.players), expect_version=game.version,
                               min_payers=t.MIN_PLAYERS, build_state=build_state)
    skipped = res.get("skipped") or {}
    skip_lines = [f"• <@{u}> {_SKIP_REASONS.get(r, r)}" for u, r in skipped.items()]
    if len(skip_lines) > 10:
        skip_lines = skip_lines[:10] + [f"…and {len(skipped) - 10} more"]
    if res.get("ok"):
        paid = res["paid"]
        lines = [
            f"⚰️ **THE PACT IS SEALED** in <#{cid}>. {len(paid)} souls paid "
            f"**{format_coins(game.buy_in)}** each — the pot is **{format_coins(res['pot'])}**.",
            f"Players: {_mentions(paid, limit=t.MAX_PLAYERS)}",
            f"**The rule:** `/tontine pulse` (or `!pulse`) at least every 24h, from any channel, "
            f"or you die. Last one alive takes the pot minus a {t.RAKE_PCT}% house rake; "
            f"the living can unanimously `/tontine split` instead.",
        ]
        if skip_lines:
            lines.append("Dropped at the door:\n" + "\n".join(skip_lines))
        return Result(_clip("\n".join(lines)))
    err = res.get("error")
    if err == "too_few":
        _delete(game)
        lines = [f"🪦 The tontine in <#{cid}> never got off the ground — fewer than "
                 f"{t.MIN_PLAYERS} could pay. The lobby is dissolved; nobody was charged."]
        if skip_lines:
            lines.append("\n".join(skip_lines))
        return Result(_clip("\n".join(lines)))
    if err == "stale":
        raise _WriteFailed("stale")
    if err == "pot_full":
        return _err("That pot wouldn't fit in the coffin. Nobody was charged.")
    logger.warning("tontine: begin %s/%s failed: %s", gid, cid, err)
    return _err(TRY_AGAIN)


# ---- running ----------------------------------------------------------------

def pulse_all(guild_id: int, user_id: int, now: float, connected: bool = True) -> Result:
    """Refresh every running tontine in the guild where user_id is alive.
    No channel, no jail gate — survival can't be held hostage by a channel."""
    lines, notices = [], []
    for game in guild_games(guild_id):
        if game.phase != "running":
            continue
        p = game.players.get(user_id)
        if p is None or not p.alive:
            continue
        try:
            line, more = _with_retry(_pulse_one, guild_id, game.channel_id, user_id,
                                     now, connected)
        except _WriteFailed as e:
            logger.warning("tontine: pulse write failed: %s", e.error)
            line, more = f"⚠️ <#{game.channel_id}> — {TRY_AGAIN}", []
        if line:
            lines.append(line)
        notices.extend(more)
    if not lines:
        return Result("You're not alive in any tontine here. Nothing to pulse.",
                      ephemeral=True, notices=notices)
    return Result(_clip("🫀 **Pulse.**\n" + "\n".join(lines)), ephemeral=True, notices=notices)


def _pulse_one(guild_id, channel_id, user_id, now, connected):
    game = load_game(guild_id, channel_id)
    if game is None or game.phase != "running" or user_id not in game.players:
        return None, []
    t.apply_grace(game, now, connected)
    try:
        events = t.pulse(game, user_id, now)
        line = (f"• <#{channel_id}> — still kicking. Next deadline "
                f"<t:{int(t.deadline(game.players[user_id]))}:R>.")
    except t.TontineError as e:
        events = getattr(e, "events", [])
        p = game.players[user_id]
        if not p.alive:
            line = f"• <#{channel_id}> — ☠️ too late, you died <t:{int(p.died_at)}:R>."
        else:
            line = f"• <#{channel_id}> — {e}"
    _save(game)
    return line, _death_notices(game, events) + _finish_if_over(game, events)


def vote_split(guild_id: int, channel_id: int, user_id: int, now: float,
               connected: bool = True) -> Result:
    """Toggle user_id's split vote in one tontine (revocable until it fires)."""
    return _guarded(_vote_split, guild_id, channel_id, user_id, now, connected)


def _vote_split(guild_id, channel_id, user_id, now, connected) -> Result:
    game = load_game(guild_id, channel_id)
    if game is None:
        return _err("That tontine doesn't exist anymore.")
    if game.phase != "running":
        return _err("The tontine hasn't begun.")
    t.apply_grace(game, now, connected)
    p = game.players.get(user_id)
    yes = not (p.vote_split if p else False)
    error = None
    try:
        events = t.vote(game, user_id, yes, now)
    except t.TontineError as e:
        events, error = getattr(e, "events", []), str(e)
    _save(game)
    notices = _death_notices(game, events) + _finish_if_over(game, events)
    if error:
        return Result(error, ok=False, ephemeral=True, notices=notices)
    if any(ev.kind == "split" for ev in events):
        text = f"✋ Your vote made it unanimous — the tontine in <#{channel_id}> splits."
    else:
        alive = t.living(game)
        votes = sum(1 for u in alive if game.players[u].vote_split)
        text = (f"✋ You vote to split <#{channel_id}>. " if yes
                else f"✊ You withdraw your split vote in <#{channel_id}>. ")
        text += f"{votes}/{len(alive)} of the living want to split."
    return Result(text, ephemeral=True, notices=notices)


def status_text(guild_id: int, channel_id: int, now: float, connected: bool = True) -> str:
    """Status as of `now`: grace and reap are projected on a copy (nothing is
    written), so the board never shows a dead player as alive."""
    game = load_game(guild_id, channel_id)
    if game is None:
        return "There's no tontine there."
    view = t.Game.from_dict(game.to_dict())
    if view.phase == "running":
        t.apply_grace(view, now, connected)
        t.reap(view, now)
    return render_status(view, now)


def resolve_target(guild_id: int, user_id: int, here_channel_id: int | None,
                   choice: str | None) -> tuple[int | None, str | None]:
    """Pick the tontine a split/status refers to: the explicit choice (a
    channel id or mention), else this channel's, else the caller's only one."""
    games = guild_games(guild_id)
    by_channel = {g.channel_id: g for g in games}
    if choice:
        raw = choice.strip().lstrip("<#").rstrip(">")
        try:
            cid = int(raw)
        except ValueError:
            return None, "Pick a tontine from the list."
        if cid not in by_channel:
            return None, "There's no tontine there."
        return cid, None
    if here_channel_id in by_channel:
        return here_channel_id, None
    mine = [g.channel_id for g in games if user_id in g.players]
    if len(mine) == 1:
        return mine[0], None
    if not mine:
        return None, "There's no tontine in this channel, and you're not in one."
    return None, ("You're in several tontines — pick one: "
                  + ", ".join(f"<#{c}>" for c in mine[:10]))


# ---- sweep ------------------------------------------------------------------

def sweep_one(guild_id: int, key: str, now: float, connected: bool) -> list[Notice]:
    """One sweep step for one stored game. Disconnected sweeps do nothing at
    all: reaping while the bot is offline would kill people for downtime
    before the grace for it can be granted."""
    if not connected:
        return []
    return _with_retry(_sweep_one, guild_id, key, now)


def _sweep_one(guild_id, key, now) -> list[Notice]:
    game = _parse(economy.escrow_state_read(guild_id, NS, key))
    if game is None:
        return []
    if t.state_key(game.channel_id) != key:
        logger.error("tontine: state %s/%s names channel %s", guild_id, key, game.channel_id)
        return []
    cid = game.channel_id
    if game.phase == "lobby":
        if not t.lobby_expired(game, now):
            return []
        if len(game.players) < t.MIN_PLAYERS:
            _delete(game)
            return [Notice(cid, f"🪦 The tontine lobby in <#{cid}> went cold with only "
                                f"{len(game.players)} signed. Dissolved; nobody was charged.")]
        res = _begin(game, now)
        return [Notice(cid, res.text)]
    if game.phase != "running":
        return []
    if economy.escrow_balance(guild_id, t.pot_key(guild_id, cid)) <= 0:
        # Orphan: the pot is gone (an admin wipe, say). There is nothing to
        # pay; drop the state. The pot_key guard refuses if coins do exist.
        logger.warning("tontine: running game %s/%s has no pot; removing its state",
                       guild_id, cid)
        _delete(game)
        return []
    t.apply_grace(game, now, True)
    events = t.reap(game, now)
    warned = t.warnings_due(game, now)
    _save(game)
    notices = _death_notices(game, events)
    notices += [_warning_notice(game, uid) for uid in warned]
    notices += _finish_if_over(game, events)
    return notices


# ---- the cog ----------------------------------------------------------------

class Tontine(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}
        self._connected = False

    async def cog_load(self):
        if not self._sweep.is_running():
            self._sweep.start()

    async def cog_unload(self):
        if self._sweep.is_running():
            self._sweep.cancel()

    def _lock(self, guild_id: int) -> asyncio.Lock:
        return self._locks.setdefault(guild_id, asyncio.Lock())

    def _is_connected(self) -> bool:
        return self._connected and self.bot.is_ready() and not self.bot.is_closed()

    @commands.Cog.listener()
    async def on_ready(self):
        self._connected = True
        logger.info("The Tontine loaded.")

    @commands.Cog.listener()
    async def on_connect(self):
        self._connected = True

    @commands.Cog.listener()
    async def on_resumed(self):
        self._connected = True

    @commands.Cog.listener()
    async def on_disconnect(self):
        self._connected = False

    # --- plumbing ---

    def _find_channel(self, guild: discord.Guild):
        """Same resolution as taxes: #game-spam, then admin, then system."""
        ch = discord.utils.get(guild.text_channels, name=economy.TAX_CHANNEL_NAME)
        if ch:
            return ch
        ch = guild.get_channel(ADMIN_CHANNEL_ID)
        if isinstance(ch, discord.TextChannel):
            return ch
        return guild.system_channel

    async def _announce(self, guild_id: int, notices: list[Notice]):
        """Best effort, after the money has moved. Never raises."""
        guild = self.bot.get_guild(guild_id)
        if guild is None:
            return
        for n in notices:
            if n.ping:
                target = guild.get_member(n.ping) or discord.Object(id=n.ping)
                allowed = discord.AllowedMentions(users=[target])
            else:
                allowed = discord.AllowedMentions.none()
            ch = guild.get_channel_or_thread(n.channel_id)
            if ch is not None and hasattr(ch, "send"):
                try:
                    await ch.send(n.text, allowed_mentions=allowed)
                    continue
                except (discord.HTTPException, discord.ClientException):
                    pass
            fallback = self._find_channel(guild)
            if fallback is None or fallback == ch:
                logger.warning("tontine: no channel for a notice in guild %s", guild_id)
                continue
            try:
                await fallback.send(n.text, allowed_mentions=allowed)
            except (discord.HTTPException, discord.ClientException) as e:
                logger.warning("tontine: couldn't announce in guild %s: %s", guild_id, e)

    @staticmethod
    async def _reply(src, text: str, ephemeral: bool = False):
        allowed = discord.AllowedMentions.none()
        if isinstance(src, discord.Interaction):
            if src.response.is_done():
                await src.followup.send(text, ephemeral=ephemeral, allowed_mentions=allowed)
            else:
                await src.response.send_message(text, ephemeral=ephemeral,
                                                 allowed_mentions=allowed)
        else:
            await src.send(text, allowed_mentions=allowed)

    async def _run(self, src, guild_id: int, fn, *args):
        """Run one module-level step under the guild lock; reply and announce
        only after the lock is released and the money has moved."""
        async with self._lock(guild_id):
            result: Result = fn(*args)
        await self._reply(src, result.text, result.ephemeral)
        await self._announce(guild_id, result.notices)

    @staticmethod
    def _who(src):
        return src.user if isinstance(src, discord.Interaction) else src.author

    async def _guild_or_refuse(self, src):
        if src.guild is None:
            await self._reply(src, "Server only.", ephemeral=True)
            return None
        return src.guild

    # --- commands ---

    async def _start(self, src, buy_in: str):
        channel = src.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await self._reply(src, "A tontine needs a text channel or thread to haunt.",
                              ephemeral=True)
            return
        start = await casino_prelude(src, buy_in, collect=False,
                                     zero_msg="A free tontine is just a group chat. Name a buy-in.")
        if start is None:
            return
        await self._run(src, start.guild.id, start_lobby, start.guild.id, channel.id,
                        start.user.id, start.bet, time.time())

    async def _join(self, src):
        start = await casino_prelude(src, None)
        if start is None:
            return
        await self._run(src, start.guild.id, join_lobby, start.guild.id, src.channel.id,
                        start.user.id, time.time())

    async def _leave(self, src):
        guild = await self._guild_or_refuse(src)
        if guild:
            await self._run(src, guild.id, leave_lobby, guild.id, src.channel.id,
                            self._who(src).id, time.time())

    async def _begin(self, src):
        guild = await self._guild_or_refuse(src)
        if guild:
            await self._run(src, guild.id, begin_game, guild.id, src.channel.id,
                            self._who(src).id, time.time())

    async def _pulse(self, src):
        guild = await self._guild_or_refuse(src)
        if guild:
            # Ephemeral on slash; prefix replies can't be (deadlines are no secret).
            await self._run(src, guild.id, pulse_all, guild.id, self._who(src).id,
                            time.time(), True)

    async def _split(self, src, choice: str | None):
        guild = await self._guild_or_refuse(src)
        if not guild:
            return
        uid = self._who(src).id
        async with self._lock(guild.id):
            cid, err = resolve_target(guild.id, uid, src.channel.id, choice)
            result = (_err(err) if cid is None
                      else vote_split(guild.id, cid, uid, time.time(), True))
        await self._reply(src, result.text, ephemeral=True)
        await self._announce(guild.id, result.notices)

    async def _status(self, src, choice: str | None):
        guild = await self._guild_or_refuse(src)
        if not guild:
            return
        async with self._lock(guild.id):
            cid, err = resolve_target(guild.id, self._who(src).id, src.channel.id, choice)
            text = err if cid is None else status_text(guild.id, cid, time.time(), True)
        await self._reply(src, text, ephemeral=cid is None)

    async def _tontine_autocomplete(self, interaction: discord.Interaction,
                                    current: str) -> list[app_commands.Choice[str]]:
        if interaction.guild is None:
            return []
        needle = (current or "").lower()
        out = []
        for game in guild_games(interaction.guild.id):
            if interaction.user.id not in game.players:
                continue
            ch = interaction.guild.get_channel_or_thread(game.channel_id)
            name = f"#{ch.name}" if ch else f"channel {game.channel_id}"
            if game.phase == "lobby":
                label = f"{name} — lobby, buy-in {format_coins(game.buy_in)}"
            else:
                pot = economy.escrow_balance(interaction.guild.id,
                                             t.pot_key(interaction.guild.id, game.channel_id))
                label = f"{name} — pot {format_coins(pot)}"
            if needle and needle not in label.lower():
                continue
            out.append(app_commands.Choice(name=label[:100], value=str(game.channel_id)))
        return out[:25]

    # --- prefix ---

    @commands.group(name="tontine", invoke_without_command=True)
    @commands.guild_only()
    async def tontine_prefix(self, ctx, tontine: str = None):
        """Bare `!tontine` shows this channel's tontine (or yours)."""
        await self._status(ctx, tontine)

    @tontine_prefix.command(name="start")
    async def start_prefix(self, ctx, buy_in: str):
        await self._start(ctx, buy_in)

    @start_prefix.error
    async def start_prefix_error(self, ctx, error):
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(f"Usage: `!tontine start <buy_in>` — at least "
                           f"{format_coins(t.MIN_BUY_IN)}; supports 1k, 5m, all, half, 50%.")
        else:
            raise error

    @tontine_prefix.command(name="join")
    async def join_prefix(self, ctx):
        await self._join(ctx)

    @tontine_prefix.command(name="leave")
    async def leave_prefix(self, ctx):
        await self._leave(ctx)

    @tontine_prefix.command(name="begin")
    async def begin_prefix(self, ctx):
        await self._begin(ctx)

    @tontine_prefix.command(name="pulse")
    async def pulse_sub_prefix(self, ctx):
        await self._pulse(ctx)

    @tontine_prefix.command(name="split")
    async def split_prefix(self, ctx, tontine: str = None):
        await self._split(ctx, tontine)

    @tontine_prefix.command(name="status")
    async def status_prefix(self, ctx, tontine: str = None):
        await self._status(ctx, tontine)

    @commands.command(name="pulse")
    @commands.guild_only()
    async def pulse_prefix(self, ctx):
        await self._pulse(ctx)

    # --- slash ---

    tontine_group = app_commands.Group(
        name="tontine", description="The Tontine — last one alive takes the pot", guild_only=True)

    @tontine_group.command(name="start", description="Open a tontine lobby in this channel")
    @app_commands.describe(buy_in="Coins per head — supports 1k, 5m, all, half, 50%")
    async def start_slash(self, interaction: discord.Interaction, buy_in: str):
        await self._start(interaction, buy_in)

    @tontine_group.command(name="join", description="Sign this channel's tontine lobby")
    async def join_slash(self, interaction: discord.Interaction):
        await self._join(interaction)

    @tontine_group.command(name="leave", description="Leave this channel's tontine lobby")
    async def leave_slash(self, interaction: discord.Interaction):
        await self._leave(interaction)

    @tontine_group.command(name="begin", description="Seal the pact now (creator only)")
    async def begin_slash(self, interaction: discord.Interaction):
        await self._begin(interaction)

    @tontine_group.command(name="pulse",
                           description="Prove you're alive in every tontine you're in (any channel)")
    async def pulse_slash(self, interaction: discord.Interaction):
        await self._pulse(interaction)

    @tontine_group.command(name="split", description="Toggle your vote to split the pot")
    @app_commands.describe(tontine="Which tontine (default: this channel's, or your only one)")
    @app_commands.autocomplete(tontine=_tontine_autocomplete)
    async def split_slash(self, interaction: discord.Interaction, tontine: str = None):
        await self._split(interaction, tontine)

    @tontine_group.command(name="status", description="Who's alive, who's dead, and the pot")
    @app_commands.describe(tontine="Which tontine (default: this channel's, or your only one)")
    @app_commands.autocomplete(tontine=_tontine_autocomplete)
    async def status_slash(self, interaction: discord.Interaction, tontine: str = None):
        await self._status(interaction, tontine)

    # --- the reaper ---

    @tasks.loop(seconds=t.SWEEP_INTERVAL)
    async def _sweep(self):
        connected = self._is_connected()
        if not connected:
            return
        for guild_id, key, _state in economy.escrow_state_all(NS):
            try:
                async with self._lock(guild_id):
                    notices = sweep_one(guild_id, key, time.time(), connected)
                await self._announce(guild_id, notices)
            except Exception:
                logger.exception("tontine: sweep failed for %s/%s", guild_id, key)

    @_sweep.before_loop
    async def _before_sweep(self):
        await self.bot.wait_until_ready()
        self._connected = True


async def setup(bot):
    await bot.add_cog(Tontine(bot))

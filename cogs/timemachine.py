import discord
from discord.ext import commands
from discord import app_commands
import random
import logging

from economy import get_coins, casino_payout, record_game
from game_common import (short_payout_note,
    StakeView, casino_prelude, scale, refund_stake, prestige_trailer,
    format_coins,
)
from butterfly import Timeline, LENGTH, REWINDS, best_move

logger = logging.getLogger(__name__)

GAME_KEY = "timemachine"

REWIND_QUIPS = [
    "Whoa. Déjà vu. Also, why is there a gator in my truck?",
    "The machine smells like burnt hair and regret. Normal.",
    "I changed one thing and now the flamingo is a senator.",
    "Butterfly effect? I stepped on a whole swarm of 'em and I feel great.",
    "Relax, the paradox is only illegal in the other forty-nine states.",
    "Rewound so hard my mullet grew back.",
    "Time is a flat circle and I am a flat tire. Let's go again.",
    "Somewhere a 1987 cop is very confused and slightly aroused. Moving on.",
    "I did a time crime and I'd do it again, probably drunk.",
]


# ---- module-level helpers (no Discord client needed) --------------------------

def settle_trip(guild_id: int, user_id: int, bet: int, timeline: Timeline) -> tuple[int, int]:
    """Pay out a locked timeline. Returns (requested, paid)."""
    if not timeline.locked:
        raise ValueError("timeline must be locked before settling")
    requested = scale(bet, timeline.multiplier)
    paid = casino_payout(guild_id, user_id, requested) if requested > 0 else 0
    record_game(guild_id, user_id, GAME_KEY, won=paid > bet)
    return requested, paid


def _mult(x) -> str:
    return f"{float(x):g}"


def _advice(events, rewinds_left: int) -> str:
    pos, ev = best_move(events, rewinds_left)
    if pos is None:
        return f"🧠 Time machine's AI: lock it in (×{float(ev):.2f})"
    return f"🧠 Time machine's AI: rewind to #{pos} (EV ×{float(ev):.2f})"


def _result_text(view: "TimeMachineView", requested: int, paid: int) -> str:
    bet = view.bet
    if paid > bet:
        text = (f"🏝️ **You made it back rich.** Paid **{format_coins(paid)}** "
                f"(net **{format_coins(paid - bet, signed=True)}**)")
        text += short_payout_note(view.guild_id, view.user_id, requested, paid)
    elif paid > 0:
        text = (f"🥴 **You made it back. Mostly.** Paid **{format_coins(paid)}** "
                f"(net **{format_coins(paid - bet, signed=True)}**)")
        text += short_payout_note(view.guild_id, view.user_id, requested, paid)
    else:
        text = f"🐊 **Eaten in every timeline that mattered.** The house keeps your **{format_coins(bet)}**."
    text += f"\nBalance: **{format_coins(get_coins(view.guild_id, view.user_id))}**"
    text += prestige_trailer(view.guild_id, view.user_id)
    _pos, ev = best_move(view.first_events, REWINDS)
    text += f"\n-# Perfect play from your first timeline was worth ×{float(ev):.2f} on average."
    return text


# ---- view ---------------------------------------------------------------------

class RewindButton(discord.ui.Button):
    def __init__(self, position: int):
        super().__init__(style=discord.ButtonStyle.primary, label=f"⏪ {position}",
                         row=0 if position <= 3 else 1)
        self.position = position

    async def callback(self, interaction: discord.Interaction):
        await self.view.act(interaction, "rewind", self.position)


class LockButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.success, label="🔒 Lock it in", row=2)

    async def callback(self, interaction: discord.Interaction):
        await self.view.act(interaction, "lock", None)


class TimeMachineView(StakeView):
    def __init__(self, guild_id, user_id, user_name, bet, timeline: Timeline | None = None):
        super().__init__(guild_id, user_id, bet)
        self.user_name = user_name
        self.timeline = timeline if timeline is not None else Timeline()
        self.first_events = list(self.timeline.events)
        self.last_quip: str | None = None
        self.rebuild()

    def rebuild(self):
        self.clear_items()
        tl = self.timeline
        disabled = tl.locked or self.is_settled()
        for i in range(1, LENGTH + 1):
            btn = RewindButton(i)
            btn.disabled = disabled or tl.rewinds_left <= 0
            self.add_item(btn)
        lock = LockButton()
        lock.disabled = disabled
        self.add_item(lock)

    def _disable(self):
        for child in self.children:
            child.disabled = True

    def render(self, footer: str | None = None) -> str:
        tl = self.timeline
        lines = [f"⏪ **{self.user_name}'s trip in Florida Man's time machine** — bet **{format_coins(self.bet)}**"]
        if not tl.history:
            lines.append("-# Your whole timeline is below. Rewind to any event and everything from there "
                         f"on re-rolls. {REWINDS} rewinds. Product of all six is your multiplier.")
        rerolled = tl.history[-1][0] if tl.history else None
        for i, e in enumerate(tl.events, 1):
            mark = " 🦋" if rerolled is not None and i >= rerolled else ""
            lines.append(f"**{i}.** {e.emoji} ×{_mult(e.mult)} — {e.text}{mark}")
        lines.append(f"Timeline value **×{_mult(tl.multiplier)}** · worth "
                     f"**{format_coins(scale(self.bet, tl.multiplier))}** · rewinds left **{tl.rewinds_left}**")
        if not tl.locked:
            lines.append(_advice(tl.events, tl.rewinds_left))
        if tl.history:
            pos, old, new = tl.history[-1]
            lines.append(f"-# Rewound to #{pos}: ×{_mult(old)} → ×{_mult(new)}")
            if self.last_quip and not tl.locked:
                lines.append(f'*"{self.last_quip}"*')
        if footer:
            lines.append(footer)
        return "\n".join(lines)[:1900]

    # -- settlement --

    def _finish(self, header: str = "") -> str:
        requested, paid = settle_trip(self.guild_id, self.user_id, self.bet, self.timeline)
        self._disable()
        return self.render(header + _result_text(self, requested, paid))

    async def on_abandon(self) -> str:
        # No refund ever: that would be a free walk-away from a dead timeline.
        # The autopilot plays the perfect move until it would lock.
        tl = self.timeline
        while not tl.locked and tl.rewinds_left > 0:
            pos, _ev = best_move(tl.events, tl.rewinds_left)
            if pos is None:
                break
            tl.rewind(pos)
        tl.lock()
        header = "⏰ **You fell asleep at the controls.** The autopilot finished the trip.\n"
        return self._finish(header)

    # -- clicks --

    async def act(self, interaction: discord.Interaction, action: str, position: int | None):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Not your timeline.", ephemeral=True)
            return
        tl = self.timeline
        if self.is_settled() or tl.locked:
            await interaction.response.defer()
            return
        try:
            if action == "rewind":
                tl.rewind(position)
                self.last_quip = random.choice(REWIND_QUIPS)
                if tl.rewinds_left <= 0:
                    tl.lock()
            else:
                tl.lock()
        except ValueError:
            await interaction.response.defer()
            return

        if not tl.locked:
            self.rebuild()
            await interaction.response.edit_message(content=self.render(), view=self)
            return
        if not self.settle():
            await interaction.response.defer()
            return
        self.rebuild()
        content = self._finish()
        await interaction.response.edit_message(content=content, view=self)


# ---- cog ----------------------------------------------------------------------

class TimeMachine(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info("Florida Man's Time Machine loaded.")

    async def _start(self, ctx_or_interaction, bet: str):
        start = await casino_prelude(ctx_or_interaction, bet,
                                     zero_msg="The time machine runs on coins, genius.")
        if start is None:
            return
        try:
            view = TimeMachineView(start.guild.id, start.user.id, start.user.display_name, start.bet)
            view.message = await start.reply(view.render(), view=view)
        except BaseException:
            # Stake was collected but the board never went up: give it back.
            try:
                refund_stake(start.guild.id, start.user.id, start.bet)
            except Exception:
                logger.exception("timemachine: refund after failed start failed")
            raise

    @commands.command(name="timemachine", aliases=["tm", "floridaman"])
    @commands.guild_only()
    async def timemachine_prefix(self, ctx, bet: str):
        await self._start(ctx, bet)

    @app_commands.command(name="timemachine", description="Rewind Florida Man's timeline. Two rewinds, six events.")
    @app_commands.describe(bet="Coins to risk — supports 1k, 5m, all, half, 50%")
    async def timemachine_slash(self, interaction: discord.Interaction, bet: str):
        await self._start(interaction, bet)


async def setup(bot):
    await bot.add_cog(TimeMachine(bot))

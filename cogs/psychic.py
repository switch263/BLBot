import discord
from discord.ext import commands
from discord import app_commands
import random
import logging

from economy import get_coins, casino_payout, record_game, kv_get, kv_set, kv_incr
from game_common import StakeView, casino_prelude, scale, refund_stake, prestige_trailer, format_coins
from mindreader import (
    Profile, Reading, describe_tell, hunch_budget,
    ROUNDS, LEFT, RIGHT, ARROWS, PAYTABLE, PROFIT_AT,
)

logger = logging.getLogger(__name__)

GAME_KEY = "psychic"
_KV_NS = "psychic"
_KV_PROFILE = "profile"
_KV_TAKE = "house_take"

BUSY_MSG = "Madame Brenda only reads one palm at a time. Finish your other reading."

READ_QUIPS = [
    "Saw that coming from the parking lot.",
    "You think loud. Anyone ever tell you that?",
    "Honey, a goldfish has more mystery.",
    "I didn't even need the cards for that one.",
    "You're a pamphlet. I read you in the waiting room.",
    "That's the same button a coward presses.",
    "Predictable. Like a microwave burrito — cold in the middle.",
    "My cat called that one, and my cat is dead.",
    "You blinked before you clicked. Everybody does.",
    "Free tip: stop doing what you were about to do.",
]
SLIP_QUIPS = [
    "...The spirits are buffering.",
    "Lucky. That was luck. I know luck when it robs me.",
    "Mercury is in retrograde and so is my patience.",
    "Hm. Do that again. No — don't.",
    "The incense is interfering. Nobody move.",
    "I let you have that one. For morale.",
    "Who taught you that? Was it the other psychic? The one by the Arby's?",
    "My third eye has a floater. Doesn't count.",
    "Fine. Enjoy it. It's deductible for me anyway.",
    "You're not unpredictable, you're just confused. Different thing.",
]
FOLDER_SLAM_QUIP = 'She slams your folder shut. "Fine. FINE. I\'ll guess."'


# ---- module-level helpers (no Discord client needed) --------------------------

def load_profile(guild_id: int, user_id: int) -> Profile:
    return Profile.from_json(kv_get(guild_id, user_id, _KV_NS, _KV_PROFILE))


def house_take(guild_id: int, user_id: int) -> int:
    return int(kv_get(guild_id, user_id, _KV_NS, _KV_TAKE, 0) or 0)


def settle_reading(guild_id: int, user_id: int, bet: int, reading: Reading) -> tuple[int, int]:
    """Pay out a finished (or forfeited) reading and persist what Brenda
    learned. Returns (requested, paid)."""
    reading.finish()
    requested = scale(bet, reading.multiplier)
    paid = casino_payout(guild_id, user_id, requested) if requested > 0 else 0
    record_game(guild_id, user_id, GAME_KEY, won=paid > bet)
    kv_incr(guild_id, user_id, _KV_NS, _KV_TAKE, bet - paid)  # may go negative
    kv_set(guild_id, user_id, _KV_NS, _KV_PROFILE, reading.profile.to_json())
    return requested, paid


def _result_footer(view: "PsychicView", requested: int, paid: int) -> str:
    reading, bet = view.reading, view.bet
    slips, mult = reading.slips, reading.multiplier
    if slips == ROUNDS:
        text = "🏆 **UNREADABLE.** Fifteen for fifteen. Brenda is taking down her sign."
    elif mult > 1:
        text = f"💨 **You slipped her {slips} times** — **{mult:g}×**."
    elif mult > 0:
        text = f"🥴 **{slips} slips.** She hands back some of it out of pity — **{mult:g}×**."
    else:
        text = f"👁️ **Read like a menu.** {slips} slips. Brenda keeps the **{format_coins(bet)}**."
    if paid > 0:
        text += f" Paid **{format_coins(paid)}** (net **{format_coins(paid - bet, signed=True)}**)."
        if paid < requested:
            text += f" *(house was short — owed {format_coins(requested)})*"
    text += f"\nBalance: **{format_coins(get_coins(view.guild_id, view.user_id))}**"
    return text + prestige_trailer(view.guild_id, view.user_id)


# ---- view ---------------------------------------------------------------------

class PressButton(discord.ui.Button):
    def __init__(self, label: str, emoji: str, press: str):
        super().__init__(style=discord.ButtonStyle.primary, label=label, emoji=emoji, row=0)
        self.press = press

    async def callback(self, interaction: discord.Interaction):
        await self.view.cog._press(interaction, self.view, self.press)


class PsychicView(StakeView):
    def __init__(self, cog, guild_id, user_id, user_name, bet, reading: Reading):
        super().__init__(guild_id, user_id, bet)
        self.cog = cog
        self.user_name = user_name
        self.reading = reading
        self.last_round = None
        self.last_quip: str | None = None
        self.was_trusting = reading.trusting_hunches
        self.add_item(PressButton("LEFT", ARROWS[LEFT], LEFT))
        self.add_item(PressButton("RIGHT", ARROWS[RIGHT], RIGHT))

    def _disable(self):
        for child in self.children:
            child.disabled = True

    async def on_abandon(self) -> str:
        reading = self.reading
        try:
            if len(reading.rounds) == 0:
                return self.cog._render(self, refund_stake(self.guild_id, self.user_id, self.bet))
            reading.forfeit()
            requested, paid = settle_reading(self.guild_id, self.user_id, self.bet, reading)
            footer = ("⏰ **You walked out mid-reading.** Brenda keeps the unplayed rounds.\n"
                      + _result_footer(self, requested, paid))
            return self.cog._render(self, footer)
        finally:
            self.cog._active.discard((self.guild_id, self.user_id))


# ---- cog ----------------------------------------------------------------------

class Psychic(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._active: set[tuple[int, int]] = set()

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info("Madame Brenda loaded.")

    def _gate(self, guild_id: int, user_id: int) -> str | None:
        return BUSY_MSG if (guild_id, user_id) in self._active else None

    def _render(self, view: PsychicView, footer: str | None = None) -> str:
        reading = view.reading
        played = len(reading.rounds)
        track = "".join(
            "👁️" if r.read else "💨" for r in reading.rounds
        ) + ("🚪" if reading.forfeited else "▫️") * (ROUNDS - played)
        first = played == 0 and not reading.done

        lines = [f"🔮 **{view.user_name}'s reading with Madame Brenda** — bet **{format_coins(view.bet)}**"]
        if first:
            lines.append(f"-# Slip her {PROFIT_AT}+ times in {ROUNDS} to profit · {ROUNDS}/{ROUNDS} pays "
                         f"{PAYTABLE[ROUNDS]:g}× · she's learned from every button you've ever pressed.")
        lines.append(track)

        if reading.done:
            status = "finished"
        else:
            if reading.slips < PROFIT_AT:
                status = f"need **{PROFIT_AT - reading.slips}** more to profit"
            else:
                status = f"holding **{reading.multiplier:g}×**"
            status += f" · {ROUNDS - played} left"
        lines.append(f"Round **{min(reading.round_no, ROUNDS)}/{ROUNDS}** · Slips **{reading.slips}** · {status}")

        last = view.last_round
        if last is not None:
            verdict = "👁️ **READ.**" if last.read else "💨 **SLIPPED.**"
            lines.append(f"✉️ She wrote {ARROWS[last.envelope.guess]}, you pressed {ARROWS[last.press]} — {verdict}")

        if first:
            if reading.hunches > 0:
                lines.append("🔮 *Brenda opens a thick folder with your name on it.*")
            else:
                lines.append("🪙 *Brenda has nothing on you today. She palms a coin under the table.*")
        elif view.last_quip:
            lines.append(f'*"{view.last_quip}"*' if view.last_quip != FOLDER_SLAM_QUIP else f"*{view.last_quip}*")

        if not reading.done:
            env = reading.seal()
            lines.append(f"-# ✉️ Sealed for this round: `{env.seal}` — she can't change it now.")
        if last is not None:
            lines.append(f'-# Last envelope: sha256("{last.envelope.guess}:{last.envelope.salt}") '
                         f"starts `{last.envelope.seal}` — check her yourself.")
        if footer:
            lines.append(footer)
        return "\n".join(lines)[:1900]

    async def _press(self, interaction: discord.Interaction, view: PsychicView, press: str):
        if interaction.user.id != view.user_id:
            await interaction.response.send_message("Not your reading. Brenda charges per skull.", ephemeral=True)
            return
        reading = view.reading
        if view.is_settled() or reading.done:
            await interaction.response.defer()
            return

        key = (view.guild_id, view.user_id)
        rnd = reading.answer(press)
        view.last_round = rnd
        if view.was_trusting and not reading.trusting_hunches and reading.hunches > 0:
            view.last_quip = FOLDER_SLAM_QUIP
        else:
            view.last_quip = random.choice(READ_QUIPS if rnd.read else SLIP_QUIPS)
        view.was_trusting = reading.trusting_hunches

        if not reading.done:
            reading.seal()  # commit next round's envelope before the board awaits a click
            await interaction.response.edit_message(content=self._render(view), view=view)
            return

        if not view.settle():
            await interaction.response.defer()
            return
        try:
            requested, paid = settle_reading(view.guild_id, view.user_id, view.bet, reading)
            view._disable()
            content = self._render(view, _result_footer(view, requested, paid))
        finally:
            self._active.discard(key)
        await interaction.response.edit_message(content=content, view=view)

    async def _start(self, ctx_or_interaction, bet: str):
        start = await casino_prelude(ctx_or_interaction, bet,
                                     zero_msg="Brenda doesn't do free readings.",
                                     gate=self._gate)
        if start is None:
            return
        key = (start.guild.id, start.user.id)
        self._active.add(key)
        try:
            profile = load_profile(start.guild.id, start.user.id)
            reading = Reading(profile, hunch_budget(house_take(start.guild.id, start.user.id), start.bet))
            view = PsychicView(self, start.guild.id, start.user.id, start.user.display_name, start.bet, reading)
            reading.seal()
            view.message = await start.reply(self._render(view), view=view)
        except BaseException:
            # Stake was collected but the board never went up: give it back.
            self._active.discard(key)
            try:
                refund_stake(start.guild.id, start.user.id, start.bet)
            except Exception:
                logger.exception("psychic: refund after failed start failed")
            raise

    async def _tells(self, ctx_or_interaction, member):
        is_slash = isinstance(ctx_or_interaction, discord.Interaction)
        guild = ctx_or_interaction.guild
        invoker = ctx_or_interaction.user if is_slash else ctx_or_interaction.author

        async def reply(content, **kwargs):
            if is_slash:
                return await ctx_or_interaction.response.send_message(content, **kwargs)
            return await ctx_or_interaction.send(content, **kwargs)

        if not guild:
            await reply("Server only.", **({"ephemeral": True} if is_slash else {}))
            return
        target = member or invoker
        profile = load_profile(guild.id, target.id)
        name = target.display_name
        if profile.games == 0:
            await reply(f"🔮 Brenda has no file on **{name}**. Yet.")
            return
        total = profile.reads + profile.slips
        read_pct = round(100 * profile.reads / total) if total else 0
        lines = [
            f"🔮 **Madame Brenda's file on {name}**",
            f"Readings: **{profile.games}** · read **{profile.reads}** times, "
            f"slipped **{profile.slips}** ({read_pct}% read)",
        ]
        tells = profile.tells(5)
        if tells:
            lines.extend(f"• {describe_tell(t)}" for t in tells)
        else:
            lines.append("• Nothing she can use. Either you're genuinely random or you're flipping a coin, you nerd.")
        await reply("\n".join(lines), allowed_mentions=discord.AllowedMentions.none())

    @commands.command(name="psychic", aliases=["brenda", "mindreader"])
    @commands.guild_only()
    async def psychic_prefix(self, ctx, bet: str):
        await self._start(ctx, bet)

    @app_commands.command(name="psychic", description="Madame Brenda reads your mind. Be unpredictable for 15 presses.")
    @app_commands.describe(bet="Coins to risk — supports 1k, 5m, all, half, 50%")
    async def psychic_slash(self, interaction: discord.Interaction, bet: str):
        await self._start(interaction, bet)

    @commands.command(name="tells")
    @commands.guild_only()
    async def tells_prefix(self, ctx, member: discord.Member = None):
        await self._tells(ctx, member)

    @app_commands.command(name="tells", description="See what Madame Brenda knows about how you press buttons.")
    @app_commands.describe(member="Whose file to read (default: yours)")
    async def tells_slash(self, interaction: discord.Interaction, member: discord.Member | None = None):
        await self._tells(interaction, member)


async def setup(bot):
    await bot.add_cog(Psychic(bot))

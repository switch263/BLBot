import asyncio
import discord
from discord.ext import commands
from discord import app_commands
import logging

import prophecy
from economy import get_coins, casino_payout, record_game
from game_common import StakeView, casino_prelude, scale, refund_stake, prestige_trailer, format_coins, short_payout_note

logger = logging.getLogger(__name__)

GAME_KEY = "prophecy"
NOT_YOURS = "Not your prophecy."
REVEAL_DELAY = 1.0


# ---- module-level helpers (no Discord client needed) --------------------------

def settle_prophecy(guild_id: int, user_id: int, bet: int, keys, nights) -> tuple[int, int]:
    """Pay out a judged prophecy. Returns (requested, paid)."""
    requested = scale(bet, prophecy.multiplier(keys)) if prophecy.fulfilled(keys, nights) else 0
    paid = casino_payout(guild_id, user_id, requested) if requested else 0
    record_game(guild_id, user_id, GAME_KEY, won=paid > bet)
    return requested, paid


def _mult_text(mult) -> str:
    return f"{float(mult):,.2f}"


def render_board(view: "ProphecyView", shown: int | None = None, footer: str | None = None) -> str:
    """The board. `shown` is None while choosing, else how many nights have
    been revealed so far (0..NIGHTS)."""
    keys = view.choice
    lines = [
        f"🪧 **{view.user_name}'s prophecy** — bet **{format_coins(view.bet)}**",
        f"The next {prophecy.NIGHTS} nights are already written. Pick up to {prophecy.MAX_CLAUSES} "
        f"clauses; every one must come true.",
        f"-# 🔒 Sealed: `{view.future.seal}`",
    ]
    if shown is not None:
        prefix = view.future.nights[:shown]
        strip = prophecy.render_nights(prefix) + "▫️" * (prophecy.NIGHTS - shown)
        lines.append(strip)
    for k in keys:
        c = prophecy.CLAUSES[k]
        mark = ""
        if shown is not None:
            st = prophecy.status(k, view.future.nights[:shown])
            mark = {True: "✅ ", False: "❌ ", None: "⏳ "}[st]
        lines.append(f"{mark}{c.emoji} {c.label}")
    if shown is None:
        error = prophecy.validate(keys)
        if error:
            lines.append(f"*{error}*")
        else:
            mult = prophecy.multiplier(keys)
            lines.append(f"Odds **1 in {1 / float(prophecy.probability(keys)):,.1f}** · pays "
                         f"**{_mult_text(mult)}×** · potential **{format_coins(scale(view.bet, mult))}**")
    if footer:
        lines.append(footer)
    return "\n".join(lines)[:1900]


def _result_footer(view: "ProphecyView", requested: int, paid: int) -> str:
    bet = view.bet
    if requested:
        text = (f"🔥 **The prophecy is fulfilled.** Paid **{format_coins(paid)}** "
                f"(net **{format_coins(paid - bet, signed=True)}**)")
        text += short_payout_note(view.guild_id, view.user_id, requested, paid)
    else:
        text = f"🌈 **False prophet.** The crowd keeps your **{format_coins(bet)}**."
    f = view.future
    text += f"\nBalance: **{format_coins(get_coins(view.guild_id, view.user_id))}**"
    text += (f"\n-# Future was {prophecy.bits_of(f.nights)} · salt `{f.salt}` · "
             f"sha256 starts `{f.seal}` — check it.")
    return text + prestige_trailer(view.guild_id, view.user_id)


# ---- view ---------------------------------------------------------------------

class ClauseSelect(discord.ui.Select):
    def __init__(self, chosen=()):
        options = [
            discord.SelectOption(label=c.label, emoji=c.emoji, value=c.key, default=c.key in chosen)
            for c in prophecy.CLAUSES.values()
        ]
        super().__init__(placeholder="Write your prophecy…", min_values=1,
                         max_values=prophecy.MAX_CLAUSES, options=options, row=0)

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        if interaction.user.id != view.user_id:
            await interaction.response.send_message(NOT_YOURS, ephemeral=True)
            return
        if view.is_settled():
            await interaction.response.defer()
            return
        view.choice = list(self.values)
        for opt in self.options:
            opt.default = opt.value in view.choice
        view.proclaim.disabled = prophecy.validate(view.choice) is not None
        await interaction.response.edit_message(content=render_board(view), view=view)


class ProclaimButton(discord.ui.Button):
    def __init__(self):
        super().__init__(style=discord.ButtonStyle.success, label="Proclaim", emoji="📜",
                         disabled=True, row=1)

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        if interaction.user.id != view.user_id:
            await interaction.response.send_message(NOT_YOURS, ephemeral=True)
            return
        if prophecy.validate(view.choice) is not None or not view.settle():
            await interaction.response.defer()
            return
        keys, nights = list(view.choice), view.future.nights
        # Money first, then the show.
        requested, paid = settle_prophecy(view.guild_id, view.user_id, view.bet, keys, nights)
        for child in view.children:
            child.disabled = True
        await interaction.response.edit_message(content=render_board(view, 0), view=view)
        for n in range(1, prophecy.NIGHTS + 1):
            await asyncio.sleep(REVEAL_DELAY)
            footer = _result_footer(view, requested, paid) if n == prophecy.NIGHTS else None
            try:
                await view.message.edit(content=render_board(view, n, footer), view=view)
            except discord.HTTPException:
                pass
        view.stop()


class ProphecyView(StakeView):
    def __init__(self, guild_id, user_id, user_name, bet, future: prophecy.Future):
        super().__init__(guild_id, user_id, bet)
        self.user_name = user_name
        self.future = future
        self.choice: list[str] = []
        self.select = ClauseSelect()
        self.proclaim = ProclaimButton()
        self.add_item(self.select)
        self.add_item(self.proclaim)

    async def on_abandon(self) -> str:
        note = refund_stake(self.guild_id, self.user_id, self.bet)
        return f"{render_board(self)}\n\n{note}"


# ---- cog ----------------------------------------------------------------------

class Prophecy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info("Doomsday Prophet loaded.")

    async def _start(self, ctx_or_interaction, bet: str):
        start = await casino_prelude(ctx_or_interaction, bet,
                                     zero_msg="The prophet doesn't preach for free.")
        if start is None:
            return
        try:
            future = prophecy.roll()
            view = ProphecyView(start.guild.id, start.user.id, start.user.display_name, start.bet, future)
            view.message = await start.reply(render_board(view), view=view)
        except BaseException:
            # Stake was collected but the board never went up: give it back.
            try:
                refund_stake(start.guild.id, start.user.id, start.bet)
            except Exception:
                logger.exception("prophecy: refund after failed start failed")
            raise

    @commands.command(name="prophecy", aliases=["doom", "prophet"])
    @commands.guild_only()
    async def prophecy_prefix(self, ctx, bet: str):
        await self._start(ctx, bet)

    @app_commands.command(name="prophecy", description="Write a prophecy about the next 12 nights. Priced at exact odds.")
    @app_commands.describe(bet="Coins to risk — supports 1k, 5m, all, half, 50%")
    async def prophecy_slash(self, interaction: discord.Interaction, bet: str):
        await self._start(interaction, bet)


async def setup(bot):
    await bot.add_cog(Prophecy(bot))

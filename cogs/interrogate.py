import discord
from discord.ext import commands
from discord import app_commands
import random
import logging

from economy import get_coins, casino_payout, record_game
from game_common import (short_payout_note,
    StakeView, casino_prelude, scale, refund_stake, prestige_trailer,
    format_coins, button_label,
)
from polygraph import Case, STATEMENTS, EVIDENCE, MAX_RUNGS, LADDER, verify

logger = logging.getLogger(__name__)

GAME_KEY = "interrogate"

CAUGHT_QUIPS = [
    "Okay okay okay, the thing about the smokes is — fine. FINE.",
    "I had a whole speech ready for that one.",
    "You're not a cop, you're a lie detector with a badge. Disgusting.",
    "My lawyer is going to hear about how smug you are right now.",
    "Rattled me. Don't get used to it.",
    "I lie like I parallel park: badly, and into things.",
    "That vein in my forehead tattled, didn't it.",
    "Whatever. The tapes were a stretch anyway.",
    "Damn. I practiced that one in the mirror and everything.",
    "You squint like a man who's been lied to by experts.",
]
AWAY_QUIPS = [
    "Heh. Heh heh. Eight years of marriage, you don't catch me that easy.",
    "You picked the true one, chief. Hurts, don't it.",
    "I've lied to better cops than you. Some of 'em were dogs.",
    "Nice try, Sherlock Hobo.",
    "That's what you get for trusting a man with a mullet.",
    "You wanna try again? Oh wait, you can't. Cry about it.",
    "I'd say 'better luck next time' but I'm not that nice.",
    "Smell that? That's my alibi, and it smells like victory and gas station sushi.",
    "Man, you interrogate like my ex does laundry. Confidently, and all wrong.",
    "I told the truth and you still lost. Sit with that.",
]


# ---- module-level helpers (no Discord client needed) --------------------------

def settle_case(guild_id: int, user_id: int, bet: int, case: Case) -> tuple[int, int]:
    """Pay out a finished (cashed or busted) case. Returns (requested, paid)."""
    requested = scale(bet, case.multiplier)
    paid = casino_payout(guild_id, user_id, requested) if requested > 0 else 0
    record_game(guild_id, user_id, GAME_KEY, won=paid > bet)
    return requested, paid


def _mult(x) -> str:
    return f"{float(x):g}"


def _result_text(view: "InterrogateView", requested: int, paid: int) -> str:
    bet = view.bet
    if view.case.multiplier > 0:
        text = (f"💰 **Dale cracks.** Paid **{format_coins(paid)}** "
                f"(net **{format_coins(paid - bet, signed=True)}**)")
        text += short_payout_note(view.guild_id, view.user_id, requested, paid)
    else:
        text = f"🚗 **Dale walks.** He keeps your **{format_coins(bet)}**."
    text += f"\nBalance: **{format_coins(get_coins(view.guild_id, view.user_id))}**"
    return text + prestige_trailer(view.guild_id, view.user_id)


# ---- view ---------------------------------------------------------------------

class InterrogateButton(discord.ui.Button):
    def __init__(self, label: str, style, action: str, index: int | None = None):
        super().__init__(style=style, label=button_label(label), row=0)
        self.action = action
        self.index = index

    async def callback(self, interaction: discord.Interaction):
        await self.view.act(interaction, self.action, self.index)


class InterrogateView(StakeView):
    def __init__(self, guild_id, user_id, user_name, bet, case: Case | None = None):
        super().__init__(guild_id, user_id, bet)
        self.user_name = user_name
        self.case = case if case is not None else Case()
        self.last_quip: str | None = None
        self.rebuild()

    # -- buttons, rebuilt per phase --

    def rebuild(self):
        self.clear_items()
        case = self.case
        if case.done:
            return
        if case.phase == "question":
            for i in range(3):
                self.add_item(InterrogateButton(f"🤥 #{i + 1}", discord.ButtonStyle.danger, "answer", i))
        elif case.rung == 0:
            self.add_item(InterrogateButton("🚨 Bring him in", discord.ButtonStyle.primary, "next"))
        else:
            self.add_item(InterrogateButton("🔦 Keep grilling", discord.ButtonStyle.primary, "next"))
            self.add_item(InterrogateButton(
                f"💰 Take the deal (×{_mult(LADDER[case.rung - 1])})",
                discord.ButtonStyle.success, "cash"))

    def _disable(self):
        for child in self.children:
            child.disabled = True

    # -- board --

    def render(self, footer: str | None = None) -> str:
        case = self.case
        lines = [f"🚨 **{self.user_name} vs. Greasy Dale** — bet **{format_coins(self.bet)}**"]
        if case.rung == 0 and not case.history:
            lines.append("-# One of Dale's three statements is a lie. Catch it to climb the ladder. "
                         "You can only take the deal between rounds — never mid-question.")
        nxt = f" · next catch pays ×{_mult(LADDER[case.rung])}" if case.rung < MAX_RUNGS else ""
        lines.append(f"Rung **{case.rung}/{MAX_RUNGS}** · holding **{format_coins(scale(self.bet, case.standing))}**{nxt}")

        if case.history and case.round is None:
            rnd, picked, _correct = case.history[-1]
            if picked is None:
                lines.append("🚪 *You walked out mid-question.*")
            else:
                verdict = "🎯 **Caught him!**" if picked == rnd.lie else "💥 **Wrong.**"
                lines.append(f"{verdict} Statement **#{rnd.lie + 1}** was the lie: "
                             f"*\"{STATEMENTS[rnd.statements[rnd.lie]].text}\"*")
            trunk = " ".join(f"{emoji} {name} **{n}**" for (name, emoji), n in zip(EVIDENCE, rnd.trunk))
            lines.append(f"Trunk: {trunk}")
            ok = "sha256 checks out" if verify(rnd.trunk, rnd.salt, rnd.seal) else "SEAL MISMATCH"
            lines.append(f"-# salt `{rnd.salt}` — {ok}")
            if self.last_quip:
                lines.append(f'*"{self.last_quip}"*')

        if case.phase == "question":
            rnd = case.round
            lines.append("Dale says:")
            for i, key in enumerate(rnd.statements):
                lines.append(f"**#{i + 1}** {STATEMENTS[key].text}")
            lines.append("Which one is the lie?")
            lines.append(f"-# 🔒 Trunk sealed: `{rnd.seal}`")
        if footer:
            lines.append(footer)
        return "\n".join(lines)[:1900]

    # -- settlement --

    def _finish(self, header: str = "") -> str:
        requested, paid = settle_case(self.guild_id, self.user_id, self.bet, self.case)
        self._disable()
        return self.render(header + _result_text(self, requested, paid))

    async def on_abandon(self) -> str:
        case = self.case
        if case.phase == "ready" and case.rung == 0:
            # No question was ever seen: plain refund.
            return self.render(refund_stake(self.guild_id, self.user_id, self.bet))
        if case.phase == "question":
            # Never refund or cash out here: that would let players peek at hard rounds for free.
            case.forfeit()
            header = "⏰ **You walked out mid-question.** Dale takes that as a confession of nothing.\n"
        else:
            case.cash_out()
            header = "⏰ **You took the deal and left.**\n"
        return self._finish(header)

    # -- clicks --

    async def act(self, interaction: discord.Interaction, action: str, index: int | None):
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Not your suspect.", ephemeral=True)
            return
        case = self.case
        if self.is_settled() or case.done:
            await interaction.response.defer()
            return
        try:
            if action == "next":
                case.next_round()
            elif action == "answer":
                correct = case.answer(index)
                self.last_quip = random.choice(CAUGHT_QUIPS if correct else AWAY_QUIPS)
            else:
                case.cash_out()
        except ValueError:
            await interaction.response.defer()
            return

        if not case.done:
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

class Interrogate(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info("The Interrogation loaded.")

    async def _start(self, ctx_or_interaction, bet: str):
        start = await casino_prelude(ctx_or_interaction, bet,
                                     zero_msg="Dale doesn't talk for free.")
        if start is None:
            return
        try:
            view = InterrogateView(start.guild.id, start.user.id, start.user.display_name, start.bet)
            view.message = await start.reply(view.render(), view=view)
        except BaseException:
            # Stake was collected but the board never went up: give it back.
            try:
                refund_stake(start.guild.id, start.user.id, start.bet)
            except Exception:
                logger.exception("interrogate: refund after failed start failed")
            raise

    @commands.command(name="interrogate", aliases=["interrogation", "dale"])
    @commands.guild_only()
    async def interrogate_prefix(self, ctx, bet: str):
        await self._start(ctx, bet)

    @app_commands.command(name="interrogate", description="Grill Greasy Dale. One of his three statements is a lie.")
    @app_commands.describe(bet="Coins to risk — supports 1k, 5m, all, half, 50%")
    async def interrogate_slash(self, interaction: discord.Interaction, bet: str):
        await self._start(interaction, bet)


async def setup(bot):
    await bot.add_cog(Interrogate(bot))

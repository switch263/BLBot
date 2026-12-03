import discord
from discord.ext import commands
from discord import app_commands
import random
import logging

from economy import get_coins, casino_payout, record_game
from amount import format_compact
from game_common import StakeView, casino_prelude, scale, refund_stake, button_label, prestige_trailer, format_coins

logger = logging.getLogger(__name__)

# Each eat: +MULT_PER_DOG to the multiplier, +HURL_INCREMENT to hurl chance.
MULT_PER_DOG = 0.30
HURL_START = 0.04
HURL_INCREMENT = 0.045
MAX_DOGS = 10

DOG_NAMES = [
    "a gas-station tubesteak of unknown provenance",
    "a hot dog someone's mom made with LOVE",
    "a suspicious chili dog that is MOSTLY chili",
    "the dreaded 'Ol' Gray Uncle' — nobody knows how old",
    "a 7-Eleven roller dog that's been rolling since Tuesday",
    "a bacon-wrapped kingdom dog with visible regret",
    "a dubious kielbasa in a bun that is technically ADA-compliant",
    "a corn dog in the Texas style (big, aggressive)",
    "a Chicago dog that SCREAMED at you for the ketchup",
    "a Wal-Mart brand 'Franken-Frank' — allegedly meat",
    "a vegan hot dog made of sadness and lentils",
    "a coney dog with a thin layer of 'driveway sauce'",
    "a stadium dog that is somehow still warm from 1997",
    "the 'Mystery Dog' — ingredients listed in LATIN",
    "a deep-fried Twinkie-wrapped frankfurter-zuki",
    "a 'Japadog' — filled entirely with mayonnaise and shame",
    "a 100% beef hot dog (the beef was an emotion)",
    "a carnival dog that has SEEN things",
    "an elevated brunch dog with a poached egg on top, somehow",
    "a Danish 'rød pølse' — neon red and legally questionable",
    "a Sonoran dog wrapped in bacon wrapped in guilt",
    "a frankfurter the bun did not consent to",
    "a truck-stop dog glazed with a film you cannot identify",
    "a ballpark dog delivered by a child on rollerblades",
    "a regrettable 'Chicago-style' attempt made in Arizona",
    "a Polish sausage reheated at a casino gift shop",
    "a 3 AM bodega dog that is still somehow vibrating",
    "a footlong that demands to be called 'sir'",
]

HURL_MESSAGES = [
    "**HWAAAAARGH.** The stomach has filed a grievance. You lose it all.",
    "**BLOORF.** Turns out dog #{n} was the limit. Everything comes back.",
    "**GAME OVER.** The chili took a look around, said 'nah', and left.",
    "**Tactical emesis.** The judges weep. You lose your bet.",
    "**The dam breaks.** Your shirt is ruined. So are your finances.",
    "**Your soul leaves your body.** Also your lunch. Lose it all.",
    "**You achieve projectile velocity.** Somewhere a physicist cries. Lose bet.",
    "**You make a sound no human should.** The front row is evacuated. Lose bet.",
    "**Your gag reflex activates with the force of a thousand suns.** Lose bet.",
    "**The mustard was a LIE.** Entire stomach reversal. Lose bet.",
    "**You splash the mascot.** The mascot goes home. Lose bet.",
    "**Something hits the judge.** The judge was pregnant. Lose bet. Lose dignity.",
    "**The chili dog screams on its way back out.** Lose bet. Lose sleep.",
    "**You try to 'just eat through it.'** You do not. Lose bet.",
    "**You aim for a bucket. You miss the bucket by 12 feet.** Lose bet.",
]

BANK_MESSAGES = [
    "You lift your arms in shaky victory. The judges nod. Bank!",
    "You wipe the mustard from your chin and walk away with your dignity.",
    "You tap out before disaster. Wisdom.",
    "Your stomach thanks you later. For now, take your winnings.",
    "You quietly set the bun down. The crowd understands.",
    "You bow out gracefully. An old man in the audience claps once.",
    "You cash out. Somewhere, a nutritionist sleeps easier.",
    "You tap the table like a poker pro. Done. Out. Paid.",
    "You leave on top. Hot dogs will remember you.",
    "The judges give you a standing ovation. They were already standing but still.",
    "You decline the next dog with a single raised eyebrow. Iconic.",
    "You walk out into the sun and it's almost beautiful. Bank secured.",
]

GOLDEN_DOG_CHANCE = 0.05  # per eat, adds a large multiplier bump

GOLDEN_MESSAGES = [
    "✨ **GOLDEN DOG.** A lone mustard-yellow frank in a glowing bun. You weep. Huge bonus!",
    "✨ **LEGENDARY FRANK.** The announcer faints. Multiplier bump!",
    "✨ **THE DOG OF PROPHECY** appears in your hand. Everyone goes quiet. Bonus!",
    "✨ **GODDOG.** It hums in an angelic register. You eat it. You are blessed.",
]


class HotDogGame:
    def __init__(self, guild_id, user_id, user_name, bet):
        self.guild_id = guild_id
        self.user_id = user_id
        self.user_name = user_name
        self.bet = bet
        self.eaten = 0
        self.multiplier = 1.0
        self.log: list[str] = []
        self.ended = False


class HotDogView(StakeView):
    def __init__(self, cog, game: HotDogGame):
        super().__init__(game.guild_id, game.user_id, game.bet)
        self.cog = cog
        self.game = game

    def is_settled(self) -> bool:
        return self.game.ended

    async def on_abandon(self) -> str:
        # Wandered off: no dogs eaten is a refund; otherwise tap out for them.
        g = self.game
        g.ended = True
        if g.eaten == 0:
            g.log.append(refund_stake(g.guild_id, g.user_id, g.bet))
        else:
            record_game(g.guild_id, g.user_id, "hotdog", won=True)
            requested = scale(g.bet, g.multiplier)
            paid = casino_payout(g.guild_id, g.user_id, requested)
            short = f" *(house was short — owed {format_coins(requested)})*" if paid < requested else ""
            g.log.append(f"⏰ **Auto-tapped out at ×{g.multiplier:.2f}** — you went quiet.{short}" + prestige_trailer(g.guild_id, g.user_id))
        self._refresh()
        return self.cog._render(g, final=True)

    def _refresh(self):
        payout = scale(self.game.bet, self.game.multiplier)
        net = payout - self.game.bet
        self.bank_button.label = button_label(f"Tap Out ({self.game.multiplier:.2f}×, +{format_compact(net)})")
        self.eat_button.disabled = self.game.ended or self.game.eaten >= MAX_DOGS
        self.bank_button.disabled = self.game.ended or self.game.eaten == 0

    @discord.ui.button(label="Eat Another Dog 🌭", style=discord.ButtonStyle.danger)
    async def eat_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = self.game
        if interaction.user.id != g.user_id:
            await interaction.response.send_message("Eat your own dogs.", ephemeral=True)
            return
        if g.ended:
            await interaction.response.defer()
            return

        g.eaten += 1
        hurl_chance = HURL_START + HURL_INCREMENT * (g.eaten - 1)
        dog = random.choice(DOG_NAMES)
        golden = random.random() < GOLDEN_DOG_CHANCE

        if random.random() < hurl_chance:
            g.ended = True
            record_game(g.guild_id, g.user_id, "hotdog", won=False)
            hurl = random.choice(HURL_MESSAGES).format(n=g.eaten)
            g.log.append(f"#{g.eaten}: {dog} → {hurl}")
            self._refresh()
            for child in self.children:
                child.disabled = True
            await interaction.response.edit_message(content=self.cog._render(g, final=True), view=self)
            return

        if golden:
            g.multiplier += MULT_PER_DOG + 1.0
            g.log.append(f"#{g.eaten}: {random.choice(GOLDEN_MESSAGES)} (×{g.multiplier:.2f})")
        else:
            g.multiplier += MULT_PER_DOG
            g.log.append(f"#{g.eaten}: {dog} — *kept down.* (×{g.multiplier:.2f})")
        if g.eaten >= MAX_DOGS:
            g.ended = True
            record_game(g.guild_id, g.user_id, "hotdog", won=True)
            requested = scale(g.bet, g.multiplier)
            paid = casino_payout(g.guild_id, g.user_id, requested)
            short = f" *(house was short — owed {format_coins(requested)})*" if paid < requested else ""
            g.log.append(f"🏆 **TEN DOG LIMIT REACHED.** You are a national treasure. Auto-bank at ×{g.multiplier:.2f}.{short}" + prestige_trailer(g.guild_id, g.user_id))
            self._refresh()
            for child in self.children:
                child.disabled = True
            await interaction.response.edit_message(content=self.cog._render(g, final=True), view=self)
            return

        self._refresh()
        await interaction.response.edit_message(content=self.cog._render(g), view=self)

    @discord.ui.button(label="Tap Out (1.00×, +0)", style=discord.ButtonStyle.success)
    async def bank_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = self.game
        if interaction.user.id != g.user_id:
            await interaction.response.send_message("Not your contest.", ephemeral=True)
            return
        if g.ended:
            await interaction.response.defer()
            return
        if g.eaten == 0:
            await interaction.response.send_message("You haven't eaten yet, coward.", ephemeral=True)
            return
        g.ended = True
        record_game(g.guild_id, g.user_id, "hotdog", won=True)
        requested = scale(g.bet, g.multiplier)
        paid = casino_payout(g.guild_id, g.user_id, requested)
        short = f" *(house was short — owed {format_coins(requested)})*" if paid < requested else ""
        g.log.append(f"✅ **Tapped out at ×{g.multiplier:.2f}.** {random.choice(BANK_MESSAGES)}{short}" + prestige_trailer(g.guild_id, g.user_id))
        self._refresh()
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content=self.cog._render(g, final=True), view=self)


class HotDogContest(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info("Hot Dog Eating Contest loaded.")

    def _render(self, g: HotDogGame, final: bool = False) -> str:
        next_risk = HURL_START + HURL_INCREMENT * g.eaten
        next_risk = min(next_risk, 0.99)
        lines = [
            f"🌭 **{g.user_name}'s Hot Dog Eating Contest** — buy-in **{format_coins(g.bet)}**",
            f"Dogs eaten: **{g.eaten}/{MAX_DOGS}** | Multiplier: **{g.multiplier:.2f}×**",
        ]
        if not g.ended:
            lines.append(f"Next dog hurl chance: **{next_risk*100:.0f}%**")
        if g.log:
            lines.append("")
            lines.extend(g.log[-6:])
        if final:
            lines.append("")
            lines.append(f"Balance: **{format_coins(get_coins(g.guild_id, g.user_id))}**")
        return "\n".join(lines)

    async def _start(self, ctx_or_interaction, bet):
        start = await casino_prelude(ctx_or_interaction, bet,
                                     zero_msg="Gotta ante up, skinny.")
        if start is None:
            return
        game = HotDogGame(start.guild.id, start.user.id, start.user.display_name, start.bet)
        view = HotDogView(self, game)
        view._refresh()
        view.message = await start.reply(self._render(game), view=view)

    @commands.command(name="dogs", aliases=["hotdog", "hotdogs"])
    @commands.guild_only()
    async def dogs_prefix(self, ctx, bet: str):
        await self._start(ctx, bet)

    @app_commands.command(name="dogs", description="Hot dog eating contest. Each dog = bigger multiplier, bigger risk.")
    @app_commands.describe(bet="Buy-in coins for the contest — supports 1k, 5m, all, half, 50%")
    async def dogs_slash(self, interaction: discord.Interaction, bet: str):
        await self._start(interaction, bet)


async def setup(bot):
    await bot.add_cog(HotDogContest(bot))

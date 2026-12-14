import discord
from discord.ext import commands
from discord import app_commands
import random
import logging
import economy
from amount import amount_error
from game_common import parse_wallet_amount, prestige_trailer, format_coins, format_coins_exact
from items import BONUS_SPIN

logger = logging.getLogger(__name__)

# Notional bet a Bonus Spin item plays at — winnings scale off this, but the
# player risks nothing.
FREE_SPIN_BET = 25_000

SYMBOLS = ["🍒", "🍋", "🍊", "🍇", "🔔", "💎", "7️⃣", "🍀"]

# Payouts for 3 matching symbols (multiplier on bet)
PAYOUTS = {
    "🍒": 5,
    "🍋": 10,
    "🍊": 15,
    "🍇": 20,
    "🔔": 30,
    "🍀": 50,
    "💎": 75,
    "7️⃣": 100,
}

# Weights - lower value symbols appear more often
WEIGHTS = [25, 20, 18, 15, 10, 6, 4, 2]

DEFAULT_BET = 10
MIN_BET = 1
STARTING_COINS = 100


class Slots(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info("Slots module has been loaded")

    def _spin(self) -> list:
        """Spin the reels and return 3 symbols."""
        return random.choices(SYMBOLS, weights=WEIGHTS, k=3)

    def _calculate_payout(self, reels: list) -> tuple[int, str]:
        """Calculate payout. Returns (multiplier, description)."""
        if reels[0] == reels[1] == reels[2]:
            payout = PAYOUTS.get(reels[0], 10)
            if reels[0] == "7️⃣":
                return payout, "JACKPOT!!!"
            return payout, "Three of a kind!"
        elif reels[0] == reels[1] or reels[1] == reels[2] or reels[0] == reels[2]:
            return 2, "Two of a kind!"
        return 0, "No match"

    def _build_spin_embed(self, reels: list, payout_mult: int, desc: str, bet: int, wallet: dict, net: int, gross: int, stake: int) -> discord.Embed:
        """Build the slot machine result embed. `gross` is the coins actually
        won (prestige-scaled), `stake` the coins actually risked (prestige
        surcharge); both equal the nominal amounts at prestige level 0."""
        reel_display = f"**[ {reels[0]} | {reels[1]} | {reels[2]} ]**"

        if payout_mult > 0:
            color = discord.Color.gold() if payout_mult >= 50 else discord.Color.green()
            result_text = f"{desc} You won **{format_coins(gross)}** coins!"
        else:
            color = discord.Color.dark_grey()
            result_text = f"Better luck next time! You lost **{format_coins(stake)}** coins."

        embed = discord.Embed(
            title="🎰 Slot Machine 🎰",
            description=f"{reel_display}\n\n{result_text}",
            color=color
        )

        new_balance = wallet["coins"] + net
        embed.set_footer(text=f"Balance: {format_coins(new_balance)} coins | Bet: {format_coins(bet)}")

        return embed

    async def _play_slots(self, guild_id: int, user_id: int, bet: int) -> discord.Embed:
        """Core slots logic. Returns embed."""
        jmsg = economy.jail_message(guild_id, user_id)
        if jmsg:
            return discord.Embed(title="🚔 Jailed", description=jmsg, color=discord.Color.red())
        ban = economy.casino_ban_message(guild_id, user_id)
        if ban:
            return discord.Embed(title="🎰 You Own This Place",
                                 description=ban, color=discord.Color.dark_gold())

        wallet = economy.get_wallet(guild_id, user_id)

        if bet < MIN_BET:
            return discord.Embed(
                title="🎰 Invalid Bet",
                description=f"Bet must be at least **{MIN_BET}** coin.",
                color=discord.Color.red()
            )
        if wallet["coins"] < bet:
            return discord.Embed(
                title="🎰 Broke!",
                description=f"You only have **{format_coins(wallet['coins'])}** coins but tried to bet **{format_coins(bet)}**.",
                color=discord.Color.red()
            )

        reels = self._spin()
        payout_mult, desc = self._calculate_payout(reels)
        is_jackpot = payout_mult >= 100

        # Prestige scales the final transfer only — the game math (payout_mult)
        # is computed on the NOMINAL bet. The gross win is multiplied by
        # (1 + level); the stake actually removed is surcharged by (1 + level/4).
        # Both collapse to the nominal amounts at level 0 (mult 1, surcharge ==
        # bet), so level-0 play is byte-identical.
        win_mult = economy.prestige_win_mult(guild_id, user_id)
        stake = economy.prestige_surcharge(guild_id, user_id, bet)
        if payout_mult > 0:
            gross = win_mult * (payout_mult * bet)
            net = gross - stake
        else:
            gross = 0
            net = -stake

        economy.update_wallet(guild_id, user_id, net, is_jackpot)
        # Staked spins only — _freespin risks nothing, so it doesn't count as a play.
        economy.record_game(guild_id, user_id, "slots", payout_mult > 0)
        # Memorial tithe retired (kev2tall is an NPC now, RIP) — no-op; rate is
        # pinned to 0 in economy.py. Call left in place, trivially revivable.
        # Kept on the NOMINAL bet, as today.
        economy.memorial_tithe(guild_id, bet)

        embed = self._build_spin_embed(reels, payout_mult, desc, bet, wallet, net, gross, stake)
        if payout_mult > 0:
            embed.description += prestige_trailer(guild_id, user_id)
        return embed

    async def _freespin(self, guild_id: int, user_id: int) -> discord.Embed:
        """Play one Bonus Spin item — a free spin at FREE_SPIN_BET notional.
        Winnings are kept; nothing is risked."""
        jmsg = economy.jail_message(guild_id, user_id)
        if jmsg:
            return discord.Embed(title="🚔 Jailed", description=jmsg, color=discord.Color.red())
        ban = economy.casino_ban_message(guild_id, user_id)
        if ban:
            return discord.Embed(title="🎰 You Own This Place",
                                 description=ban, color=discord.Color.dark_gold())
        if not economy.consume_item(guild_id, user_id, BONUS_SPIN):
            return discord.Embed(
                title="🎰 No Bonus Spins",
                description="You don't have a 🎰 **Bonus Spin**. Buy one with `/shop buy` or find one in a loot drop.",
                color=discord.Color.red(),
            )
        reels = self._spin()
        payout_mult, desc = self._calculate_payout(reels)
        is_jackpot = payout_mult >= 100
        nominal_win = payout_mult * FREE_SPIN_BET
        # Prestige scales the win (×(1 + level)); there's no stake to surcharge
        # on a free spin. Level 0 → ×1, identical to today.
        winnings = economy.prestige_win_mult(guild_id, user_id) * nominal_win
        if winnings > 0:
            economy.update_wallet(guild_id, user_id, winnings, is_jackpot)
            # Memorial tithe retired (kev2tall is an NPC now, RIP) — no-op;
            # kept on the nominal notional win, as today.
            economy.memorial_tithe(guild_id, nominal_win)

        reel_display = f"**[ {reels[0]} | {reels[1]} | {reels[2]} ]**"
        if winnings > 0:
            color = discord.Color.gold() if payout_mult >= 50 else discord.Color.green()
            result_text = f"{desc} You won **{format_coins(winnings)}** coins — and risked nothing!" + prestige_trailer(guild_id, user_id)
        else:
            color = discord.Color.dark_grey()
            result_text = f"{desc} No win — but a free spin costs you nothing."
        embed = discord.Embed(
            title="🎰 Bonus Spin 🎰",
            description=f"{reel_display}\n\n{result_text}",
            color=color,
        )
        balance = economy.get_coins(guild_id, user_id)
        left = economy.item_qty(guild_id, user_id, BONUS_SPIN)
        embed.set_footer(text=f"Balance: {format_coins(balance)} coins | Bonus Spins left: {left}")
        return embed

    # (game_key, embed_label_with_emoji, plays_word, wins_word) — every key that
    # record_game receives anywhere in the bot. Games never played are skipped
    # at render time, so a long catalog costs nothing.
    _GAME_DISPLAY = [
        ("slots",      "🎰 Slots (staked)",         "Plays",   "Wins"),
        ("roulette",   "🎡 Roulette (/bet)",        "Plays",   "Wins"),
        ("rr",         "🔫 Russian Roulette",       "Games",   "Wins"),
        ("coinflip",   "🪙 Coinflip",               "Flips",   "Wins"),
        ("bongo",      "🥁 Kitty Plays the Bongo",  "Plays",   "Wins"),
        ("prestige",   "⭐ Prestige",               "Attempts","Ascensions"),
        ("juju",       "⛏️ Loot Dig",               "Digs",    "Hauls"),
        ("vault",      "🏦 Vault (/vault)",         "Plays",   "Cracked"),
        ("vault_hard", "🔒 Vault Hard (/vault hard)", "Plays", "Cracked"),
        ("vault_extra_hard", "🧳 Suitcase Lock (/vault extra)", "Plays", "Cracked"),
        ("blackjack",  "🃏 Blackjack",              "Rounds",  "Wins"),
        ("highlow",    "🆙 Higher-Lower",           "Plays",   "Wins"),
        ("psychic",    "🔮 Madame Brenda",          "Readings", "Outwitted"),
        ("prophecy",   "🪧 Doomsday Prophet",       "Prophecies", "Fulfilled"),
        ("timemachine", "⏪ Time Machine",           "Trips",   "Profited"),
        ("interrogate", "🚨 The Interrogation",     "Cases",   "Cashed out"),
        ("pawnshop",   "💼 Pawn Shop",              "Plays",   "Wins"),
        ("heist",      "🥷 Heists",                 "Attempts", "Successes"),
        ("crewheist",  "🚐 Crew Heists",            "Jobs",    "Scores"),
        ("den",        "🦝 Raccoon Den",            "Digs",    "Survived"),
        ("mines",      "💣 Mines",                  "Boards",  "Banked"),
        ("gauntlet",   "🪜 Gauntlet",               "Runs",    "Cashed out"),
        ("bigfoot",    "🦍 Bigfoot",                "Hunts",   "Paydays"),
        ("hotdog",     "🌭 Hot Dogs",               "Contests", "Kept down"),
        ("insurance",  "📋 Insurance Fraud",        "Claims",  "Paid out"),
        ("methgator",  "🐊 Meth Gator",             "Rampages", "Survived"),
        ("troll",      "🌉 Troll Bridge",           "Riddles", "Solved"),
        ("vend",       "🥤 Vending Machine",        "Sodas",   "Paid out"),
        ("wheel",      "🎡 Wheel of Misfortune",    "Spins",   "Paid"),
        ("bailbonds",  "⚖️ Bail Bonds",             "Bonds",   "Vig collected"),
        ("roach",      "🪳 Roach Fights",           "Bouts",   "Wins"),
        ("pigderby",   "🐷 Pig Derby",              "Races",   "Cashed"),
        ("lottery",    "🎟️ Scratch Tickets",        "Tickets", "Winners"),
        ("jailbreak",  "⛏️ Jailbreaks",             "Attempts", "Escapes"),
        ("lawyer",     "👔 Lawyer Rolls",           "Trials",  "Acquittals"),
        ("prisondice", "🎲 Yard Dice",              "Rolls",   "Wins"),
        ("shivfight",  "🔪 Shiv Fights",            "Fights",  "Wins"),
        ("prisoncards", "🃏 Three-Card Monte",      "Hands",   "Wins"),
        ("smuggle",    "📦 Contraband Runs",        "Runs",    "Clean"),
        ("tunnel",     "⛏️ Tunnel Digs",            "Digs",    "Escapes"),
        ("snitch",     "🗣️ Snitching",              "Visits",  "Paid off"),
        ("jurytrial",  "🏛️ Jury Trials",            "Trials",  "Acquittals"),
    ]

    # Discord embeds cap at 25 fields; the wallet header uses 5. Show the
    # player's most-played games and fold the tail into one line.
    _MAX_GAME_ROWS = 18

    def _build_balance_embed(self, user: discord.Member, wallet: dict) -> discord.Embed:
        embed = discord.Embed(
            title=f"🪙 {user.display_name}'s Wallet",
            color=discord.Color.blurple()
        )
        # The one place a player sees every digit — games print scientific
        # notation once a figure gets long. Long fields go full-width.
        net = wallet['total_won'] - wallet['total_lost']
        for name, amount, sign in (("Balance", wallet['coins'], ""),
                                   ("Total Won", wallet['total_won'], ""),
                                   ("Total Lost", wallet['total_lost'], ""),
                                   ("Net Profit", net, "+" if net >= 0 else "")):
            value = f"🪙 {sign}{format_coins_exact(amount)}"
            embed.add_field(name=name, value=value, inline="\n" not in value)

        embed.add_field(
            name="🎰 Slots",
            value=f"Spins: **{wallet['spins']}**\nJackpots: **{wallet['jackpots']}**",
            inline=True,
        )
        stats = economy.get_game_stats(user.guild.id, user.id)
        played = [
            (game_key, label, plays_word, wins_word, stats[game_key])
            for game_key, label, plays_word, wins_word in self._GAME_DISPLAY
            if stats.get(game_key, {}).get("plays", 0) > 0
        ]
        played.sort(key=lambda p: p[4]["plays"], reverse=True)
        for game_key, label, plays_word, wins_word, row in played[:self._MAX_GAME_ROWS]:
            embed.add_field(
                name=label,
                value=f"{plays_word}: **{row['plays']}**\n{wins_word}: **{row['wins']}**",
                inline=True,
            )
        if len(played) > self._MAX_GAME_ROWS:
            embed.add_field(
                name="…and more",
                value=f"**{len(played) - self._MAX_GAME_ROWS}** other game(s) played.",
                inline=True,
            )
        return embed

    def _build_leaderboard_embed(self, guild: discord.Guild, rows: list) -> discord.Embed | None:
        if not rows:
            return None
        desc = ""
        medals = ["🥇", "🥈", "🥉", "4.", "5."]
        for i, row in enumerate(rows):
            uid, coins = row[0], row[1]
            jackpots = row[5] if len(row) > 5 else 0
            member = guild.get_member(uid)
            name = member.display_name if member else f"User {uid}"
            desc += f"{medals[i]} **{name}** - {format_coins(coins)} coins ({jackpots} jackpots)\n"
        return discord.Embed(title="🎰 Slots Leaderboard", description=desc, color=discord.Color.gold())

    # --- Prefix Commands ---

    @commands.command()
    async def slots(self, ctx, action: str = "play"):
        """Play the slot machine! Usage: !slots [amount], !slots balance, !slots leaderboard"""
        if action.lower() in ("balance", "bal"):
            wallet = economy.get_wallet(ctx.guild.id, ctx.author.id)
            await ctx.send(embed=self._build_balance_embed(ctx.author, wallet))
        elif action.lower() in ("leaderboard", "lb", "top"):
            rows = economy.get_leaderboard(ctx.guild.id, limit=5)
            embed = self._build_leaderboard_embed(ctx.guild, rows)
            if embed:
                await ctx.send(embed=embed)
            else:
                await ctx.send("No one has played slots yet!")
        else:
            # Anything else is a bet: a number, 10k, all, half, 50% — or the
            # bare `!slots` (action defaults to "play") for DEFAULT_BET.
            if action.lower() == "play":
                bet = DEFAULT_BET
            else:
                bet = parse_wallet_amount(action, ctx.guild.id, ctx.author.id)
                if bet is None:
                    await ctx.send(amount_error(action, contextual=True))
                    return
            embed = await self._play_slots(ctx.guild.id, ctx.author.id, bet)
            await ctx.send(embed=embed)

    # --- Slash Commands ---

    @app_commands.command(name="slots", description="Pull the slot machine lever!")
    @app_commands.describe(bet=f"Amount to bet (min {MIN_BET}, default {DEFAULT_BET}) — supports 1k, 5m, all, half, 50%")
    async def slots_slash(self, interaction: discord.Interaction, bet: str = str(DEFAULT_BET)):
        amt = parse_wallet_amount(bet, interaction.guild_id, interaction.user.id)
        if amt is None:
            await interaction.response.send_message(amount_error(bet, contextual=True), ephemeral=True)
            return
        embed = await self._play_slots(interaction.guild_id, interaction.user.id, amt)
        await interaction.response.send_message(embed=embed)

    @commands.command(aliases=['slots_balance'])
    async def wallet(self, ctx, member: discord.Member = None):
        """Check your wallet: balance and stats across all games."""
        target = member or ctx.author
        wallet = economy.get_wallet(ctx.guild.id, target.id)
        await ctx.send(embed=self._build_balance_embed(target, wallet))

    @app_commands.command(name="wallet", description="Check wallet balance and stats across all games")
    @app_commands.describe(member="User to check (defaults to you)")
    async def wallet_slash(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        wallet = economy.get_wallet(interaction.guild_id, target.id)
        await interaction.response.send_message(embed=self._build_balance_embed(target, wallet))

    @app_commands.command(name="slots_leaderboard", description="See the slots leaderboard")
    async def slots_leaderboard_slash(self, interaction: discord.Interaction):
        rows = economy.get_leaderboard(interaction.guild_id, limit=5)
        embed = self._build_leaderboard_embed(interaction.guild, rows)
        if embed:
            await interaction.response.send_message(embed=embed)
        else:
            await interaction.response.send_message("No one has played slots yet!")


    @commands.command(name="freespin")
    @commands.guild_only()
    async def freespin_prefix(self, ctx):
        embed = await self._freespin(ctx.guild.id, ctx.author.id)
        await ctx.send(embed=embed)

    @app_commands.command(name="freespin", description="Use a Bonus Spin item — a free slots spin")
    async def freespin_slash(self, interaction: discord.Interaction):
        embed = await self._freespin(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=embed)


async def setup(bot):
    await bot.add_cog(Slots(bot))

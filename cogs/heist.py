import discord
from discord.ext import commands, tasks
from discord import app_commands
import random
import logging
import time
import asyncio
import economy
from amount import format_compact
from economy import scale
from game_common import button_label, format_coins, fill

logger = logging.getLogger(__name__)

# Heist outcomes when SOLO
SOLO_SUCCESS_RATE = 0.35  # 35% chance to succeed alone

SOLO_SUCCESS_MESSAGES = [
    "snuck in through the back door and grabbed {amount:,} coins from {victim}'s wallet!",
    "distracted {victim} with a meme and swiped {amount:,} coins!",
    "hacked into {victim}'s account and transferred {amount:,} coins!",
    "pickpocketed {amount:,} coins from {victim} while they were AFK!",
    "found {victim}'s password written on a sticky note and took {amount:,} coins!",
    "used social engineering to convince {victim}'s bank to wire {amount:,} coins!",
    "crawled through the ventilation ducts and escaped with {amount:,} coins from {victim}!",
    "deployed a trojan horse meme to siphon {amount:,} coins from {victim}!",
    "posed as {victim}'s therapist and billed {amount:,} coins per session (one session long)!",
    "slid a fake QR code into {victim}'s DMs. They scanned it during a Zoom meeting. {amount:,} coins richer.",
    "returned {victim}'s own delivery package back to Amazon for a refund. {amount:,} coins and zero shame.",
    "put on a high-vis vest and walked into {victim}'s house like they worked there. Out with {amount:,} coins.",
    "forged {victim}'s signature on a birthday card, said it was 'IOU'. It worked. {amount:,} coins.",
    "booked a fake wedding with {victim} as guest of honor. They RSVP'd 'YES (w/ gift)'. {amount:,} coins.",
    "convinced {victim} they owed back-HOA fees. Billed them {amount:,} coins. They paid. They always do.",
    "sold {victim}'s own laptop back to them at a discount. {amount:,} coins. Classic.",
    "impersonated {victim}'s dentist and 'charged' them {amount:,} for a fictional root canal.",
    "called {victim} posing as their own cousin Terry 'in a jam.' Terry does not exist. {amount:,} coins.",
    "swapped {victim}'s garage door opener with theirs. Took {amount:,} coins of stuff while {victim} was at work.",
    "set up a GoFundMe titled 'Help {victim} Through This Tough Time' — {victim} didn't know. {amount:,} coins raised.",
    "intercepted {victim}'s lottery ticket after it won. {amount:,} coins. Diabolical.",
    "enrolled {victim} in a Columbia House CD club circa 1997 with a forged signature. Pocketed {amount:,} coins.",
    "convinced {victim} their coins needed to be 'aired out.' Put them in the yard. Took them. {amount:,} coins.",
    "sold {victim} a timeshare to their own kitchen. {amount:,} coins later — confusing, but profitable.",
]

SOLO_FAIL_MESSAGES = [
    "tripped the alarm and got caught! Fined **{fine:,}** coins.",
    "got recognized by {victim}'s security cameras! Fined **{fine:,}** coins.",
    "accidentally robbed themselves somehow. Lost **{fine:,}** coins.",
    "slipped on a banana peel during the getaway. Fined **{fine:,}** coins.",
    "forgot to wear a mask. {victim} recognized them immediately. Fined **{fine:,}** coins.",
    "got distracted by a cat video mid-heist. Busted! Fined **{fine:,}** coins.",
    "left their ID at the crime scene. Amateur hour. Fined **{fine:,}** coins.",
    "was caught when their phone rang during the heist. Fined **{fine:,}** coins.",
    "tried to bribe a guard dog. The dog was not only incorruptible, it tipped off the feds. Fined **{fine:,}**.",
    "used 'password' as the password guess. {victim} uses '12345'. Close, but no. **{fine:,}** coins gone.",
    "fell into a koi pond during the getaway. Drenched. Busted. **{fine:,}** coins fined.",
    "dropped a crumpled CVS receipt with their name on it. Fined **{fine:,}** coins.",
    "accidentally filmed the entire heist on iPhone vertical mode and posted it to TikTok. Fined **{fine:,}** coins. 2.3M likes.",
    "stepped on a squeaky toy in {victim}'s hallway. Dog barked. SWAT arrived. **{fine:,}** fine.",
    "tried to rob a SmartHome. It called {victim}'s mother. She was worse than the cops. **{fine:,}** coins.",
    "misjudged the roof drop. Landed directly on {victim}'s Ring camera. It's on the news. **{fine:,}**.",
    "asked Siri how to commit a heist. Siri told a cop. **{fine:,}** coins.",
    "brought the wrong duffel bag. It's full of rejected fan mail. Lose **{fine:,}**.",
    "forgot to bring a bag. Lost everything carrying coins in their pants. Fined **{fine:,}**.",
    "tried to escape through a doggy door. Not a dog. Fined **{fine:,}** coins.",
    "left a trail of Hot Cheeto dust straight to their apartment. Fined **{fine:,}**.",
    "wore a mask that said their full name in Comic Sans across the forehead. Fined **{fine:,}**.",
    "lockpicked the wrong house. Neighbors were VERY welcoming. Fined **{fine:,}** in awkward conversation.",
    "triggered the panic room FROM INSIDE the panic room. Fined **{fine:,}**.",
]

# Heist outcomes with ACCOMPLICE
DUO_SUCCESS_RATE = 0.55  # 55% chance with a partner

DUO_SUCCESS_MESSAGES = [
    "{thief} created a distraction while {accomplice} grabbed {amount:,} coins from {victim}!",
    "{thief} and {accomplice} pulled off a classic bait-and-switch on {victim} for {amount:,} coins!",
    "{thief} hacked the mainframe while {accomplice} downloaded {amount:,} coins from {victim}!",
    "{accomplice} drove the getaway car while {thief} snagged {amount:,} coins from {victim}!",
    "{thief} and {accomplice} executed a flawless Ocean's Two heist on {victim} for {amount:,} coins!",
    "{accomplice} cut the power while {thief} raided {victim}'s vault for {amount:,} coins!",
    "{thief} posed as IT support while {accomplice} cleaned out {victim}'s account for {amount:,} coins!",
    "{thief} and {accomplice} tunneled into {victim}'s vault and escaped with {amount:,} coins!",
    "{thief} dressed as a pizza guy. {accomplice} dressed as a second pizza guy. {victim} took both pizzas AND paid {amount:,}.",
    "{thief} and {accomplice} staged a fake flash mob outside {victim}'s window. Emptied the place. {amount:,} coins.",
    "{accomplice} faked a medical emergency outside {victim}'s door. {thief} walked out with {amount:,} under a lab coat.",
    "{thief} started a HOA meeting across town. {accomplice} looted {victim}'s place at leisure. {amount:,} coins.",
    "{thief} befriended {victim}'s dog. {accomplice} befriended {victim}. Took {amount:,} under no one's nose.",
    "{thief} did a Tom Cruise dangle. {accomplice} held the rope AND a burrito. {amount:,} coins.",
    "{thief} and {accomplice} staged a kids' lemonade stand outside {victim}'s house as a front. {amount:,} in 'donations.'",
    "{accomplice} impersonated {victim} at the bank. {thief} impersonated {victim}'s accountant. Wired out {amount:,}.",
    "{thief} hosted a surprise birthday party for {victim}. Half the neighbors showed up. {accomplice} robbed the house during cake. {amount:,} coins.",
    "{thief} replaced every clock in {victim}'s house with one 3 hours fast. {accomplice} helped clean up the confusion. {amount:,} coins.",
]

DUO_FAIL_MESSAGES = [
    "{thief} and {accomplice} couldn't agree on the plan and got caught! Both fined **{fine:,}** coins.",
    "{accomplice} sneezed during the heist, alerting {victim}. Both fined **{fine:,}** coins.",
    "{thief} accidentally texted the plan to {victim}. Busted! Both fined **{fine:,}** coins.",
    "{accomplice} locked the keys in the getaway car. Both fined **{fine:,}** coins.",
    "{thief} and {accomplice} showed up wearing matching outfits. Instantly suspicious. Both fined **{fine:,}** coins.",
    "{accomplice} livestreamed the heist by accident. Both fined **{fine:,}** coins.",
    "{thief} tried to high-five {accomplice} mid-heist and knocked over a shelf. Both fined **{fine:,}** coins.",
    "{accomplice} got hungry and stopped at the victim's fridge. Both caught! Fined **{fine:,}** coins.",
    "{thief} and {accomplice} started arguing about who should hold the flashlight. Got caught mid-argument. Fined **{fine:,}**.",
    "{accomplice} live-tweeted the heist 'for the memes.' Both fined **{fine:,}** coins.",
    "{thief} had earbuds in. Didn't hear the alarm. {accomplice} was trying to get their attention. Both fined **{fine:,}**.",
    "{accomplice} was allergic to {victim}'s cat. Sneezed 41 times in a row. Both fined **{fine:,}**.",
    "{thief} tried to vault over {victim}'s fence. It was chain link. It was ~2 feet tall. Both fined **{fine:,}**.",
    "{accomplice} accidentally voted in a local election during the heist. Left a paper trail. Both fined **{fine:,}**.",
    "{thief} and {accomplice} both went in through the same small window at the same time. Got stuck. Fined **{fine:,}**.",
    "{accomplice} brought their mom. {victim}'s mom happened to be home. They became friends. Heist abandoned. Fined **{fine:,}**.",
]

# Steal 5-15% of victim's WALLET coins on success (the bank stays un-heistable);
# fine is 10-20% of thief's total wealth (wallet + bank) on fail — banking your
# stack doesn't shrink the penalty, and collection reaches into the bank too.
STEAL_MIN_PCT = 0.05
STEAL_MAX_PCT = 0.15
FINE_MIN_PCT = 0.10
FINE_MAX_PCT = 0.20

# Accomplice cut range
ACCOMPLICE_CUT_MIN = 0.10
ACCOMPLICE_CUT_MAX = 0.50

# Minimum coins the victim must have to be worth robbing
MIN_VICTIM_COINS = 50

# Cooldown in seconds (per user per guild)
HEIST_COOLDOWN = 21600  # 6 hours because 5 minutes is insanely low
# Rob-the-bot punishment. The three mutually exclusive success tiers are
# rolled per attempt (checked rarest-first off a single random.random()):
#   vault = the house's on-hand bucket (0 to HOUSE_HEIST_MAX_PCT of it)
#   boxes = every player's /bank account (0 to BANK_RAID_MAX_PCT of each)
# Anything past the three tiers is a bust → jail.
BOT_HEIST_JAIL_MIN_SECONDS = 1 * 60 * 60   # 1 hour
BOT_HEIST_JAIL_MAX_SECONDS = 36 * 60 * 60  # 36 hours
# Odds tiers and the heist-take band are tuned in economy.py so /pot can
# display the same numbers without a cross-cog import.
from economy import (
    HOUSE_HEIST_MIN_PCT, HOUSE_HEIST_MAX_PCT,
    BOT_HEIST_BOTH_ODDS, BOT_HEIST_BOXES_ODDS, BOT_HEIST_VAULT_ODDS,
)

# Bail: someone ELSE pays a random share of the JAILED user's own wealth
# (wallet + bank) to spring you — so the bigger your stack, the costlier you
# are to free, and an all-banked stack doesn't roll a 1-coin bail.
# Multiplier grows with prior offenses, capped so it doesn't become unpayable.
BAIL_PCT_MIN = 0.25
BAIL_PCT_MAX = 1.00
BAIL_REPEAT_STEP = 0.25  # +25% per prior offense beyond the first
BAIL_REPEAT_CAP = 3.0    # 3× the base bail at most

# Jail TIME escalates the same way: a repeat house-robber serves continuously
# longer, on top of paying more bail. The counter never resets, so a serial
# offender keeps climbing toward the cap. Capped so a sentence stays servable.
JAIL_TIME_REPEAT_STEP = 0.5  # +50% of the base sentence per prior offense
JAIL_TIME_REPEAT_CAP = 4.0   # at most 4× the rolled sentence

# Hard ceiling — bail is capped at the LOWER of:
#   - BAIL_ECONOMY_CAP_PCT × the guild's total wallet coins (players + house), and
#   - a per-offender ceiling that is NO LONGER FLAT: BAIL_HARD_CAP_BASE scaled by
#     the same repeat multiplier as the bail itself, so a serial robber's ceiling
#     climbs (100M → 125M → … up to BAIL_REPEAT_CAP×) instead of being pinned at
#     a flat 100M for everyone.
# Stops a first-offense bail from becoming unpayable in either a rich server
# (cap kicks in near 100M) or a small one (cap kicks in at 25% of all coins).
BAIL_ECONOMY_CAP_PCT = 0.25
BAIL_HARD_CAP_BASE = 100_000_000  # first-offense ceiling; scales up with offenses

# Accomplices are slippery — when a bot heist fails, the accomplice (NOT the
# thief) bolts and avoids jail with this probability. Encourages bringing one.
ACCOMPLICE_ESCAPE_RATE = 0.95

ACCOMPLICE_ESCAPE_FLAVOR = [
    "{accomplice} bolted through the kitchen and was out a side window before the bouncers turned the corner.",
    "{accomplice} ducked into a janitor closet, swapped jackets with a mop, and walked out whistling.",
    "{accomplice} blended into a passing bachelorette party and was three blocks away before anyone noticed.",
    "{accomplice} slipped a $20 to a cocktail waitress and got escorted out the staff entrance.",
    "{accomplice} climbed into a laundry cart and rolled to freedom. Smelled like towels for a week.",
    "{accomplice} simply walked. Calmly. Out the front door. Nobody questions confidence.",
    "{accomplice} faked a heart attack near the valet stand, hopped in their own car during the chaos, and peeled out.",
    "{accomplice} ghosted before security even hit the alarm. They were never even there. Allegedly.",
]

# How often the release-message loop scans for expired sentences.
RELEASE_SCAN_INTERVAL_SECONDS = 30

# Extend-jail: three preset purchase tiers. Capped at +24h total per sentence.
# Keyed by hours added, value is the cost. Non-linear by design.
EXTEND_OPTIONS = {
    1: 100_000_000,
    12: 1_000_000_000,
    24: 4_000_000_000,
}
EXTEND_MAX_TOTAL_SECONDS = 24 * 60 * 60

BOT_SUCCESS_MESSAGES = [
    "**{thief} ROBBED THE HOUSE.** They cracked **{pct}%** of the bot's vault and walked off with **{amount} coins**. The rest stayed bolted down.",
    "**{thief} SOMEHOW DID IT.** They cleared **{amount} coins** ({pct}% of on-hand) before the silent alarm tripped. The bot is rattled but solvent.",
    "**{thief} PULLED OFF A MIRACLE HEIST.** The bot stared blankly as **{amount} coins** — **{pct}%** of the vault — walked out the door.",
]

BOT_BOXES_SUCCESS_MESSAGES = [
    "**{thief} SKIPPED THE VAULT ENTIRELY.** They went straight for the **safe-deposit boxes** and pried **{pct}%** out of **{accounts}** of them — **{amount} coins** of other people's savings.",
    "**{thief} KNEW WHERE THE REAL MONEY WAS.** The vault stayed shut; the **safe-deposit boxes** did not. **{pct}%** skimmed off **{accounts}** account(s) for **{amount} coins**.",
    "**{thief} DRILLED THE SAFE-DEPOSIT WALL.** Box after box popped open — **{pct}%** of **{accounts}** account(s), **{amount} coins** total. Depositors are advised not to check their balance.",
]

BOT_BOXES_EMPTY_MESSAGES = [
    "**{thief} DRILLED INTO THE SAFE-DEPOSIT BOXES**… and found nothing but dust and old love letters. Nobody banks here. Still counts as a win. Somehow.",
    "**{thief} CRACKED THE SAFE-DEPOSIT WALL** — every box was empty. A flawless heist of absolutely nothing.",
]

BOT_BOTH_HEADER = "💎 **THE FULL SWEEP.** One-in-five-thousand. The vault AND the safe-deposit boxes, one job."

BOT_FAIL_MESSAGES = [
    "🚨 **{thief} tried to rob the casino.** The bot saw it coming from a mile away. Security dragged them off to **{hours} hours of casino jail**.",
    "🚨 **{thief} got caught robbing the HOUSE.** Every bouncer in the casino stomped them flat. **Jailed for {hours} hours.** No bets, no gambling.",
    "🚨 **{thief} thought they could out-bot the bot.** They could not. Straight to **casino jail, {hours} hours.**",
    "🚨 **The bot's security mainframe flagged {thief} mid-heist.** Trapped by a thousand dancing emojis. **Jailed for {hours} hours.**",
]

# Posted by the release-message loop when a sentence runs out and no one paid bail.
TIME_SERVED_MESSAGES = [
    "🔓 **{user}** served their entire sentence. No friends, no lawyer, no bail. Just time.",
    "🔓 **{user}** walked out of casino jail. Nobody came. Nobody posted. Cold.",
    "🔓 **{user}** did the full stretch. The casino has new respect for them. Maybe.",
    "🔓 **{user}** has been released. They counted every ceiling tile. Twice.",
    "🔓 **{user}** is back on the floor after doing the full bid. Welcome back.",
    "🔓 The casino doors open. **{user}** shuffles out, blinking. Their cellmate was a stack of dice.",
    "🔓 **{user}**'s sentence is up. They learned nothing. They're already eyeing the vault.",
    "🔓 **{user}** has been released. Their phone has 0 missed calls. Brutal.",
]

# Posted in-channel when someone pays bail.
BAIL_RELEASE_MESSAGES = [
    "💼 **{user}** has a good lawyer — out on bail, courtesy of **{payer}** ({amount} coins).",
    "💼 **{payer}** posted **{amount} coins** to bail **{user}** out of casino jail. Friendship has a price.",
    "💼 Bail set, bail paid. **{user}** walks free thanks to **{payer}**'s {amount}-coin generosity.",
    "💼 **{payer}** slid the bondsman **{amount} coins**. **{user}** is back on the floor. Owe them one.",
    "💼 **{user}** sweet-talked **{payer}** into covering **{amount} coins** of bail. Released.",
    "💼 The cell door clangs open. **{user}** thanks **{payer}** for the **{amount}-coin** wire. Suspiciously fast paperwork.",
]


# ---- Succession-log reveal --------------------------------------------------
# The heist plays out as an APPEND-ONLY log: each beat is added beneath the last
# (nothing is overwritten), then the real outcome lands at the bottom. These are
# the suspense beats shown before the predetermined result is revealed.
HEIST_REVEAL_DELAY = 1.5  # seconds between each new log line

HEIST_BUILDUP_SOLO = [
    "🕵️ {thief} pulls a ski mask down and creeps toward {victim}'s place…",
    "🔓 Working the lock. Tumblers clicking, one by one…",
    "🧤 Inside. Sweeping the place for {victim}'s stash…",
    "💰 Hands on the coins. Now for the getaway…",
]

HEIST_BUILDUP_DUO = [
    "🕵️ {thief} and {accomplice} roll up on {victim}'s place, headlights off…",
    "📡 {accomplice} takes the lookout. {thief} works the lock…",
    "🧤 Both inside now. Four hands moving fast…",
    "💰 Coins bagged. Heading for the exit…",
]

HEIST_BUILDUP_BOT = [
    "🏦 {thief} steps up to the casino vault. Cameras everywhere…",
    "🔦 Killing the lights. The bot's security mainframe hums…",
    "🧨 Drilling into the house's on-hand reserves…",
    "💰 The vault door groans open…",
]

# --- The ransom job --------------------------------------------------------
# RANSOM_ODDS of the time a plain PvP heist escalates into a hostage standoff
# that reaches the victim's BANK. This is the ONLY player-vs-player path into a
# bank account — everything else in the game reads wallet `coins` only — so it
# is deliberately rare, gated on the victim actually having a vault worth
# raiding, and it hands the victim a say in how it ends.
RANSOM_ODDS = 0.01
RANSOM_MIN_BANK = 1_000          # an empty vault isn't worth a kidnapping
RANSOM_SUCCESS_RATE = 0.70       # if it rides, 70% the ransom gets paid
RANSOM_PAYUP_DISCOUNT = 0.60     # settle now and it costs 60% of the demand
RANSOM_TIMEOUT = 90              # seconds the victim has to answer the phone

# Gone-wrong branch: the thief eats a sentence of their own. Deliberately NOT
# routed through increment_bot_heist_offenses — that counter is for robbing the
# house, and a botched kidnapping isn't the same rap sheet.
RANSOM_JAIL_MIN_SECONDS = 2 * 60 * 60
RANSOM_JAIL_MAX_SECONDS = 8 * 60 * 60
RANSOM_BAIL_PCT = 0.20           # of the thief's total wealth; never 0, so bail works

RANSOM_BUILDUP = [
    "🚐 {thief} rolls up on {victim}. No ski mask this time. There's a van…",
    "🕳️ Bag over the head, zip ties, doors slam. This escalated *significantly*…",
    "🏦 {thief} isn't here for pocket change. They want the **vault**…",
    "✂️ A ransom note gets assembled out of casino comp coupons and menu letters…",
    "📠 The note goes out. The demand is specific. The deadline is not…",
    "📞 Somewhere across town, {victim}'s phone starts ringing…",
]

RANSOM_TITLE = "🎬 THE RANSOM JOB…"
RANSOM_STANDOFF_TITLE = "☎️ RANSOM DEMANDED"

RANSOM_PAID_MESSAGES = [
    "wired the ransom from the vault without arguing. **{amount:,} coins** change hands in a parking garage.",
    "paid up. The handoff happens under a highway overpass and nobody makes eye contact. **{amount:,} coins**.",
    "emptied part of the vault into a gym bag. **{amount:,} coins**, no questions, no cops.",
    "coughed up **{amount:,} coins** from the safe-deposit box. The hostage is returned mostly intact.",
]

RANSOM_BLUFF_WIN_MESSAGES = [
    "called the bluff — and {thief} was not bluffing. The vault gets drained for **{amount:,} coins**.",
    "said \"you wouldn't dare.\" {thief} dared. **{amount:,} coins** out of the bank.",
    "refused to negotiate. {thief} negotiated with the bank directly instead. **{amount:,} coins**.",
]

RANSOM_TIMEOUT_MESSAGES = [
    "never answered the phone. {thief} got bored and improvised.",
    "left {thief} on read during an active hostage situation. Bold.",
    "was AFK for their own kidnapping. {thief} took that personally.",
]

RANSOM_BOTCH_MESSAGES = [
    "the hostage chewed through the zip ties, took the van, and drove straight to the police station. {thief} is in a cell.",
    "{thief} used their own phone for the ransom call. Caller ID is undefeated. Straight to jail.",
    "the drop was a sting. Every single person at the handoff was a cop. Every one.",
    "{thief} left the ransom note in the printer tray at work. With their name on the print job.",
    "the hostage turned out to be a much better negotiator than {thief} and talked them into surrendering.",
]

HEIST_INPROGRESS_TITLE = "🎭 Heist in Progress…"
BOT_HEIST_INPROGRESS_TITLE = "🏦 Robbing the House…"
BANK_HEIST_INPROGRESS_TITLE = "🏦 Drilling the Vault…"


# --- The bank-robbery job --------------------------------------------------
# An EXPLICIT alternative to the default wallet pickpocket: `!heist @victim bank`
# (or the slash `target_bank:true`) goes after the victim's /bank vault instead.
# Unlike the ransom job (which fires at random), this is opt-in and carries a
# non-refundable cover charge: the thief burns BANK_HEIST_COST_PCT of their OWN
# wealth up front — gone win or lose — then rolls the long odds. The take band
# is capped at BANK_HEIST_MAX_PCT so one job never empties a vault, and the band
# tops out at the wallet steal's max, keeping the bank no softer a target than a
# pocket. Money moves through economy.bank_heist (bank-only, pure player→player).
BANK_HEIST_COST_PCT = 0.10    # of the thief's wealth, paid up front, non-refundable
BANK_HEIST_SUCCESS = 0.20     # odds the drill actually gets through the vault
BANK_HEIST_MAX_PCT = 0.25     # most of a vault a single job can skim

# A vault under this isn't worth the drill — fall the player back to the wallet.
BANK_HEIST_MIN_BANK = 1_000
# Botched job: a short sentence of the thief's own, with a modest wealth-scaled
# bail so a friend can spring them (never 0, so bail always works).
BANK_HEIST_JAIL_MIN_SECONDS = 1 * 60 * 60   # 1 hour
BANK_HEIST_JAIL_MAX_SECONDS = 6 * 60 * 60   # 6 hours
BANK_HEIST_BAIL_PCT = 0.15

HEIST_BUILDUP_BANK = [
    "🏦 {thief} walks past {victim}'s wallet entirely — they're here for the **vault**…",
    "🧰 Tarps down, drill out, lookout posted. This is a safe-deposit job…",
    "🔩 The bit bites into the vault door. Metal shavings everywhere…",
    "💰 The lock gives. Reaching for the safe-deposit boxes…",
]

BANK_HEIST_SUCCESS_MESSAGES = [
    "cracked **{victim}**'s vault and walked out with **{amount:,} coins** — **{pct}%** of the balance. The bank stopped being the safe place to keep coins.",
    "drilled clean through to **{victim}**'s safe-deposit box and lifted **{amount:,} coins** ({pct}%). Depositors are advised not to check their balance.",
    "bypassed the wallet entirely and skimmed **{pct}%** — **{amount:,} coins** — straight out of **{victim}**'s bank account.",
]

BANK_HEIST_EMPTY_MESSAGES = [
    "cracked **{victim}**'s vault — and found it swept clean. The drill worked; the box did not pay.",
    "got into **{victim}**'s safe-deposit box and found nothing but a note that said 'nice try'.",
]

BANK_HEIST_FAIL_MESSAGES = [
    "🚨 {thief} set off the vault's silent alarm mid-drill. The cover charge is gone and they're doing **{hours}h** in casino jail.",
    "🚨 {thief} drilled into a decoy box wired to the cops. **{hours}h** inside — and the up-front money's already spent.",
    "🚨 {thief} forgot the vault was on a timer. Security scooped them up. **{hours}h**. The cover charge isn't coming back.",
]


def bank_heist_cost(wealth: int) -> int:
    """Up-front, non-refundable cost to attempt a bank heist: BANK_HEIST_COST_PCT
    of the thief's own wealth (wallet + bank), integer floor. == wealth // 10 at
    the default 10%. Pure — the economics live here so they can be tested without
    a Discord client."""
    return scale(wealth, BANK_HEIST_COST_PCT)


def bank_heist_steal_bounds() -> tuple[float, float]:
    """(min, max) fraction of the victim's vault a successful job can skim. The
    success roll never exceeds BANK_HEIST_MAX_PCT, so one job can't empty a vault."""
    return 0.0, BANK_HEIST_MAX_PCT


def bank_heist_gate(*, victim_memorial: bool, victim_shielded: bool, victim_bank: int) -> str | None:
    """Pure refusal gate for the bank-robbery branch. Returns a machine reason
    ('memorial' | 'shielded' | 'empty') or None to proceed. Kept Discord-free so
    the decision can be pinned by tests without a client."""
    if victim_memorial:
        return "memorial"
    if victim_shielded:
        return "shielded"
    if victim_bank < BANK_HEIST_MIN_BANK:
        return "empty"
    return None


class BotHeistConfirmView(discord.ui.View):
    """Confirmation prompt for robbing the house. Makes the risk explicit before any coins move."""

    def __init__(self, cog, guild_id: int, thief: discord.Member, victim: discord.Member, accomplice: discord.Member | None):
        super().__init__(timeout=30)
        self.cog = cog
        self.guild_id = guild_id
        self.thief = thief
        self.victim = victim
        self.accomplice = accomplice
        self.message: discord.Message | None = None
        self.resolved = False

    async def on_timeout(self):
        if self.resolved:
            return
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(content="⌛ Heist call timed out. {} backed away from the vault.".format(self.thief.display_name), embed=None, view=self)
            except discord.HTTPException:
                pass

    async def _reject_if_not_thief(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.thief.id:
            await interaction.response.send_message("Not your heist.", ephemeral=True)
            return True
        return False

    @discord.ui.button(label="Pull the heist", style=discord.ButtonStyle.danger, emoji="🎰")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await self._reject_if_not_thief(interaction):
            return
        self.resolved = True
        for child in self.children:
            child.disabled = True
        channel_id = interaction.channel_id or 0
        embed, jail_view, buildup = await self.cog._execute_bot_heist(self.guild_id, self.thief, self.victim, self.accomplice, channel_id)
        # Swap the confirm prompt for the first beat of the succession log, then
        # let _reveal_heist append the rest one line at a time. On failure the
        # final edit attaches the jail action view (bail / extend).
        intro = discord.Embed(
            title=BOT_HEIST_INPROGRESS_TITLE,
            description=buildup[0],
            color=discord.Color.dark_grey(),
        )
        await interaction.response.edit_message(content=None, embed=intro, view=None)
        await self.cog._reveal_heist(
            interaction.message, buildup, embed,
            view=jail_view, in_progress_title=BOT_HEIST_INPROGRESS_TITLE,
        )
        self.stop()

    @discord.ui.button(label="Back out", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if await self._reject_if_not_thief(interaction):
            return
        self.resolved = True
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content=f"🚪 {self.thief.display_name} walked away from the vault. Wise choice.", embed=None, view=self)
        self.stop()


class _BailButton(discord.ui.Button):
    """Sits on the jail message. Anyone (other than the jailed user) can click."""

    def __init__(self, cog, target_id: int, target_name: str, bail_amount: int, row: int):
        super().__init__(
            label=button_label(f"Bail {target_name} ({format_compact(bail_amount)})"),
            style=discord.ButtonStyle.success,
            emoji="💼",
            row=row,
            custom_id=f"heist:bail:{target_id}",
        )
        self.cog = cog
        self.target_id = target_id

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Server only.", ephemeral=True)
            return
        target = guild.get_member(self.target_id)
        if target is None:
            try:
                target = await guild.fetch_member(self.target_id)
            except (discord.NotFound, discord.HTTPException):
                await interaction.response.send_message("Couldn't find the jailed user anymore.", ephemeral=True)
                return
        text = await self.cog._do_bail(guild, interaction.user, target)
        await interaction.response.send_message(text)
        # If bail succeeded, retire this user's row of buttons on the original message.
        if economy.jail_remaining(guild.id, self.target_id) == 0 and isinstance(self.view, JailActionView):
            self.view.disable_target(self.target_id)
            try:
                await interaction.message.edit(view=self.view)
            except (discord.HTTPException, discord.NotFound):
                pass


class _ExtendOpenButton(discord.ui.Button):
    """Opens an ephemeral picker for extension tiers."""

    def __init__(self, cog, target_id: int, target_name: str, row: int):
        super().__init__(
            label=button_label(f"Extend {target_name}"),
            style=discord.ButtonStyle.danger,
            emoji="⛓️",
            row=row,
            custom_id=f"heist:extend:{target_id}",
        )
        self.cog = cog
        self.target_id = target_id

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Server only.", ephemeral=True)
            return
        target = guild.get_member(self.target_id)
        if target is None:
            try:
                target = await guild.fetch_member(self.target_id)
            except (discord.NotFound, discord.HTTPException):
                await interaction.response.send_message("Couldn't find the jailed user anymore.", ephemeral=True)
                return
        if target.id == interaction.user.id:
            await interaction.response.send_message("🚫 You can't extend your own sentence.", ephemeral=True)
            return
        view = ExtendOptionsView(self.cog, guild.id, interaction.user.id, target)
        await interaction.response.send_message(
            f"How long do you want to keep **{target.display_name}** locked up? Pick a tier:",
            view=view, ephemeral=True,
        )


class JailActionView(discord.ui.View):
    """Sits on the failure-embed message. Lets anyone bail or extend one of the jailed users."""

    def __init__(self, cog, guild_id: int, thief: discord.Member, thief_bail: int,
                 accomplice: discord.Member | None = None, accomplice_bail: int = 0):
        super().__init__(timeout=None)
        self.cog = cog
        self.guild_id = guild_id
        self.thief_id = thief.id
        self.accomplice_id = accomplice.id if accomplice else None
        self.add_item(_BailButton(cog, thief.id, thief.display_name, thief_bail, row=0))
        self.add_item(_ExtendOpenButton(cog, thief.id, thief.display_name, row=0))
        if accomplice and accomplice_bail > 0:
            self.add_item(_BailButton(cog, accomplice.id, accomplice.display_name, accomplice_bail, row=1))
            self.add_item(_ExtendOpenButton(cog, accomplice.id, accomplice.display_name, row=1))

    def disable_target(self, target_id: int):
        for child in list(self.children):
            cid = getattr(child, "custom_id", "") or ""
            if cid.endswith(f":{target_id}"):
                child.disabled = True


class _ExtendTierButton(discord.ui.Button):
    def __init__(self, cog, guild_id: int, payer_id: int, target: discord.Member, hours: int, cost: int):
        super().__init__(
            label=button_label(f"+{hours}h — {format_compact(cost)} coins"),
            style=discord.ButtonStyle.primary,
        )
        self.cog = cog
        self.guild_id = guild_id
        self.payer_id = payer_id
        self.target = target
        self.hours = hours

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.payer_id:
            await interaction.response.send_message("This picker isn't for you.", ephemeral=True)
            return
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Server only.", ephemeral=True)
            return
        ok, text = await self.cog._do_extend_jail(guild, interaction.user, self.target, self.hours)
        for child in self.view.children:
            child.disabled = True
        # Successful extensions need a public announcement so the target (and channel)
        # see what happened — the picker itself is ephemeral, hidden from everyone else.
        # Failures stay ephemeral to avoid leaking "X is broke" to the whole channel.
        if ok:
            await interaction.response.edit_message(content="✅ Extension applied — see the channel.", view=self.view)
            try:
                await interaction.followup.send(text)
            except discord.HTTPException:
                pass
        else:
            await interaction.response.edit_message(content=text, view=self.view)
        self.view.stop()


class ExtendOptionsView(discord.ui.View):
    def __init__(self, cog, guild_id: int, payer_id: int, target: discord.Member):
        super().__init__(timeout=60)
        for hours, cost in sorted(EXTEND_OPTIONS.items()):
            self.add_item(_ExtendTierButton(cog, guild_id, payer_id, target, hours, cost))


class RansomView(discord.ui.View):
    """The hostage standoff. Only the VICTIM can act — it's their vault on the
    table — and the clock is the third option: answer in RANSOM_TIMEOUT seconds
    or the thief improvises.

    Three ways out, and the victim's choice sets the thief's risk too:
      Pay up      — settles now for RANSOM_PAYUP_DISCOUNT of the demand. Certain,
                    cheaper, and the thief walks away clean.
      Call bluff  — rides the RANSOM_SUCCESS_RATE roll: usually the full demand
                    comes out of the vault, but 30% of the time the job collapses
                    and the thief eats a sentence instead.
      Say nothing — same roll as calling the bluff. An AFK victim is never worse
                    off than one who engages, which matters because most heists
                    land on someone who isn't watching the channel.

    Every path settles exactly once (`resolved`), so a double-click or a click
    racing the timeout can't pay the ransom twice."""

    def __init__(self, cog, guild_id: int, thief: discord.Member, victim: discord.Member,
                 accomplice: discord.Member | None, demand: int, payup: int,
                 story: list[str], channel_id: int):
        super().__init__(timeout=RANSOM_TIMEOUT)
        self.cog = cog
        self.guild_id = guild_id
        self.thief = thief
        self.victim = victim
        self.accomplice = accomplice
        self.demand = demand
        self.payup = payup
        self.story = "\n".join(story)
        self.channel_id = channel_id
        self.message: discord.Message | None = None
        self.resolved = False
        # _send_heist reads this to title the suspense log it streams first.
        self.in_progress_title = RANSOM_TITLE

    # ---- helpers ----------------------------------------------------------

    def _claim(self) -> bool:
        """Take the single settlement slot. False if someone already has it."""
        if self.resolved:
            return False
        self.resolved = True
        for child in self.children:
            child.disabled = True
        return True

    def _embed(self, title: str, body: str, color: discord.Color) -> discord.Embed:
        """Resolution embed that keeps the story log above the outcome."""
        return discord.Embed(title=title, description=f"{self.story}\n\n{body}", color=color)

    def _take(self, amount: int) -> tuple[int, str]:
        """Collect `amount` from the victim (bank first) and split the accomplice's
        cut. Returns (coins_actually_taken, extra_flavor_lines)."""
        res = economy.ransom_collect(self.guild_id, self.victim.id, self.thief.id, amount)
        if not res.get("ok"):
            return 0, ""
        got = res["amount"]
        # Stamp the loss so a heist-insurance policy can pay out on it, exactly
        # as a normal wallet heist does (see cogs/heistinsurance.py).
        economy.kv_set(self.guild_id, self.victim.id, "heistins", "last_loss",
                       f"{got}:{int(time.time())}")
        notes = []
        if res["from_bank"] > 0 and res["from_wallet"] > 0:
            notes.append(
                f"-# 🏦 **{format_coins(res['from_bank'])}** came out of the vault and "
                f"**{format_coins(res['from_wallet'])}** off {self.victim.display_name} directly — "
                f"moving it mid-standoff didn't help."
            )
        elif res["from_wallet"] > 0:
            notes.append(
                f"-# 🏦 The vault was already empty. {self.thief.display_name} took "
                f"**{format_coins(res['from_wallet'])}** out of their pockets instead."
            )
        else:
            notes.append(f"-# 🏦 Straight out of {self.victim.display_name}'s bank account.")
        if self.accomplice is not None and got > 0:
            cut = max(1, scale(got, random.uniform(ACCOMPLICE_CUT_MIN, ACCOMPLICE_CUT_MAX)))
            moved = economy.transfer_coins(self.guild_id, self.thief.id, self.accomplice.id, cut)
            if moved.get("ok"):
                notes.append(
                    f"-# 🤝 {self.accomplice.display_name} drove the van and takes a "
                    f"**{format_coins(moved['amount'])}** cut."
                )
        return got, "\n".join(notes)

    def _record(self, success: bool):
        economy.record_game(self.guild_id, self.thief.id, "heist", success)
        if self.accomplice is not None:
            economy.record_game(self.guild_id, self.accomplice.id, "heist", success)

    def _botch(self) -> str:
        """The job collapses: the thief is jailed and the crew eats a fine."""
        seconds = random.randint(RANSOM_JAIL_MIN_SECONDS, RANSOM_JAIL_MAX_SECONDS)
        wealth = economy.get_wealth(self.guild_id, self.thief.id)
        bail = max(500, scale(wealth, RANSOM_BAIL_PCT))
        economy.jail_user(
            self.guild_id, self.thief.id, seconds,
            reason="Kidnapping and attempted extortion",
            bail_amount=bail, channel_id=self.channel_id,
        )
        hours = max(1, round(seconds / 3600))
        body = (
            f"🚔 {fill(random.choice(RANSOM_BOTCH_MESSAGES), thief=self.thief.display_name)}\n\n"
            f"{self.thief.mention} is doing **{hours}h**. Bail: **{format_coins(bail)} coins**. "
            f"{self.victim.mention} keeps every coin."
        )
        if self.accomplice is not None:
            fine_pct = random.uniform(FINE_MIN_PCT, FINE_MAX_PCT)
            fine = max(1, scale(economy.get_wealth(self.guild_id, self.accomplice.id), fine_pct))
            collected = economy.fine_user_wealth(self.guild_id, self.accomplice.id, fine)
            body += (
                f"\n-# 🤝 {self.accomplice.display_name} was driving and got hit with a "
                f"**{format_coins(collected)}** coin fine."
            )
        return body

    def _ride_it_out(self, lead_in: str) -> discord.Embed:
        """The RANSOM_SUCCESS_RATE roll — shared by 'call the bluff' and the timeout."""
        if random.random() < RANSOM_SUCCESS_RATE:
            got, notes = self._take(self.demand)
            self._record(True)
            if got <= 0:
                return self._embed(
                    "🪫 RANSOM UNCOLLECTABLE",
                    f"{lead_in}\n\n💸 …and there was nothing left to take. "
                    f"{self.thief.mention} kidnapped a broke person.",
                    discord.Color.greyple(),
                )
            line = fill(random.choice(RANSOM_BLUFF_WIN_MESSAGES),
                thief=self.thief.display_name, amount=got)
            return self._embed(
                "💰 RANSOM COLLECTED",
                f"{lead_in}\n\n**{self.victim.display_name}** {line}\n{notes}",
                discord.Color.gold(),
            )
        self._record(False)
        return self._embed("🚔 THE JOB FELL APART", f"{lead_in}\n\n{self._botch()}",
                           discord.Color.dark_red())

    # ---- interactions -----------------------------------------------------

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.victim.id:
            await interaction.response.send_message(
                f"You're not the one in the van. Only {self.victim.display_name} can answer this.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Pay the ransom", style=discord.ButtonStyle.success, emoji="💸")
    async def pay(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._claim():
            await interaction.response.send_message("Already settled.", ephemeral=True)
            return
        got, notes = self._take(self.payup)
        self._record(got > 0)
        if got <= 0:
            embed = self._embed(
                "🪫 NOTHING TO PAY WITH",
                f"**{self.victim.display_name}** agreed to pay and then came up empty. "
                f"{self.thief.mention} let them go out of sheer disappointment.",
                discord.Color.greyple(),
            )
        else:
            line = fill(random.choice(RANSOM_PAID_MESSAGES), amount=got)
            embed = self._embed(
                "🤝 RANSOM PAID",
                f"**{self.victim.display_name}** {line}\n{notes}\n\n"
                f"-# Settling early cost {int(RANSOM_PAYUP_DISCOUNT * 100)}% of the "
                f"**{format_coins(self.demand)}** demand — and {self.thief.display_name} walks clean.",
                discord.Color.green(),
            )
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    @discord.ui.button(label="Call their bluff", style=discord.ButtonStyle.danger, emoji="🔫")
    async def bluff(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._claim():
            await interaction.response.send_message("Already settled.", ephemeral=True)
            return
        embed = self._ride_it_out(
            f"**{self.victim.display_name}** refused to pay a single coin.")
        await interaction.response.edit_message(embed=embed, view=self)
        self.stop()

    async def on_timeout(self):
        if not self._claim():
            return
        line = fill(random.choice(RANSOM_TIMEOUT_MESSAGES), thief=self.thief.display_name)
        embed = self._ride_it_out(f"⌛ **{self.victim.display_name}** {line}")
        if self.message:
            try:
                await self.message.edit(embed=embed, view=self)
            except discord.HTTPException:
                pass


class Heist(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._cooldowns = {}  # (guild_id, user_id) -> timestamp

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info("Heist module has been loaded")

    def _check_cooldown(self, guild_id: int, user_id: int) -> int | None:
        """Returns seconds remaining if on cooldown, None if ready."""
        import time
        key = (guild_id, user_id)
        last = self._cooldowns.get(key, 0)
        now = time.time()
        remaining = int(HEIST_COOLDOWN - (now - last))
        if remaining > 0:
            return remaining
        return None

    def _set_cooldown(self, guild_id: int, user_id: int):
        import time
        self._cooldowns[(guild_id, user_id)] = time.time()

    def _build_bot_heist_warning(self, thief: discord.Member, victim: discord.Member, accomplice: discord.Member | None) -> discord.Embed:
        min_h = BOT_HEIST_JAIL_MIN_SECONDS // 3600
        max_h = BOT_HEIST_JAIL_MAX_SECONDS // 3600
        vault_odds = round(1 / BOT_HEIST_VAULT_ODDS)
        boxes_odds = round(1 / BOT_HEIST_BOXES_ODDS)
        both_odds = round(1 / BOT_HEIST_BOTH_ODDS)
        bust_pct = (1.0 - (BOT_HEIST_VAULT_ODDS + BOT_HEIST_BOXES_ODDS + BOT_HEIST_BOTH_ODDS)) * 100
        desc = (
            f"⚠️ {thief.mention}, you're about to **rob the house**. Three ways this pays, one way it doesn't:\n\n"
            f"• **1 in {format_coins(vault_odds)}** — you crack the **vault**: **{int(HOUSE_HEIST_MIN_PCT*100)}–{int(HOUSE_HEIST_MAX_PCT*100)}%** of the house's on-hand coins (uniform random — could be a scratch, could be a fortune).\n"
            f"• **1 in {format_coins(boxes_odds)}** — you skip the vault and pry open the **safe-deposit boxes**: **{int(economy.BANK_RAID_MIN_PCT*100)}–{int(economy.BANK_RAID_MAX_PCT*100)}%** skimmed off every player's `/bank` account (yours is spared).\n"
            f"• **1 in {format_coins(both_odds)}** — **THE FULL SWEEP**: vault AND boxes, one job.\n"
            f"• **Everything else (~{bust_pct:.1f}%):** caught — **casino jail for a random {min_h}–{max_h} hours**. No bets, no gambling.\n"
            f"• A friend can **`/bail`** you out (once per week). Bail scales with the vault — and gets steeper every time you re-offend.\n"
        )
        if accomplice:
            esc_pct = int(ACCOMPLICE_ESCAPE_RATE * 100)
            desc += (
                f"• Your accomplice {accomplice.mention} has a **{esc_pct}% chance to slip the bust** if it goes south — "
                f"the remaining {100 - esc_pct}% they catch their own random sentence and bail.\n"
            )
        desc += "\nThe house almost always wins. Are you sure?"
        return discord.Embed(title="🏦 Robbing the House — Are You Sure?", description=desc, color=discord.Color.orange())

    # ---- Succession-log reveal helpers -----------------------------------

    def _heist_buildup(self, thief: discord.Member, victim: discord.Member, accomplice: discord.Member | None) -> list[str]:
        """Suspense beats for a player-vs-player heist, formatted with names."""
        if accomplice is not None:
            fmt = dict(thief=thief.mention, accomplice=accomplice.mention, victim=victim.display_name)
            lines = HEIST_BUILDUP_DUO
        else:
            fmt = dict(thief=thief.mention, victim=victim.display_name)
            lines = HEIST_BUILDUP_SOLO
        return [fill(line, **fmt) for line in lines]

    def _bot_heist_buildup(self, thief: discord.Member, accomplice: discord.Member | None) -> list[str]:
        """Suspense beats for robbing the house."""
        fmt = dict(thief=thief.mention, accomplice=accomplice.mention if accomplice else "")
        return [fill(line, **fmt) for line in HEIST_BUILDUP_BOT]

    def _bank_heist_buildup(self, thief: discord.Member, victim: discord.Member) -> list[str]:
        """Suspense beats for drilling a player's bank vault."""
        fmt = dict(thief=thief.mention, victim=victim.display_name)
        return [fill(line, **fmt) for line in HEIST_BUILDUP_BANK]

    async def _reveal_heist(self, message: discord.Message, buildup: list[str], final_embed: discord.Embed,
                            *, view: discord.ui.View | None = None,
                            in_progress_title: str = HEIST_INPROGRESS_TITLE):
        """Play the heist as an append-only log on `message`.

        The caller has already sent/edited `message` to show buildup[0]. We append
        each remaining beat beneath the last (never overwriting), then land the
        real outcome at the bottom of the same growing log."""
        if message is None:
            return
        revealed = list(buildup[:1])
        for line in buildup[1:]:
            await asyncio.sleep(HEIST_REVEAL_DELAY)
            revealed.append(line)
            step = discord.Embed(
                title=in_progress_title,
                description="\n".join(revealed),
                color=discord.Color.dark_grey(),
            )
            try:
                await message.edit(embed=step, view=None)
            except discord.HTTPException:
                pass
        await asyncio.sleep(HEIST_REVEAL_DELAY)
        # Keep the whole log, then append the outcome the result embed carried.
        outcome = final_embed.description or ""
        final_embed.description = "\n".join(buildup) + "\n\n" + outcome
        if view is not None:
            # on_timeout has no interaction to reply to — it needs the message.
            view.message = message
        try:
            await message.edit(embed=final_embed, view=view)
        except discord.HTTPException:
            pass

    async def _send_heist(self, ctx_or_interaction, embed: discord.Embed,
                          view: discord.ui.View | None, buildup: list[str] | None):
        """Dispatch a heist result. With no buildup (validation errors, the bot-heist
        confirm prompt, shield blocks) it sends instantly as before; with a buildup
        it streams the succession log."""
        is_slash = isinstance(ctx_or_interaction, discord.Interaction)
        if not buildup:
            if is_slash:
                await ctx_or_interaction.response.send_message(embed=embed, view=view)
                if view is not None:
                    view.message = await ctx_or_interaction.original_response()
            else:
                msg = await ctx_or_interaction.send(embed=embed, view=view)
                if view is not None:
                    view.message = msg
            return
        # Streamed path — outcome already decided/applied (the ransom job is the
        # one exception: its view is still live and settles after the log lands).
        title = getattr(view, "in_progress_title", HEIST_INPROGRESS_TITLE)
        intro = discord.Embed(
            title=title,
            description=buildup[0],
            color=discord.Color.dark_grey(),
        )
        if is_slash:
            await ctx_or_interaction.response.send_message(embed=intro)
            message = await ctx_or_interaction.original_response()
        else:
            message = await ctx_or_interaction.send(embed=intro)
        await self._reveal_heist(message, buildup, embed, view=view, in_progress_title=title)

    def _bail_multiplier(self, offenses: int) -> float:
        """Repeat offenders pay more. Capped so it stays remotely payable."""
        if offenses <= 1:
            return 1.0
        return min(BAIL_REPEAT_CAP, 1.0 + BAIL_REPEAT_STEP * (offenses - 1))

    def _roll_bail(self, guild_id: int, wealth: int, offenses: int) -> int:
        """Bail = random 25-100% of the JAILED user's own wealth (wallet +
        bank) × repeat multiplier, then capped at the LOWER of the per-offender
        hard ceiling (BAIL_HARD_CAP_BASE × the same repeat multiplier —
        dynamic, not a flat 100M) and BAIL_ECONOMY_CAP_PCT × total guild
        economy."""
        mult = self._bail_multiplier(offenses)
        pct = random.uniform(BAIL_PCT_MIN, BAIL_PCT_MAX)
        rolled = scale(wealth, pct * mult)
        effective_cap = int(BAIL_HARD_CAP_BASE * mult)
        econ_cap = scale(economy.get_total_economy(guild_id), BAIL_ECONOMY_CAP_PCT)
        if econ_cap > 0:
            effective_cap = min(effective_cap, econ_cap)
        return max(1, min(rolled, effective_cap))

    def _jail_time_multiplier(self, offenses: int) -> float:
        """Repeat offenders serve longer. Mirrors _bail_multiplier but on time,
        and keeps climbing with every offense until JAIL_TIME_REPEAT_CAP."""
        if offenses <= 1:
            return 1.0
        return min(JAIL_TIME_REPEAT_CAP, 1.0 + JAIL_TIME_REPEAT_STEP * (offenses - 1))

    def _roll_jail_seconds(self, offenses: int = 1) -> int:
        base = random.randint(BOT_HEIST_JAIL_MIN_SECONDS, BOT_HEIST_JAIL_MAX_SECONDS)
        return int(base * self._jail_time_multiplier(offenses))

    async def _execute_bot_heist(self, guild_id: int, thief: discord.Member, victim: discord.Member, accomplice: discord.Member | None, channel_id: int):
        """Run the bot heist after the player has confirmed. Returns (embed, view_or_none, buildup).
        On failure the view carries bail/extend buttons for the channel message;
        buildup is the suspense-log the caller streams before the result."""
        buildup = self._bot_heist_buildup(thief, accomplice)
        victim_coins = economy.get_coins(guild_id, victim.id)
        # One roll, three mutually exclusive success tiers, rarest checked first.
        roll = random.random()
        if roll < BOT_HEIST_BOTH_ODDS:
            outcome = "both"
        elif roll < BOT_HEIST_BOTH_ODDS + BOT_HEIST_BOXES_ODDS:
            outcome = "boxes"
        elif roll < BOT_HEIST_BOTH_ODDS + BOT_HEIST_BOXES_ODDS + BOT_HEIST_VAULT_ODDS:
            outcome = "vault"
        else:
            outcome = None
        success = outcome is not None

        self._set_cooldown(guild_id, thief.id)
        if accomplice:
            self._set_cooldown(guild_id, accomplice.id)
        economy.record_game(guild_id, thief.id, "heist", success)
        if accomplice:
            economy.record_game(guild_id, accomplice.id, "heist", success)

        if success:
            lines = []
            if outcome == "both":
                lines.append(BOT_BOTH_HEADER)
            if outcome in ("vault", "both"):
                heist_pct = random.uniform(HOUSE_HEIST_MIN_PCT, HOUSE_HEIST_MAX_PCT)
                loot = scale(victim_coins, heist_pct)
                if loot > 0:
                    economy.transfer_coins(guild_id, victim.id, thief.id, loot)
                lines.append(fill(random.choice(BOT_SUCCESS_MESSAGES),
                    thief=thief.mention, amount=f"{format_coins(loot)}", pct=int(round(heist_pct * 100)),
                ))
            if outcome in ("boxes", "both"):
                # Crack the safe-deposit boxes: skim a rolled cut of every
                # player /bank account. The thief's own account is spared.
                raid_pct = random.uniform(economy.BANK_RAID_MIN_PCT, economy.BANK_RAID_MAX_PCT)
                raid = economy.bank_raid(guild_id, thief.id, raid_pct)
                if outcome == "both":
                    plural = "s" if raid["accounts"] != 1 else ""
                    if raid["total"] > 0:
                        lines.append(
                            f"🏧 And on the way out — the **safe-deposit boxes**: "
                            f"**{int(round(raid_pct * 100))}%** skimmed off **{raid['accounts']} bank account{plural}** "
                            f"for another **{format_coins(raid['total'])} coins**."
                        )
                    else:
                        lines.append("🏧 The safe-deposit boxes were empty. The vault will have to do.")
                elif raid["total"] > 0:
                    lines.append(fill(random.choice(BOT_BOXES_SUCCESS_MESSAGES),
                        thief=thief.mention, amount=f"{format_coins(raid['total'])}",
                        pct=int(round(raid_pct * 100)), accounts=raid["accounts"],
                    ))
                else:
                    lines.append(fill(random.choice(BOT_BOXES_EMPTY_MESSAGES), thief=thief.mention))
            title = "💎 THE FULL SWEEP" if outcome == "both" else "🏦 HOUSE ROBBED"
            msg = "\n\n".join(lines)
            return discord.Embed(title=title, description=msg, color=discord.Color.gold()), None, buildup

        # Failure: each participant gets their own random sentence + bail amount,
        # both scaled by their own prior bot-heist offenses.
        thief_offenses = economy.increment_bot_heist_offenses(guild_id, thief.id)
        thief_seconds = self._roll_jail_seconds(thief_offenses)
        thief_bail = self._roll_bail(guild_id, economy.get_wealth(guild_id, thief.id), thief_offenses)
        economy.jail_user(
            guild_id, thief.id, thief_seconds,
            reason="Attempted to rob the house",
            bail_amount=thief_bail, channel_id=channel_id,
        )

        thief_hours = max(1, round(thief_seconds / 3600))
        msg = fill(random.choice(BOT_FAIL_MESSAGES), thief=thief.mention, hours=thief_hours)
        msg += f"\n\n💰 Bail set at **{format_coins(thief_bail)} coins** (offense #{thief_offenses}). Use the buttons below — or `/bail` — once per week, per inmate."

        # Accomplice: 95% chance to slip out of the bust entirely — no jail, no
        # offense bump, no bail. Only the thief eats the full consequence in that case.
        accomplice_jailed = False
        accomplice_bail = 0
        if accomplice:
            if random.random() < ACCOMPLICE_ESCAPE_RATE:
                escape_line = fill(random.choice(ACCOMPLICE_ESCAPE_FLAVOR), accomplice=accomplice.mention)
                msg += f"\n\n🏃 {escape_line} **{accomplice.display_name}** walks free."
            else:
                acc_offenses = economy.increment_bot_heist_offenses(guild_id, accomplice.id)
                acc_seconds = self._roll_jail_seconds(acc_offenses)
                accomplice_bail = self._roll_bail(guild_id, economy.get_wealth(guild_id, accomplice.id), acc_offenses)
                economy.jail_user(
                    guild_id, accomplice.id, acc_seconds,
                    reason="Accomplice in house robbery",
                    bail_amount=accomplice_bail, channel_id=channel_id,
                )
                accomplice_jailed = True
                acc_hours = max(1, round(acc_seconds / 3600))
                msg += (
                    f"\n\n{accomplice.mention} caught their own **{acc_hours}-hour** sentence "
                    f"(offense #{acc_offenses}). Bail: **{format_coins(accomplice_bail)} coins**."
                )
        embed = discord.Embed(title="🚔 CAUGHT ROBBING THE HOUSE", description=msg, color=discord.Color.dark_red())
        # Only attach an accomplice row of bail/extend buttons if the accomplice
        # actually got jailed; otherwise there's no one to bail.
        view_accomplice = accomplice if accomplice_jailed else None
        view = JailActionView(self, guild_id, thief, thief_bail, view_accomplice, accomplice_bail)
        return embed, view, buildup

    async def _run_bank_heist(self, guild_id: int, thief: discord.Member, victim: discord.Member,
                              channel_id: int) -> tuple[discord.Embed, discord.ui.View | None, list[str] | None]:
        """The explicit bank-robbery mode. Reached from _run_heist once the shared
        guards (self/bot/memorial/jail/cooldown) have passed. Charges the thief a
        non-refundable cover charge, then rolls BANK_HEIST_SUCCESS: on a hit it
        skims the victim's /bank vault via economy.bank_heist; on a miss the
        thief eats a short sentence and the cover charge is simply gone."""
        victim_memorial = economy.is_memorial(victim.id)
        victim_shielded = (
            economy.kv_get(guild_id, victim.id, "heistshield", "active_date", "") == economy.today_str()
        )
        victim_bank = economy.bank_balance(guild_id, victim.id)
        reason = bank_heist_gate(
            victim_memorial=victim_memorial,
            victim_shielded=victim_shielded,
            victim_bank=victim_bank,
        )
        if reason == "memorial":
            return discord.Embed(
                description="kev2tall's vault is sealed. Leave the memorial be. 🕊️",
                color=discord.Color.red(),
            ), None, None
        if reason == "shielded":
            # Burn the cooldown so a shield can't be probed for free, but charge
            # nothing — the attempt never got off the ground.
            self._set_cooldown(guild_id, thief.id)
            return discord.Embed(
                title="🛡️ Heist Blocked!",
                description=(
                    f"{thief.mention} tried to drill **{victim.display_name}**'s vault and bounced "
                    f"straight off an active **Heist Shield**. Nothing taken, nothing charged. "
                    f"The shield holds for the rest of the day."
                ),
                color=discord.Color.blue(),
            ), None, None
        if reason == "empty":
            return discord.Embed(
                description=(
                    f"**{victim.display_name}**'s bank vault holds under **{format_coins(BANK_HEIST_MIN_BANK)}** coins "
                    f"— not worth cracking. Try their wallet instead (`!heist @{victim.display_name}`)."
                ),
                color=discord.Color.red(),
            ), None, None

        # Commit. Burn the cover charge off the thief's own wealth (wallet first,
        # then bank) — gone whether the job lands or not — and lock the cooldown.
        self._set_cooldown(guild_id, thief.id)
        cost = bank_heist_cost(economy.get_wealth(guild_id, thief.id))
        paid_cost = economy.fine_user_wealth(guild_id, thief.id, cost) if cost > 0 else 0

        success = random.random() < BANK_HEIST_SUCCESS
        economy.record_game(guild_id, thief.id, "heist", success)
        buildup = self._bank_heist_buildup(thief, victim)

        if success:
            lo, hi = bank_heist_steal_bounds()
            pct = random.uniform(lo, hi)
            res = economy.bank_heist(guild_id, victim.id, thief.id, pct)
            taken = res.get("amount", 0) if res.get("ok") else 0
            if taken > 0:
                # Stamp the loss so heist insurance covers a vault job like any
                # other robbery (see cogs/heistinsurance.py).
                economy.kv_set(guild_id, victim.id, "heistins", "last_loss", f"{taken}:{int(time.time())}")
                msg = f"{thief.mention} " + fill(random.choice(BANK_HEIST_SUCCESS_MESSAGES),
                    victim=victim.display_name, amount=taken, pct=int(round(pct * 100)),
                )
            else:
                msg = f"{thief.mention} " + fill(random.choice(BANK_HEIST_EMPTY_MESSAGES),
                    victim=victim.display_name,
                )
            msg += f"\n-# 💸 Cover charge: **{format_coins(paid_cost)}** coins ({int(BANK_HEIST_COST_PCT * 100)}% of your worth), gone either way."
            return discord.Embed(title="🏦 VAULT CRACKED", description=msg, color=discord.Color.gold()), None, buildup

        # Botched: the cover charge is already spent; the thief catches a sentence.
        seconds = random.randint(BANK_HEIST_JAIL_MIN_SECONDS, BANK_HEIST_JAIL_MAX_SECONDS)
        bail = max(500, scale(economy.get_wealth(guild_id, thief.id), BANK_HEIST_BAIL_PCT))
        economy.jail_user(
            guild_id, thief.id, seconds,
            reason="Attempted bank vault robbery",
            bail_amount=bail, channel_id=channel_id,
        )
        hours = max(1, round(seconds / 3600))
        msg = fill(random.choice(BANK_HEIST_FAIL_MESSAGES), thief=thief.mention, hours=hours)
        msg += (
            f"\n\n💸 Cover charge lost: **{format_coins(paid_cost)}** coins. "
            f"Bail set at **{format_coins(bail)} coins**. Use the buttons below — or `/bail`."
        )
        embed = discord.Embed(title="🚔 VAULT JOB BOTCHED", description=msg, color=discord.Color.dark_red())
        view = JailActionView(self, guild_id, thief, bail)
        return embed, view, buildup

    async def _run_heist(self, guild_id: int, thief: discord.Member, victim: discord.Member, accomplice: discord.Member = None, channel_id: int = 0, target_bank: bool = False) -> tuple[discord.Embed, discord.ui.View | None, list[str] | None]:
        """Validate and run a heist. Returns (embed, view, buildup).

        - view is non-None when the caller must show a confirmation prompt first.
        - buildup is non-None only for a resolved player-vs-player heist; the caller
          streams those beats as a succession log. Validation errors and the
          bot-heist confirm prompt return buildup=None to send instantly."""

        # Validation
        if thief.id == victim.id:
            return discord.Embed(description="You can't rob yourself!", color=discord.Color.red()), None, None

        if accomplice and accomplice.id == victim.id:
            return discord.Embed(description="Your accomplice can't be the victim!", color=discord.Color.red()), None, None

        if accomplice and accomplice.id == thief.id:
            return discord.Embed(description="You can't be your own accomplice!", color=discord.Color.red()), None, None

        # Rob-the-bot is allowed (victim.bot == True with victim == this bot).
        # Other bots are still off-limits — they don't have wallets you can touch.
        targeting_house = victim.id == self.bot.user.id if self.bot.user else False
        if victim.bot and not targeting_house:
            return discord.Embed(description="You can't rob that bot. No wallet, no dice.", color=discord.Color.red()), None, None

        # kev2tall is a memorial player. Trying to heist him doesn't rob him —
        # it backfires: the would-be thief's entire wallet is emptied into his
        # balance as penance. Framed as a "logic error" for flavor.
        if economy.is_memorial(victim.id):
            bal = economy.get_coins(guild_id, thief.id)
            if bal > 0:
                economy.transfer_coins(guild_id, thief.id, economy.MEMORIAL_USER_ID, bal)
            return discord.Embed(
                description=(
                    "There was a logic error trying to complete the heist against kev2tall. "
                    "I've gone ahead and taken care of your wallet. 🕊️"
                ),
                color=discord.Color.red(),
            ), None, None
        if economy.is_memorial(thief.id) or (accomplice and economy.is_memorial(accomplice.id)):
            return discord.Embed(description="kev2tall doesn't run heists anymore. Rest easy, brother. 🕊️", color=discord.Color.red()), None, None

        # Jail check (can't rob while jailed)
        jmsg = economy.jail_message(guild_id, thief.id)
        if jmsg:
            return discord.Embed(description=jmsg, color=discord.Color.red()), None, None
        if accomplice:
            jmsg = economy.jail_message(guild_id, accomplice.id)
            if jmsg:
                return discord.Embed(description=f"{accomplice.display_name} is in jail: {jmsg}", color=discord.Color.red()), None, None

        # Cooldown check
        remaining = self._check_cooldown(guild_id, thief.id)
        if remaining:
            minutes, seconds = divmod(remaining, 60)
            return discord.Embed(description=f"You're laying low after your last heist. Try again in **{minutes}m {seconds}s**.", color=discord.Color.red()), None, None

        if accomplice:
            remaining = self._check_cooldown(guild_id, accomplice.id)
            if remaining:
                minutes, seconds = divmod(remaining, 60)
                return discord.Embed(description=f"{accomplice.display_name} is laying low after their last heist. Try again in **{minutes}m {seconds}s**.", color=discord.Color.red()), None, None

        # Check balances
        victim_coins = economy.get_coins(guild_id, victim.id)

        # A plain heist needs a wallet worth robbing; a BANK heist checks the
        # victim's vault instead (inside _run_bank_heist), so skip this gate.
        if not target_bank and victim_coins < MIN_VICTIM_COINS:
            return discord.Embed(description=f"{victim.display_name} only has **{format_coins(victim_coins)}** coins. Not worth the risk!", color=discord.Color.red()), None, None

        # --- Robbing the house (the bot itself) ---
        # Don't auto-execute — surface the risk and require confirmation. The view will call _execute_bot_heist on confirm.
        if targeting_house:
            warning = self._build_bot_heist_warning(thief, victim, accomplice)
            view = BotHeistConfirmView(self, guild_id, thief, victim, accomplice)
            return warning, view, None

        # --- Bank-robbery mode (opt-in) --------------------------------------
        # `target_bank` goes after the victim's /bank vault instead of their
        # wallet. It owns its own shield/empty-vault gate and skips the ransom
        # and wallet paths entirely. Accomplices don't factor into a vault job.
        if target_bank:
            return await self._run_bank_heist(guild_id, thief, victim, channel_id)

        # Heist Shield: the victim must have ACTIVATED a shield (via /use) earlier
        # today. An active shield blocks every heist against them for the rest of
        # the calendar day — it is NOT consumed per attack and never auto-fires
        # from inventory. Checked only here, after every other validation passed.
        if economy.kv_get(guild_id, victim.id, "heistshield", "active_date", "") == economy.today_str():
            embed = discord.Embed(
                title="🛡️ Heist Blocked!",
                description=(
                    f"{thief.mention} crept up on **{victim.display_name}** — and walked "
                    f"straight into an active **Heist Shield**. The attempt fizzles. The "
                    f"shield holds for the rest of the day."
                ),
                color=discord.Color.blue(),
            )
            self._set_cooldown(guild_id, thief.id)
            if accomplice is not None:
                self._set_cooldown(guild_id, accomplice.id)
            return embed, None, None

        # --- The ransom job ---------------------------------------------------
        # RANSOM_ODDS of the time this stops being a pickpocket job and becomes a
        # hostage standoff over the victim's BANK — the only PvP path that reads
        # a bank account at all. Requires a vault actually worth raiding;
        # otherwise fall through to the ordinary heist.
        #
        # The outcome is NOT decided here. RansomView settles it when the victim
        # answers (or lets the clock run out), so the cooldown is burned here but
        # record_game happens there, once, on the real result.
        victim_bank = economy.bank_balance(guild_id, victim.id)
        if victim_bank >= RANSOM_MIN_BANK and random.random() < RANSOM_ODDS:
            self._set_cooldown(guild_id, thief.id)
            if accomplice is not None:
                self._set_cooldown(guild_id, accomplice.id)
            pct = random.uniform(economy.RANSOM_MIN_PCT, economy.RANSOM_MAX_PCT)
            demand = max(1, scale(victim_bank, pct))
            payup = max(1, scale(demand, RANSOM_PAYUP_DISCOUNT))
            ransom_buildup = [fill(line, thief=thief.mention, victim=victim.display_name)
                              for line in RANSOM_BUILDUP]
            deadline = int(time.time()) + RANSOM_TIMEOUT
            crew = f" {accomplice.mention} is driving." if accomplice is not None else ""
            standoff = discord.Embed(
                title=RANSOM_STANDOFF_TITLE,
                description=(
                    f"📟 {thief.mention} has **{victim.display_name}** in the back of a van "
                    f"and is demanding **{format_coins(demand)} coins** out of their bank account.{crew}\n\n"
                    f"{victim.mention} — **it's your call**, and the clock runs out "
                    f"<t:{deadline}:R>:\n"
                    f"💸 **Pay the ransom** — settle right now for **{format_coins(payup)}** "
                    f"({int(RANSOM_PAYUP_DISCOUNT * 100)}% of the demand). Certain, cheaper, "
                    f"and they walk away clean.\n"
                    f"🔫 **Call their bluff** — pay nothing yet. Most of the time they drain "
                    f"the full **{format_coins(demand)}** anyway, but it can fall apart badly for them.\n\n"
                    f"-# Say nothing and they'll improvise. That's the same roll as calling the bluff."
                ),
                color=discord.Color.orange(),
            )
            view = RansomView(self, guild_id, thief, victim, accomplice,
                              demand, payup, ransom_buildup, channel_id)
            return standoff, view, ransom_buildup

        is_duo = accomplice is not None
        buildup = self._heist_buildup(thief, victim, accomplice)
        success_rate = DUO_SUCCESS_RATE if is_duo else SOLO_SUCCESS_RATE
        success = random.random() < success_rate

        if success:
            # Calculate stolen amount
            steal_pct = random.uniform(STEAL_MIN_PCT, STEAL_MAX_PCT)
            stolen = max(1, scale(victim_coins, steal_pct))

            economy.transfer_coins(guild_id, victim.id, thief.id, stolen)
            # Stamp the victim's most recent robbery loss so a heist-insurance
            # policy can pay out on it (see cogs/heistinsurance.py). Stored as
            # "amount:unix_ts" — insurance-agnostic; we record it for everyone.
            economy.kv_set(guild_id, victim.id, "heistins", "last_loss", f"{stolen}:{int(time.time())}")

            if is_duo:
                # Accomplice gets a cut
                cut_pct = random.uniform(ACCOMPLICE_CUT_MIN, ACCOMPLICE_CUT_MAX)
                cut = max(1, scale(stolen, cut_pct))
                economy.transfer_coins(guild_id, thief.id, accomplice.id, cut)
                thief_take = stolen - cut

                msg_template = random.choice(DUO_SUCCESS_MESSAGES)
                msg = fill(msg_template, thief=thief.mention, accomplice=accomplice.mention, victim=victim.display_name, amount=stolen)
                msg += f"\n\n{thief.display_name} keeps **{format_coins(thief_take)}** coins, {accomplice.display_name} gets a **{format_coins(cut)}** coin cut ({int(cut_pct * 100)}%)."
            else:
                msg_template = random.choice(SOLO_SUCCESS_MESSAGES)
                msg = f"{thief.mention} " + fill(msg_template, victim=victim.display_name, amount=stolen)

            embed = discord.Embed(title="Heist Successful!", description=msg, color=discord.Color.green())

        else:
            # Fine is a cut of total wealth (wallet + bank) and collection
            # falls through wallet → bank, so a banked stack pays full freight.
            fine_pct = random.uniform(FINE_MIN_PCT, FINE_MAX_PCT)
            fine = max(1, scale(economy.get_wealth(guild_id, thief.id), fine_pct))

            economy.fine_user_wealth(guild_id, thief.id, fine)

            if is_duo:
                accomplice_wealth = economy.get_wealth(guild_id, accomplice.id)
                accomplice_fine = max(1, scale(accomplice_wealth, fine_pct))
                economy.fine_user_wealth(guild_id, accomplice.id, accomplice_fine)

                msg_template = random.choice(DUO_FAIL_MESSAGES)
                msg = fill(msg_template, thief=thief.mention, accomplice=accomplice.mention, victim=victim.display_name, fine=fine)
                msg += f"\n\n{accomplice.display_name} was also fined **{format_coins(accomplice_fine)}** coins."
            else:
                msg_template = random.choice(SOLO_FAIL_MESSAGES)
                msg = f"{thief.mention} " + fill(msg_template, victim=victim.display_name, fine=fine)

            embed = discord.Embed(title="Heist Failed!", description=msg, color=discord.Color.red())

        # Set cooldowns
        self._set_cooldown(guild_id, thief.id)
        if is_duo:
            self._set_cooldown(guild_id, accomplice.id)

        # Track stats
        economy.record_game(guild_id, thief.id, "heist", success)
        if is_duo:
            economy.record_game(guild_id, accomplice.id, "heist", success)

        return embed, None, buildup

    @commands.command(aliases=['rob', 'steal'])
    async def heist(self, ctx, victim: discord.Member = None, *args: str):
        """Rob another user's coins! Bring an accomplice (`@partner`) for better
        odds, or add `bank` to drill their vault instead of their wallet."""
        if victim is None:
            await ctx.send("Usage: `!heist @victim`, `!heist @victim @accomplice`, or `!heist @victim bank`")
            return
        # Trailing tokens may be the keyword `bank` and/or an accomplice mention.
        target_bank = False
        accomplice = None
        for token in args:
            if token.lower() in ("bank", "vault", "boxes"):
                target_bank = True
                continue
            try:
                accomplice = await commands.MemberConverter().convert(ctx, token)
            except commands.BadArgument:
                await ctx.send(f"Couldn't read `{token}` — use an `@accomplice` and/or `bank`.")
                return
        embed, view, buildup = await self._run_heist(
            ctx.guild.id, ctx.author, victim, accomplice, ctx.channel.id, target_bank=target_bank,
        )
        await self._send_heist(ctx, embed, view, buildup)

    @app_commands.command(name="heist", description="Attempt to steal coins from another user")
    @app_commands.describe(
        victim="The person to rob",
        accomplice="Optional partner in crime (gets 10-50% cut, improves odds)",
        target_bank="Go after their bank vault instead of their wallet — costs 10% of your worth",
    )
    async def heist_slash(self, interaction: discord.Interaction, victim: discord.Member,
                          accomplice: discord.Member = None, target_bank: bool = False):
        embed, view, buildup = await self._run_heist(
            interaction.guild_id, interaction.user, victim, accomplice,
            interaction.channel_id or 0, target_bank=target_bank,
        )
        await self._send_heist(interaction, embed, view, buildup)

    def _format_duration(self, seconds: int) -> str:
        h, rem = divmod(max(0, seconds), 3600)
        m, s = divmod(rem, 60)
        parts = []
        if h:
            parts.append(f"{h}h")
        if m:
            parts.append(f"{m}m")
        parts.append(f"{s}s")
        return " ".join(parts)

    def _format_jail_status(self, member: discord.Member) -> str:
        remaining = economy.jail_remaining(member.guild.id, member.id)
        if remaining <= 0:
            return f"✅ **{member.display_name}** is not in jail. Free to gamble."
        info = economy.get_jail_info(member.guild.id, member.id) or {}
        bail = info.get("bail_amount", 0)
        line = f"🚔 **{member.display_name}** is in casino jail for **{self._format_duration(remaining)}**."
        if bail and bail > 0:
            cd = economy.bail_cooldown_remaining(member.guild.id, member.id)
            if cd > 0:
                line += f"\n💰 Bail is **{format_coins(bail)} coins**, but they were already bailed recently — eligible again in **{self._format_duration(cd)}**."
            else:
                line += f"\n💰 Bail is **{format_coins(bail)} coins**. A friend can `/bail @{member.display_name}`."
        return line

    jail_group = app_commands.Group(name="jail", description="Casino jail — check status or extend a sentence")

    @commands.command(name="jail")
    @commands.guild_only()
    async def jail_prefix(self, ctx, member: discord.Member = None):
        """Check whether you (or someone else) is in casino jail."""
        target = member or ctx.author
        await ctx.send(self._format_jail_status(target))

    @jail_group.command(name="status", description="Check casino jail status")
    @app_commands.describe(member="User to check (defaults to you)")
    async def jail_status_slash(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        await interaction.response.send_message(self._format_jail_status(target))

    # ---- Inmate roster ---------------------------------------------------

    def _resolve_display_name(self, guild: discord.Guild, user_id: int) -> str:
        member = guild.get_member(user_id)
        if member:
            return member.display_name
        return f"User {user_id}"

    def _build_inmates_embed(self, guild: discord.Guild) -> discord.Embed:
        rows = economy.get_active_jails(guild.id)
        if not rows:
            return discord.Embed(
                title="🏛️ Casino Jail",
                description="✅ The cells are empty. Everyone's law-abiding right now.",
                color=discord.Color.green(),
            )

        embed = discord.Embed(
            title=f"🏛️ Casino Jail — {len(rows)} inmate{'s' if len(rows) != 1 else ''}",
            description="Sorted by soonest release.",
            color=discord.Color.dark_red(),
        )
        # Discord caps embeds at 25 fields. If we somehow get more inmates than
        # that, show the first 24 and note the overflow.
        display_rows = rows[:24]
        now = time.time()
        for row in display_rows:
            name = self._resolve_display_name(guild, row["user_id"])
            remaining = max(0, int(row["until_ts"] - now))
            reason = row["reason"] or "—"
            bail = row["bail_amount"]
            extended = row["extended_seconds"]
            value_lines = [
                f"**Crime:** {reason}",
                f"**Released in:** {self._format_duration(remaining)}",
            ]
            if bail and bail > 0:
                value_lines.append(f"**Bail:** {format_coins(bail)} coins")
            else:
                value_lines.append("**Bail:** _not available_")
            if extended and extended > 0:
                value_lines.append(f"**Sentence extended by:** {self._format_duration(extended)}")
            embed.add_field(name=name, value="\n".join(value_lines), inline=False)
        if len(rows) > len(display_rows):
            embed.set_footer(text=f"+ {len(rows) - len(display_rows)} more inmate(s) not shown")
        return embed

    @commands.command(name="inmates", aliases=["jailroster", "lockdown"])
    @commands.guild_only()
    async def inmates_prefix(self, ctx):
        """List every user currently sitting in casino jail."""
        await ctx.send(embed=self._build_inmates_embed(ctx.guild))

    @app_commands.command(name="inmates", description="List every user currently in casino jail")
    async def inmates_slash(self, interaction: discord.Interaction):
        await interaction.response.send_message(embed=self._build_inmates_embed(interaction.guild))

    # ---- Bail ------------------------------------------------------------

    async def _do_bail(self, guild: discord.Guild, payer: discord.Member, jailed: discord.Member) -> str:
        if jailed is None:
            return "Usage: `!bail @user` — pay someone's bail to spring them out of casino jail. If you're jailed, you can only bail yourself."
        if jailed.bot:
            return "The house doesn't accept bail for itself or its bouncers."
        # Rule: a jailed user may bail ONLY themselves out, not anyone else.
        payer_jailed = economy.jail_remaining(guild.id, payer.id) > 0
        is_self = jailed.id == payer.id
        if payer_jailed and not is_self:
            return "🚫 You're in jail. You can only bail **yourself** out — not anyone else. Make some calls."

        result = economy.pay_bail(guild.id, jailed.id, payer.id)
        if result["ok"]:
            amount = result["amount"]
            msg = fill(random.choice(BAIL_RELEASE_MESSAGES),
                user=jailed.display_name, payer=payer.display_name, amount=f"{format_coins(amount)}",
            )
            return msg

        err = result.get("error")
        if err == "not_jailed":
            return f"✅ **{jailed.display_name}** isn't in casino jail. Save your coins."
        if err == "sentence_done":
            return f"✅ **{jailed.display_name}**'s sentence is already up. Hang tight — the doors will open momentarily."
        if err == "no_bail":
            return f"⛔ **{jailed.display_name}** doesn't have a bail set. They have to serve it out."
        if err == "cooldown":
            cd = result.get("cooldown_remaining", 0)
            return f"⏳ **{jailed.display_name}** was bailed out too recently. They're eligible again in **{self._format_duration(cd)}**."
        if err == "broke":
            return f"💸 You'd need **{format_coins(result.get('need', 0))} coins** to post bail. You have **{format_coins(result.get('have', 0))}**."
        return "⚠️ Bail attempt failed (database error). Try again in a moment."

    @commands.command(name="bail")
    @commands.guild_only()
    async def bail_prefix(self, ctx, member: discord.Member = None):
        """Pay another user's bail to release them from casino jail."""
        msg = await self._do_bail(ctx.guild, ctx.author, member)
        await ctx.send(msg)

    @app_commands.command(name="bail", description="Pay someone else's bail to release them from casino jail")
    @app_commands.describe(member="The jailed user you're bailing out")
    async def bail_slash(self, interaction: discord.Interaction, member: discord.Member):
        msg = await self._do_bail(interaction.guild, interaction.user, member)
        await interaction.response.send_message(msg)

    # ---- Extend jail ------------------------------------------------------

    def _extend_options_summary(self) -> str:
        return ", ".join(f"+{h}h = **{format_coins(c)}**" for h, c in sorted(EXTEND_OPTIONS.items()))

    async def _do_extend_jail(self, guild: discord.Guild, payer: discord.Member, target: discord.Member, hours: int) -> tuple[bool, str]:
        """Run an extension attempt. Returns (succeeded, message)."""
        if target is None:
            return False, f"Usage: `!extendjail @user <hours>` — options: {self._extend_options_summary()}."
        if target.bot:
            return False, "You can't extend a bot's sentence. They have nothing but time anyway."
        if target.id == payer.id:
            return False, "🚫 You can't extend your own sentence. Even Houdini didn't try that."
        if hours not in EXTEND_OPTIONS:
            return False, f"Pick one of the preset tiers: {self._extend_options_summary()}."

        additional_seconds = hours * 3600
        cost = EXTEND_OPTIONS[hours]
        result = economy.extend_jail(
            guild.id, target.id, payer.id,
            additional_seconds=additional_seconds, cost=cost,
            max_total_extension_seconds=EXTEND_MAX_TOTAL_SECONDS,
        )
        if result["ok"]:
            new_extended = result["extended_seconds"]
            return True, (
                f"⛓️ **{payer.display_name}** slipped the warden **{format_coins(cost)} coins** to keep "
                f"**{target.mention}** in their cell **+{hours}h** longer. "
                f"Total extension on this sentence: **{self._format_duration(new_extended)}** / "
                f"**{self._format_duration(EXTEND_MAX_TOTAL_SECONDS)}** cap."
            )

        err = result.get("error")
        if err == "not_jailed":
            return False, f"✅ **{target.display_name}** isn't in casino jail. Nothing to extend."
        if err == "sentence_done":
            return False, f"✅ **{target.display_name}**'s sentence is already over. The doors are opening."
        if err == "cap":
            already = result.get("already_extended", 0)
            return False, (
                f"⛓️ **{target.display_name}**'s sentence has already been extended "
                f"**{self._format_duration(already)}** of the **{self._format_duration(EXTEND_MAX_TOTAL_SECONDS)}** cap. "
                f"Adding {hours}h would blow past it."
            )
        if err == "broke":
            return False, f"💸 Extending **{target.display_name}** by **{hours}h** costs **{format_coins(result.get('need', cost))} coins**. You have **{format_coins(result.get('have', 0))}**."
        if err == "self":
            return False, "🚫 You can't extend your own sentence."
        if err == "memorial":
            return False, "🕊️ kev2tall doesn't do time. Leave the memorial be."
        if err == "invalid_amount":
            return False, "Pick a valid extension tier."
        return False, "⚠️ Extension failed (database error). Try again in a moment."

    @commands.command(name="extendjail", aliases=["lockup"])
    @commands.guild_only()
    async def extendjail_prefix(self, ctx, member: discord.Member = None, hours: int = 0):
        """Pay coins to keep someone in casino jail longer (preset tiers only)."""
        _ok, msg = await self._do_extend_jail(ctx.guild, ctx.author, member, hours)
        await ctx.send(msg)

    @jail_group.command(name="extend", description="Pay coins to keep someone in casino jail longer")
    @app_commands.describe(
        member="The jailed user whose sentence you want to extend",
        hours="Extension tier",
    )
    @app_commands.choices(hours=[
        app_commands.Choice(name="+1 hour — 100,000,000 coins", value=1),
        app_commands.Choice(name="+12 hours — 1,000,000,000 coins", value=12),
        app_commands.Choice(name="+24 hours — 4,000,000,000 coins", value=24),
    ])
    async def jail_extend_slash(self, interaction: discord.Interaction, member: discord.Member, hours: app_commands.Choice[int]):
        _ok, msg = await self._do_extend_jail(interaction.guild, interaction.user, member, hours.value)
        await interaction.response.send_message(msg)

    # ---- Release-message loop --------------------------------------------

    async def cog_load(self):
        if not self._release_loop.is_running():
            self._release_loop.start()

    async def cog_unload(self):
        if self._release_loop.is_running():
            self._release_loop.cancel()

    @tasks.loop(seconds=RELEASE_SCAN_INTERVAL_SECONDS)
    async def _release_loop(self):
        try:
            expired = economy.get_expired_jails()
        except Exception:
            logger.exception("release loop: failed to scan expired jails")
            return
        for row in expired:
            guild_id = row["guild_id"]
            user_id = row["user_id"]
            channel_id = row["channel_id"]
            # Always clear the row, even if we can't announce — otherwise it lingers forever.
            try:
                if not channel_id:
                    economy.clear_expired_jail(guild_id, user_id)
                    continue
                channel = self.bot.get_channel(channel_id)
                if channel is None:
                    try:
                        channel = await self.bot.fetch_channel(channel_id)
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        economy.clear_expired_jail(guild_id, user_id)
                        continue
                # Resolve a display name. Fall back to a mention if member isn't cached.
                display = None
                guild = self.bot.get_guild(guild_id)
                if guild:
                    member = guild.get_member(user_id)
                    if member:
                        display = member.display_name
                if display is None:
                    display = f"<@{user_id}>"
                text = fill(random.choice(TIME_SERVED_MESSAGES), user=display)
                try:
                    await channel.send(text)
                except (discord.Forbidden, discord.HTTPException):
                    logger.warning(f"release loop: couldn't post release for user {user_id} in channel {channel_id}")
                economy.clear_expired_jail(guild_id, user_id)
            except Exception:
                logger.exception(f"release loop: error processing jail row guild={guild_id} user={user_id}")
                # Best-effort cleanup so the row doesn't keep failing.
                try:
                    economy.clear_expired_jail(guild_id, user_id)
                except Exception:
                    pass

    @_release_loop.before_loop
    async def _before_release_loop(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Heist(bot))

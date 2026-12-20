"""Betting on credit — Big Sal fronts the part of a bet the wallet can't cover.

`/bet red 200%` with 1,000 coins stakes 2,000: the player's 1,000 plus 1,000
Sal lends on the spot. The loan is the loanshark's ordinary loan row (cog_kv
namespace "loanshark", key "loan"), so the vig, the due date, the collections
and the jail in cogs/loanshark.py all apply with no second debt system. This
module owns that row's shape and the margin rules; the cog owns the commands
and the enforcement. No Discord in here, so the rules are testable.

Money flow is the same closed loop as a hand-taken loan: the principal comes
out of the house with `refund_from_house` (no total_won/net_won bump — a loan
is not winnings) and the whole stake then goes in through `transfer_to_house`
as a normal bet, so the tax basis and the stake the game sees are exactly what
they would be had the player borrowed first and bet second.

⚠️ The safety rule is the credit line, not the vig. A debtor who loses has
nothing left to collect, so credit is a limited-liability bet: without a cap,
a broke player could stake any number, keep the win and shrug off the loss.
`margin_line` ties new borrowing to NET worth (wealth minus what is already
owed), which also stops borrowed coins from being counted as collateral for
more borrowing. tests/test_credit.py pins both.
"""
import json
import logging
import time

import economy
from economy import (
    kv_get, kv_set, kv_delete, get_coins, get_wealth,
    refund_from_house, transfer_to_house, is_memorial, scale,
)

logger = logging.getLogger(__name__)

NAMESPACE = "loanshark"
LOAN_KEY = "loan"

VIG_PCT = 0.30                    # borrow 100k, owe 130k
TERM_SECONDS = 48 * 3600          # pay within 2 days

# Sal fronts up to this many times a player's net worth, so the biggest bet is
# (MARGIN_MULT + 1)x what they hold: 5x.
MARGIN_MULT = 4
# The largest `N%` a bet may be typed as. Everywhere else a percentage of the
# wallet stops at 100.
MAX_BET_PCT = (MARGIN_MULT + 1) * 100


def owed_for(principal: int) -> int:
    """What a loan of `principal` costs to clear: principal plus the vig."""
    return principal + scale(principal, VIG_PCT)


def margin_line(wealth: int, owed: int) -> int:
    """How much more Sal will front a player holding `wealth` (wallet + bank)
    who already owes him `owed`.

    Total debt may reach MARGIN_MULT x NET worth. Net, not gross: coins that
    were borrowed are in `wealth` but are not the player's, and counting them
    would let each loan raise the limit for the next one."""
    net = max(0, int(wealth)) - max(0, int(owed))
    return max(0, MARGIN_MULT * net - max(0, int(owed)))


# ---- the loan row ---------------------------------------------------------

def get_loan(guild_id: int, user_id: int) -> dict | None:
    raw = kv_get(guild_id, user_id, NAMESPACE, LOAN_KEY)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning(f"loanshark: dropping malformed loan row for user {user_id}")
        kv_delete(guild_id, user_id, NAMESPACE, LOAN_KEY)
        return None


def save_loan(guild_id: int, user_id: int, loan: dict):
    kv_set(guild_id, user_id, NAMESPACE, LOAN_KEY, json.dumps(loan))


def blacklist_until(guild_id: int, user_id: int) -> int:
    return int(kv_get(guild_id, user_id, NAMESPACE, "blacklist_until", 0) or 0)


def credit_refusal(guild_id: int, user_id: int, loan: dict | None, now: float) -> str | None:
    """Why Sal won't front this player anything at all, or None if he will."""
    if is_memorial(user_id):
        return "memorial"
    if blacklist_until(guild_id, user_id) > now:
        return "blacklisted"
    if loan is not None and (int(loan.get("stage", 0)) > 0 or now >= float(loan["due_ts"])):
        return "overdue"
    return None


# ---- placing the bet ------------------------------------------------------

def place_bet(guild_id: int, user_id: int, bet: int, channel_id: int = 0,
              now: float | None = None) -> dict:
    """Collect `bet` into the house, borrowing whatever the wallet is short.

    A bet the wallet covers is a plain `transfer_to_house` and returns its
    result untouched. Otherwise the shortfall is lent (if the credit line
    allows it) and added to the player's tab.

    Returns transfer_to_house's dict, plus on a credit bet:
      "margin": {"borrowed": X, "owed": total tab, "due_ts": T}
    Refusals:
      {"ok": False, "error": "broke", "have": wallet}            no credit at all
          (+ "credit": "memorial" | "blacklisted" | "overdue" when Sal said no)
      {"ok": False, "error": "over_line", "have": wallet, "line": L, "max_bet": M}
      {"ok": False, "error": "house_dry", "have": wallet}        house can't front it
    """
    now = time.time() if now is None else now
    wallet = get_coins(guild_id, user_id)
    if bet <= wallet:
        return transfer_to_house(guild_id, user_id, bet)
    if economy.is_shareholder(guild_id, user_id):
        return {"ok": False, "error": "shareholder"}

    shortfall = bet - wallet
    loan = get_loan(guild_id, user_id)
    refusal = credit_refusal(guild_id, user_id, loan, now)
    if refusal:
        return {"ok": False, "error": "broke", "have": wallet, "credit": refusal}
    prior_owed = int(loan["owed"]) if loan else 0
    line = margin_line(get_wealth(guild_id, user_id), prior_owed)
    if line <= 0:
        return {"ok": False, "error": "broke", "have": wallet}
    if shortfall > line:
        return {"ok": False, "error": "over_line", "have": wallet,
                "line": line, "max_bet": wallet + line}

    # Lend, write the tab, then take the stake. Each step leaves a state that
    # is legitimate on its own (after the first two the player simply holds a
    # loan), so a crash in between strands nothing.
    fronted = refund_from_house(guild_id, user_id, shortfall)
    if fronted < shortfall:
        if fronted > 0:
            transfer_to_house(guild_id, user_id, fronted, is_bet=False)
        return {"ok": False, "error": "house_dry", "have": wallet}

    if loan is None:
        new_loan = {"principal": 0, "owed": 0, "taken_ts": int(now),
                    "due_ts": int(now + TERM_SECONDS), "stage": 0,
                    "channel_id": channel_id}
    else:
        new_loan = dict(loan)
    new_loan["principal"] = int(new_loan["principal"]) + shortfall
    new_loan["owed"] = int(new_loan["owed"]) + owed_for(shortfall)
    # Marks the tab for auto-settlement: Sal takes it the moment it's covered.
    new_loan["margin"] = True
    save_loan(guild_id, user_id, new_loan)

    res = transfer_to_house(guild_id, user_id, bet)
    if not res.get("ok"):
        # The wallet moved under us. Unwind the loan so nobody is left owing
        # vig on a bet that never happened.
        transfer_to_house(guild_id, user_id, shortfall, is_bet=False)
        if loan is None:
            kv_delete(guild_id, user_id, NAMESPACE, LOAN_KEY)
        else:
            save_loan(guild_id, user_id, loan)
        return res
    res["margin"] = {"borrowed": shortfall, "owed": new_loan["owed"],
                     "due_ts": new_loan["due_ts"]}
    return res


def settle_if_flush(guild_id: int, user_id: int, loan: dict) -> int:
    """Clear a credit-bet tab out of the wallet if the wallet covers ALL of it.
    Returns the coins taken (0 if it wasn't a credit tab or isn't covered yet).

    All or nothing on purpose: skimming partial payments would take a losing
    player's every coin the moment they got one. Only tabs opened by a credit
    bet settle themselves — a loan taken by hand is the borrower's to manage."""
    if not loan.get("margin"):
        return 0
    owed = int(loan["owed"])
    if owed <= 0 or get_coins(guild_id, user_id) < owed:
        return 0
    if not transfer_to_house(guild_id, user_id, owed, is_bet=False).get("ok"):
        return 0
    kv_delete(guild_id, user_id, NAMESPACE, LOAN_KEY)
    return owed

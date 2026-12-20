"""Betting on credit: the credit line, the bet itself, and auto-settlement."""
import itertools

import pytest

import credit
import economy
from amount import parse_amount

_guilds = itertools.count(990_000)
USER = 42
START = economy.STARTING_COINS
NOW = 1_800_000_000.0


@pytest.fixture
def guild():
    g = next(_guilds)
    economy.clear_economy(g)
    return g


def wallet(g, coins, user=USER):
    """Set a player's wallet to exactly `coins`."""
    have = economy.get_coins(g, user)
    if coins > have:
        economy.add_coins(g, user, coins - have)
    elif coins < have:
        assert economy.try_deduct(g, user, have - coins)
    assert economy.get_coins(g, user) == coins


def house_funds(g):
    state = economy.get_house_state(g)
    return state["on_hand"] + state["reserve"]


# ---- typing it ---------------------------------------------------------------

def test_percent_above_100_only_where_allowed():
    assert parse_amount("200%", available=1_000) is None
    assert parse_amount("200%", available=1_000, max_pct=credit.MAX_BET_PCT) == 2_000
    assert parse_amount("500%", available=1_000, max_pct=credit.MAX_BET_PCT) == 5_000
    assert parse_amount("501%", available=1_000, max_pct=credit.MAX_BET_PCT) is None
    assert credit.MAX_BET_PCT == (credit.MARGIN_MULT + 1) * 100 == 500
    # `all` and `half` never borrow.
    assert parse_amount("all", available=1_000, max_pct=credit.MAX_BET_PCT) == 1_000


# ---- the credit line ---------------------------------------------------------

def test_line_is_a_multiple_of_net_worth():
    assert credit.margin_line(0, 0) == 0
    assert credit.margin_line(1_000, 0) == 4_000
    # Richer never means less credit; more debt never means more.
    lines = [credit.margin_line(w, 0) for w in (0, 1, 10, 10**6, 10**300, 10**600)]
    assert lines == sorted(lines)
    assert credit.margin_line(1_000, 100) < credit.margin_line(1_000, 0)
    # Exact on a number far past float range.
    assert credit.margin_line(10**600, 0) == 4 * 10**600


def test_borrowed_coins_are_not_collateral():
    """Holding 500 borrowed coins against a 520 tab is worth nothing to Sal.
    Without the net-worth rule each refunded credit bet would raise the limit
    for the next one, and a player could pyramid to any stake."""
    assert credit.margin_line(500, credit.owed_for(400)) == 0
    assert credit.margin_line(520, 520) == 0
    # A real win does restore credit.
    assert credit.margin_line(1_000, 520) == 4 * 480 - 520


# ---- placing a bet -----------------------------------------------------------

def test_a_covered_bet_borrows_nothing(guild):
    wallet(guild, 1_000)
    res = credit.place_bet(guild, USER, 1_000, now=NOW)
    assert res["ok"] and "margin" not in res
    assert credit.get_loan(guild, USER) is None
    assert economy.get_coins(guild, USER) == 0


def test_credit_bet_takes_the_wallet_and_opens_a_tab(guild):
    wallet(guild, 1_000)
    before = house_funds(guild)
    res = credit.place_bet(guild, USER, 2_000, channel_id=77, now=NOW)
    assert res["ok"]
    assert res["margin"] == {"borrowed": 1_000, "owed": 1_300,
                             "due_ts": int(NOW + credit.TERM_SECONDS)}
    assert economy.get_coins(guild, USER) == 0
    # The house is up only the cash; the borrowed half was its own money.
    assert house_funds(guild) == before + 1_000
    loan = credit.get_loan(guild, USER)
    assert (loan["principal"], loan["owed"], loan["stage"]) == (1_000, 1_300, 0)
    assert loan["margin"] is True and loan["channel_id"] == 77


def test_the_most_you_can_bet_is_five_times_what_you_hold(guild):
    wallet(guild, 1_000)
    res = credit.place_bet(guild, USER, 5_001, now=NOW)
    assert res == {"ok": False, "error": "over_line", "have": 1_000,
                   "line": 4_000, "max_bet": 5_000}
    assert economy.get_coins(guild, USER) == 1_000          # nothing moved
    assert credit.get_loan(guild, USER) is None
    assert credit.place_bet(guild, USER, 5_000, now=NOW)["ok"]


def test_bank_counts_toward_the_line_but_only_the_wallet_is_staked(guild):
    wallet(guild, 1_000)
    assert economy.bank_deposit(guild, USER, 600)["ok"]     # wallet 400, bank 600
    res = credit.place_bet(guild, USER, 4_400, now=NOW)     # borrows 4,000 = 4 x 1,000
    assert res["ok"] and res["margin"]["borrowed"] == 4_000
    assert economy.bank_balance(guild, USER) == 600


def test_broke_players_get_no_credit(guild):
    wallet(guild, 0)
    res = credit.place_bet(guild, USER, 50, now=NOW)
    assert res["ok"] is False and res["error"] == "broke"
    assert credit.get_loan(guild, USER) is None


def test_a_loser_cannot_borrow_again(guild):
    """Lost a credit bet: wallet empty, tab open. The line is gone until the
    debt is, which is what bounds a deadbeat to one unpaid bet."""
    wallet(guild, 1_000)
    assert credit.place_bet(guild, USER, 5_000, now=NOW)["ok"]
    economy.add_coins(guild, USER, 300)                      # scraped together
    res = credit.place_bet(guild, USER, 400, now=NOW + 60)
    assert res["ok"] is False and res["error"] == "broke"
    assert int(credit.get_loan(guild, USER)["owed"]) == credit.owed_for(4_000)


def test_a_second_credit_bet_adds_to_the_same_tab(guild):
    wallet(guild, 1_000)
    assert credit.place_bet(guild, USER, 1_100, now=NOW)["ok"]       # owe 130
    wallet(guild, 2_200)                                             # it won
    res = credit.place_bet(guild, USER, 3_200, now=NOW + 3600)       # 1,000 more
    assert res["ok"] and res["margin"]["borrowed"] == 1_000
    loan = credit.get_loan(guild, USER)
    assert loan["principal"] == 1_100 and loan["owed"] == 130 + 1_300
    assert loan["due_ts"] == int(NOW + credit.TERM_SECONDS)          # clock not reset


def test_no_credit_on_an_overdue_tab_or_a_blacklist(guild):
    wallet(guild, 10_000)
    credit.save_loan(guild, USER, {"principal": 100, "owed": 130, "taken_ts": 0,
                                   "due_ts": int(NOW - 1), "stage": 0, "channel_id": 0})
    res = credit.place_bet(guild, USER, 12_000, now=NOW)
    assert (res["error"], res["credit"]) == ("broke", "overdue")

    economy.kv_delete(guild, USER, credit.NAMESPACE, credit.LOAN_KEY)
    economy.kv_set(guild, USER, credit.NAMESPACE, "blacklist_until", int(NOW + 99))
    res = credit.place_bet(guild, USER, 12_000, now=NOW)
    assert (res["error"], res["credit"]) == ("broke", "blacklisted")
    assert economy.get_coins(guild, USER) == 10_000


def test_no_credit_for_the_memorial_player(guild):
    wallet(guild, 1_000, user=economy.MEMORIAL_USER_ID)
    res = credit.place_bet(guild, economy.MEMORIAL_USER_ID, 2_000, now=NOW)
    assert (res["error"], res["credit"]) == ("broke", "memorial")


def test_house_that_cannot_front_the_loan_refuses_cleanly(guild, monkeypatch):
    wallet(guild, 1_000)
    monkeypatch.setattr(credit, "refund_from_house", lambda g, u, amount: 0)
    res = credit.place_bet(guild, USER, 2_000, now=NOW)
    assert res["ok"] is False and res["error"] == "house_dry"
    assert economy.get_coins(guild, USER) == 1_000
    assert credit.get_loan(guild, USER) is None


def test_a_failed_stake_unwinds_the_loan(guild, monkeypatch):
    wallet(guild, 1_000)
    real = credit.transfer_to_house

    def flaky(g, u, amount, is_bet=True):
        if is_bet:
            return {"ok": False, "error": "db"}
        return real(g, u, amount, is_bet=is_bet)

    monkeypatch.setattr(credit, "transfer_to_house", flaky)
    before = house_funds(guild)
    res = credit.place_bet(guild, USER, 2_000, now=NOW)
    assert res == {"ok": False, "error": "db"}
    assert economy.get_coins(guild, USER) == 1_000
    assert credit.get_loan(guild, USER) is None
    assert house_funds(guild) == before


def test_credit_bet_at_hundreds_of_digits(guild):
    huge = 10**300
    wallet(guild, 5 * huge, user=7)
    assert economy.transfer_to_house(guild, 7, 5 * huge, is_bet=False)["ok"]   # a rich house
    wallet(guild, huge)
    res = credit.place_bet(guild, USER, 3 * huge, now=NOW)
    assert res["ok"]
    assert res["margin"]["borrowed"] == 2 * huge
    assert res["margin"]["owed"] == 2 * huge + 6 * 10**299
    assert int(credit.get_loan(guild, USER)["owed"]) == res["margin"]["owed"]


# ---- settling ----------------------------------------------------------------

def test_a_win_clears_the_tab_automatically(guild):
    wallet(guild, 1_000)
    assert credit.place_bet(guild, USER, 2_000, now=NOW)["ok"]
    loan = credit.get_loan(guild, USER)
    assert credit.settle_if_flush(guild, USER, loan) == 0    # nothing to take yet
    paid = economy.casino_payout(guild, USER, 4_000)         # the bet doubled
    assert credit.settle_if_flush(guild, USER, loan) == 1_300
    assert credit.get_loan(guild, USER) is None
    assert economy.get_coins(guild, USER) == paid - 1_300


def test_settlement_is_all_or_nothing(guild):
    """A loser who finds a few coins keeps them until the tab is coverable."""
    wallet(guild, 1_000)
    assert credit.place_bet(guild, USER, 2_000, now=NOW)["ok"]
    economy.add_coins(guild, USER, 1_299)
    assert credit.settle_if_flush(guild, USER, credit.get_loan(guild, USER)) == 0
    assert economy.get_coins(guild, USER) == 1_299


def test_a_loan_taken_by_hand_never_settles_itself(guild):
    wallet(guild, 50_000)
    loan = {"principal": 1_000, "owed": 1_300, "taken_ts": 0,
            "due_ts": int(NOW + 99), "stage": 0, "channel_id": 0}
    credit.save_loan(guild, USER, loan)
    assert credit.settle_if_flush(guild, USER, loan) == 0
    assert economy.get_coins(guild, USER) == 50_000


def test_winning_on_credit_still_costs_the_vig(guild):
    """An even-money win on a 2x credit bet costs the 30% vig on the borrowed
    half — the price of the credit — on top of the house's usual win skim."""
    wallet(guild, 1_000)
    assert credit.place_bet(guild, USER, 2_000, now=NOW)["ok"]
    paid = economy.casino_payout(guild, USER, 4_000)
    credit.settle_if_flush(guild, USER, credit.get_loan(guild, USER))
    cash_only = paid // 2                    # the same win without borrowing
    assert economy.get_coins(guild, USER) == paid - 1_000 - 300
    assert economy.get_coins(guild, USER) > cash_only


# ---- through the casino prelude ---------------------------------------------

class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _Ctx:
    """A prefix-command context: just enough for casino_prelude."""

    def __init__(self, guild_id, user_id=USER):
        self.guild = _Obj(id=guild_id)
        self.author = _Obj(id=user_id, display_name="Tester")
        self.channel = _Obj(id=555)
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append(content)
        return _Obj(content=content)


def _prelude(ctx, bet, **kw):
    import asyncio
    pytest.importorskip("discord")
    from game_common import casino_prelude

    async def run():
        start = await casino_prelude(ctx, bet, **kw)
        if start is not None:
            await start.reply("the game's own message")
            await start.reply("a later message")
        return start

    return asyncio.run(run())


def test_prelude_takes_200_percent_and_says_what_is_owed(guild):
    wallet(guild, 1_000)
    ctx = _Ctx(guild)
    start = _prelude(ctx, "200%")
    assert start.bet == 2_000
    assert economy.get_coins(guild, USER) == 0
    loan = credit.get_loan(guild, USER)
    assert loan["owed"] == 1_300 and loan["channel_id"] == 555
    # The notice follows the FIRST game message, once, as its own message.
    assert ctx.sent[0] == "the game's own message"
    assert "1,000" in ctx.sent[1] and "1,300" in ctx.sent[1] and "Sal" in ctx.sent[1]
    assert ctx.sent[2:] == ["a later message"]


def test_prelude_cash_bet_says_nothing_about_sal(guild):
    wallet(guild, 1_000)
    ctx = _Ctx(guild)
    assert _prelude(ctx, "50%").bet == 500
    assert ctx.sent == ["the game's own message", "a later message"]
    assert credit.get_loan(guild, USER) is None


def test_prelude_refuses_past_the_line_and_names_the_max(guild):
    wallet(guild, 1_000)
    ctx = _Ctx(guild)
    assert _prelude(ctx, "6000") is None
    assert "5,000" in ctx.sent[0]
    assert economy.get_coins(guild, USER) == 1_000


def test_lobby_and_pvp_games_stay_cash_only(guild):
    """collect=False games escrow the stake themselves: no credit, and `200%`
    is not even a valid amount there."""
    wallet(guild, 1_000)
    ctx = _Ctx(guild)
    assert _prelude(ctx, "200%", collect=False) is None
    assert "Couldn't read" in ctx.sent[0]
    assert credit.get_loan(guild, USER) is None

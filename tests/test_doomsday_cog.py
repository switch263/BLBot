"""Doomsday Prophet's money path: a fulfilled prophecy pays scale(bet, mult)
through the house, a failed one pays nothing, both record one play, an idle
board refunds the whole stake, and a 600-digit bet settles without a float."""
import asyncio

import pytest

import economy
import prophecy as p

pytest.importorskip("discord")

import doomsday as cog  # noqa: E402

GUILD = 930_001
USER = 930_002
BET = 1_000


def _staked(guild, bet=BET, extra=None):
    economy.delete_wallet(guild, USER)
    economy.get_wallet(guild, USER)
    economy.add_coins(guild, USER, extra if extra is not None else 10 * bet)
    before = economy.get_coins(guild, USER)
    assert economy.transfer_to_house(guild, USER, bet)["ok"]
    return before


def _futures():
    """(keys, winning nights, losing nights) for a one-clause prophecy that
    is legal: 'first_burns' is P=1/2."""
    keys = ["first_burns"]
    assert p.validate(keys) is None
    win = (True,) + (False,) * (p.NIGHTS - 1)
    lose = (False,) * p.NIGHTS
    assert p.fulfilled(keys, win) and not p.fulfilled(keys, lose)
    return keys, win, lose


def test_fulfilled_prophecy_pays_and_records_win():
    keys, win, _ = _futures()
    before = _staked(GUILD)
    requested, paid = cog.settle_prophecy(GUILD, USER, BET, keys, win)
    assert requested == economy.scale(BET, p.multiplier(keys))
    # casino_payout withholds the pot skim from every win
    assert paid == requested - requested * economy.POT_WIN_SKIM_PCT // 100
    assert economy.get_coins(GUILD, USER) == before - BET + paid
    stats = economy.get_game_stats(GUILD, USER)["prophecy"]
    assert stats == {"plays": 1, "wins": 1}


def test_failed_prophecy_pays_nothing_and_records_play():
    keys, _, lose = _futures()
    before = _staked(GUILD + 1)
    requested, paid = cog.settle_prophecy(GUILD + 1, USER, BET, keys, lose)
    assert (requested, paid) == (0, 0)
    assert economy.get_coins(GUILD + 1, USER) == before - BET
    stats = economy.get_game_stats(GUILD + 1, USER)["prophecy"]
    assert stats == {"plays": 1, "wins": 0}


def test_timed_out_board_refunds_full_stake_and_records_nothing():
    before = _staked(GUILD + 2)

    async def go():
        view = cog.ProphecyView(GUILD + 2, USER, "p", BET, p.roll())
        await view.on_timeout()
        return view
    view = asyncio.run(go())
    assert view.is_settled()
    assert economy.get_coins(GUILD + 2, USER) == before
    assert "prophecy" not in economy.get_game_stats(GUILD + 2, USER)


def test_proclaim_disabled_until_choice_is_legal():
    async def go():
        view = cog.ProphecyView(GUILD + 3, USER, "p", BET, p.roll())
        assert view.proclaim.disabled
        return view
    asyncio.run(go())


def test_board_renders_under_limit_for_huge_bet():
    async def go():
        view = cog.ProphecyView(GUILD + 4, USER, "p", 10 ** 600, p.roll())
        view.choice = ["first_burns", "doom_majority"]
        assert len(cog.render_board(view)) <= 1900
    asyncio.run(go())


def test_600_digit_bet_settles():
    keys, win, _ = _futures()
    bet = 10 ** 600
    _staked(GUILD + 5, bet, extra=bet * 3)
    requested, paid = cog.settle_prophecy(GUILD + 5, USER, bet, keys, win)
    assert requested == economy.scale(bet, p.multiplier(keys))
    assert 0 < paid <= requested

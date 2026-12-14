"""The Interrogation's money path: settle_case pays through the house at the
held rung; a bust pays nothing; the idle timeout refunds only before any
question was seen, forfeits mid-question and cashes out between rounds."""
import asyncio
import random

import pytest

import economy
import polygraph as pg

pytest.importorskip("discord")

import interrogate  # noqa: E402

USER = 940_100
BET = 1_000


def _net_of_skim(requested):
    """casino_payout withholds POT_WIN_SKIM_PCT% of every win (prestige 0)."""
    return requested - requested * economy.POT_WIN_SKIM_PCT // 100


def _staked(guild, bet=BET):
    economy.delete_wallet(guild, USER)
    economy.get_wallet(guild, USER)
    economy.add_coins(guild, USER, 10 * bet)
    before = economy.get_coins(guild, USER)
    assert economy.transfer_to_house(guild, USER, bet)["ok"]
    return before


def _case_at_rung(k, seed=1):
    """A case that has caught the lie k times and sits in 'ready'."""
    case = pg.Case(random.Random(seed))
    for _ in range(k):
        rnd = case.next_round()
        assert case.answer(rnd.lie)
    return case


def _stats(guild):
    return economy.get_game_stats(guild, USER).get("interrogate", {"plays": 0, "wins": 0})


@pytest.mark.parametrize("k", [1, 3, 6])
def test_cash_out_pays_ladder_rung(k):
    guild = 940_001 + k * 10
    before = _staked(guild)
    case = _case_at_rung(k)
    case.cash_out()
    requested, paid = interrogate.settle_case(guild, USER, BET, case)
    assert requested == economy.scale(BET, pg.LADDER[k - 1])
    assert paid == _net_of_skim(requested)
    assert economy.get_coins(guild, USER) == before - BET + paid
    assert _stats(guild) == {"plays": 1, "wins": 1}


def test_bust_pays_nothing_and_records_a_loss():
    guild = 940_002
    before = _staked(guild)
    case = pg.Case(random.Random(5))
    rnd = case.next_round()
    case.answer((rnd.lie + 1) % 3)
    requested, paid = interrogate.settle_case(guild, USER, BET, case)
    assert (requested, paid) == (0, 0)
    assert economy.get_coins(guild, USER) == before - BET
    assert _stats(guild) == {"plays": 1, "wins": 0}


def _timeout(guild, case):
    async def go():
        view = interrogate.InterrogateView(guild, USER, "p", BET, case)
        await view.on_timeout()
        return view
    return asyncio.run(go())


def test_abandon_before_first_question_refunds():
    guild = 940_003
    before = _staked(guild)
    case = pg.Case(random.Random(1))
    _timeout(guild, case)
    assert economy.get_coins(guild, USER) == before
    assert "interrogate" not in economy.get_game_stats(guild, USER)
    assert case.phase == "ready"


def test_abandon_mid_question_forfeits():
    guild = 940_004
    before = _staked(guild)
    case = _case_at_rung(2)
    case.next_round()
    _timeout(guild, case)
    assert case.phase == "busted"
    assert economy.get_coins(guild, USER) == before - BET
    assert _stats(guild) == {"plays": 1, "wins": 0}


def test_abandon_between_rounds_cashes_out_held_rung():
    guild = 940_005
    before = _staked(guild)
    case = _case_at_rung(3)
    _timeout(guild, case)
    paid = _net_of_skim(economy.scale(BET, pg.LADDER[2]))
    assert case.phase == "cashed"
    assert economy.get_coins(guild, USER) == before - BET + paid
    assert _stats(guild) == {"plays": 1, "wins": 1}


def test_huge_bet_settles():
    guild = 940_006
    bet = 10**600
    _staked(guild, bet)
    case = _case_at_rung(1)
    case.cash_out()
    requested, paid = interrogate.settle_case(guild, USER, bet, case)
    assert requested == economy.scale(bet, pg.LADDER[0])
    assert 0 < paid <= requested


def test_board_renders_every_phase_under_limit():
    async def go():
        view = interrogate.InterrogateView(940_007, USER, "p", 10**600, _case_at_rung(2))
        assert len(view.render()) < 1900
        view.case.next_round()
        view.rebuild()
        assert len(view.children) == 3 and len(view.render()) < 1900
        view.case.answer(0)
        view.rebuild()
        assert len(view.render()) < 1900
    asyncio.run(go())

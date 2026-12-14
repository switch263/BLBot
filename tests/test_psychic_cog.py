"""Madame Brenda's money path: settle_reading pays through the house and keeps
house_take (the hunch-budget ledger) equal to bets minus payouts; an idle
untouched reading refunds without teaching her anything; an idle reading
after a press forfeits the unplayed rounds."""
import asyncio
import random

import pytest

import economy
import mindreader as m

pytest.importorskip("discord")

import psychic  # noqa: E402

GUILD = 920_001
USER = 920_002
BET = 1_000


def _staked(guild):
    economy.delete_wallet(guild, USER)
    economy.get_wallet(guild, USER)
    economy.add_coins(guild, USER, 10 * BET)
    before = economy.get_coins(guild, USER)
    assert economy.transfer_to_house(guild, USER, BET)["ok"]
    return before


def _play(reading, presses):
    for p in presses:
        reading.seal()
        reading.answer(p)


def test_settle_pays_and_books_house_take():
    before = _staked(GUILD)
    r = m.Reading(psychic.load_profile(GUILD, USER), 0, random.Random(7))
    _play(r, [m.LEFT] * m.ROUNDS)
    requested, paid = psychic.settle_reading(GUILD, USER, BET, r)
    assert requested == economy.scale(BET, r.multiplier)
    assert paid == requested
    assert economy.get_coins(GUILD, USER) == before - BET + paid
    assert psychic.house_take(GUILD, USER) == BET - paid
    assert psychic.load_profile(GUILD, USER).games == 1
    assert economy.get_game_stats(GUILD, USER)["psychic"]["plays"] == 1


class _Cog:
    def __init__(self):
        self._active = {(GUILD + 1, USER), (GUILD + 2, USER)}

    def _render(self, view, footer=None):
        return footer or ""


def test_idle_untouched_reading_refunds_and_learns_nothing():
    before = _staked(GUILD + 1)
    cog = _Cog()

    async def go():
        r = m.Reading(psychic.load_profile(GUILD + 1, USER), 0, random.Random(1))
        view = psychic.PsychicView(cog, GUILD + 1, USER, "p", BET, r)
        await view.on_timeout()
    asyncio.run(go())
    assert economy.get_coins(GUILD + 1, USER) == before
    assert psychic.house_take(GUILD + 1, USER) == 0
    assert psychic.load_profile(GUILD + 1, USER).games == 0
    assert "psychic" not in economy.get_game_stats(GUILD + 1, USER)
    assert (GUILD + 1, USER) not in cog._active


def test_idle_reading_after_a_press_forfeits_the_rest():
    _staked(GUILD + 2)
    cog = _Cog()

    async def go():
        r = m.Reading(psychic.load_profile(GUILD + 2, USER), 0, random.Random(3))
        view = psychic.PsychicView(cog, GUILD + 2, USER, "p", BET, r)
        _play(r, [m.LEFT, m.RIGHT])
        await view.on_timeout()
        return r
    r = asyncio.run(go())
    assert r.forfeited and r.slips <= 2
    assert r.multiplier == 0  # two slips can't pay
    assert psychic.house_take(GUILD + 2, USER) == BET
    assert psychic.load_profile(GUILD + 2, USER).games == 1
    assert (GUILD + 2, USER) not in cog._active

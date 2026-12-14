"""Florida Man's Time Machine money path: a locked timeline pays scale(bet,
value) through the house; a dead one pays nothing; the idle timeout runs the
autopilot and settles once, never refunding."""
import asyncio
import random
from fractions import Fraction

import pytest

import economy
import butterfly as bf

pytest.importorskip("discord")

import timemachine  # noqa: E402

USER = 950_100
BET = 1_000


def _net_of_skim(requested):
    return requested - requested * economy.POT_WIN_SKIM_PCT // 100


def _staked(guild, bet=BET):
    economy.delete_wallet(guild, USER)
    economy.get_wallet(guild, USER)
    economy.add_coins(guild, USER, 10 * bet)
    before = economy.get_coins(guild, USER)
    assert economy.transfer_to_house(guild, USER, bet)["ok"]
    return before


def _stats(guild):
    return economy.get_game_stats(guild, USER).get("timemachine", {"plays": 0, "wins": 0})


def _ev(key, n=1):
    kind = next(k for k in bf.EVENTS if k.key == key)
    return [bf.Event(kind.key, kind.mult, kind.emoji, kind.lines[0])] * n


def _known(*keys):
    events = []
    for k in keys:
        events += _ev(k)
    return bf.Timeline(rng=random.Random(1), events=events)


def test_locked_timeline_pays_value():
    guild = 950_001
    before = _staked(guild)
    tl = _known("yacht", "yacht", "swamp", "swamp", "swamp", "swamp")
    tl.lock()
    requested, paid = timemachine.settle_trip(guild, USER, BET, tl)
    assert requested == economy.scale(BET, Fraction(9, 4))
    assert paid == _net_of_skim(requested)
    assert economy.get_coins(guild, USER) == before - BET + paid
    assert _stats(guild) == {"plays": 1, "wins": 1}


def test_dead_timeline_pays_nothing():
    guild = 950_002
    before = _staked(guild)
    tl = _known("gator", "yacht", "yacht", "yacht", "yacht", "yacht")
    tl.lock()
    assert timemachine.settle_trip(guild, USER, BET, tl) == (0, 0)
    assert economy.get_coins(guild, USER) == before - BET
    assert _stats(guild) == {"plays": 1, "wins": 0}


def test_settle_requires_lock():
    with pytest.raises(ValueError):
        timemachine.settle_trip(950_003, USER, BET, _known(*["swamp"] * 6))


def test_abandon_runs_autopilot_and_settles_once():
    guild = 950_004
    before = _staked(guild)
    tl = bf.Timeline(rng=random.Random(7))

    async def go():
        view = timemachine.TimeMachineView(guild, USER, "p", BET, tl)
        await view.on_timeout()
        mid = economy.get_coins(guild, USER)
        await view.on_timeout()
        return mid

    mid = asyncio.run(go())
    assert tl.locked
    assert bf.best_move(tl.events, tl.rewinds_left)[0] is None or tl.rewinds_left == 0
    paid = _net_of_skim(economy.scale(BET, tl.multiplier)) if tl.multiplier > 0 else 0
    assert mid == before - BET + paid
    assert economy.get_coins(guild, USER) == mid
    assert _stats(guild)["plays"] == 1


def test_abandon_never_refunds_dead_timeline():
    guild = 950_005
    before = _staked(guild)
    tl = bf.Timeline(rng=random.Random(3), rewinds=0,
                     events=_ev("gator", 6))

    async def go():
        view = timemachine.TimeMachineView(guild, USER, "p", BET, tl)
        await view.on_timeout()
    asyncio.run(go())
    assert economy.get_coins(guild, USER) == before - BET
    assert _stats(guild) == {"plays": 1, "wins": 0}


class _FakeResponse:
    def __init__(self):
        self.edited = None

    async def edit_message(self, content=None, view=None):
        self.edited = content

    async def defer(self):
        pass

    async def send_message(self, *a, **k):
        pass


class _FakeInteraction:
    def __init__(self):
        self.user = type("U", (), {"id": USER})()
        self.response = _FakeResponse()


def test_auto_lock_after_last_rewind():
    guild = 950_006
    before = _staked(guild)
    tl = bf.Timeline(rng=random.Random(11), rewinds=1)

    async def go():
        view = timemachine.TimeMachineView(guild, USER, "p", BET, tl)
        it = _FakeInteraction()
        await view.act(it, "rewind", 1)
        return view, it
    view, it = asyncio.run(go())
    assert tl.locked and tl.rewinds_left == 0
    assert view.is_settled()
    assert it.response.edited and "Perfect play" in it.response.edited
    paid = _net_of_skim(economy.scale(BET, tl.multiplier)) if tl.multiplier > 0 else 0
    assert economy.get_coins(guild, USER) == before - BET + paid
    assert _stats(guild)["plays"] == 1


def test_huge_bet_settles():
    guild = 950_007
    bet = 10**600
    _staked(guild, bet)
    tl = _known("swamp", "swamp", "swamp", "swamp", "swamp", "yacht")
    tl.lock()
    requested, paid = timemachine.settle_trip(guild, USER, bet, tl)
    assert requested == economy.scale(bet, Fraction(3, 2))
    assert 0 < paid <= requested


def test_board_under_limit_for_huge_bet():
    async def go():
        tl = bf.Timeline(rng=random.Random(5))
        view = timemachine.TimeMachineView(950_008, USER, "p" * 32, 10**600, tl)
        assert len(view.render()) < 1900
        assert len(view.children) == 7
        tl.rewind(2)
        view.last_quip = max(timemachine.REWIND_QUIPS, key=len)
        view.rebuild()
        assert len(view.render()) < 1900
    asyncio.run(go())

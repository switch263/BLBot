"""short_payout_note only cries "house was short" when the house really was:
casino_payout's prestige multiplier and POT_WIN_SKIM_PCT skim are not a
shortfall."""
import pytest

import economy

pytest.importorskip("discord")

from game_common import short_payout_note  # noqa: E402

GUILD = 960_001
USER = 960_002


def test_healthy_win_has_no_note():
    economy.delete_wallet(GUILD, USER)
    economy.get_wallet(GUILD, USER)
    requested = 10_000
    paid = economy.casino_payout(GUILD, USER, requested)
    assert paid < requested  # the skim
    assert short_payout_note(GUILD, USER, requested, paid) == ""


def test_real_shortfall_has_note():
    note = short_payout_note(GUILD, USER, 10_000, 5)
    assert "house was short" in note


def test_huge_amounts_do_not_overflow():
    big = 10**600
    expected = big - big * economy.POT_WIN_SKIM_PCT // 100
    assert short_payout_note(GUILD, USER, big, expected) == ""

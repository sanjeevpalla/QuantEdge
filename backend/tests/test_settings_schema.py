import pytest
from pydantic import ValidationError

from app.settings.schema import AppConfig


def test_defaults_match_spec():
    c = AppConfig()
    a = c.strategies.account("S01")
    assert (a.capital_inr, a.max_trades_per_day, a.gap_buffer_pct_of_stop, c.risk.lots_per_trade) == (100_000, 2, 20, 1)
    assert c.app.mode == "PAPER" and c.execution.live_orders_enabled is False


@pytest.mark.parametrize("cfg", [
    {"risk": {"lots_per_trade": 2}},
    {"risk": {"block_naked_option_selling": False}},
    {"risk": {"allow_scale_in": True}},
    {"strategies": {"accounts": {"S01": {"max_trades_per_day": 3}}}},  # book strategies: spec ceiling of 2
    {"strategies": {"accounts": {"C001": {"max_trades_per_day": 11}}}},
    {"strategies": {"accounts": {"S01": {"gap_buffer_pct_of_stop": 10}}}},
    {"strategies": {"accounts": {"S01": {"capital_inr": 5_000}}}},
    {"strategies": {"accounts": {"X99": {}}}},
])
def test_limits_cannot_be_loosened(cfg):
    with pytest.raises(ValidationError):
        AppConfig.model_validate(cfg)


def test_each_strategy_has_its_own_account():
    c = AppConfig.model_validate({"strategies": {"enabled": ["S01", "C002v2"], "accounts": {
        "S01": {"capital_inr": 250_000, "max_trades_per_day": 1, "gap_buffer_pct_of_stop": 30},
        "C002v2": {"max_trades_per_day": 6}, "S05": {"capital_inr": 50_000}}}})
    assert c.strategies.account("S01").capital_inr == 250_000 and c.strategies.account("C002v2").max_trades_per_day == 6
    assert c.strategies.account("S05").capital_inr == 50_000  # kept while switched off
    assert c.strategies.account("S09") == c.strategies.account("S10")  # the default


def test_enabling_without_an_account_gets_the_default():
    c = AppConfig.model_validate({"strategies": {"enabled": ["S03"]}})
    assert "S03" in c.strategies.accounts and c.strategies.accounts["S03"].capital_inr == 100_000


def test_stored_versions_with_global_capital_and_limits_still_load():
    """Spec v1.11: Settings capital and limits become the account of every strategy that was enabled."""
    c = AppConfig.model_validate({"capital": {"initial_capital_inr": 300_000},
                                  "risk": {"max_trades_per_day": 1, "slippage_gap_buffer_pct_of_stop": 40},
                                  "strategies": {"enabled": ["S02", "C001"]}})
    for sid in ("S02", "C001"):
        a = c.strategies.account(sid)
        assert (a.capital_inr, a.max_trades_per_day, a.gap_buffer_pct_of_stop) == (300_000, 1, 40)
    assert "S07" not in c.strategies.accounts and not hasattr(c, "capital")


def test_retired_loss_caps_in_stored_versions_are_dropped():
    """Spec v1.8: versions saved before the change still load; the old cap keys are ignored."""
    c = AppConfig.model_validate({"risk": {"max_risk_per_trade_pct": 0.5, "max_daily_loss_pct": 1.0}})
    assert not hasattr(c.risk, "max_risk_per_trade_pct") and c.risk.lots_per_trade == 1


@pytest.mark.parametrize("cfg", [
    {"execution": {"live_orders_enabled": True}},
    {"app": {"mode": "LIVE"}},
    {"market": {"square_off_time": "15:29"}},
    {"market": {"underlyings": ["NIFTY", "NIFTY"]}},
    {"market": {"underlyings": ["FINNIFTY"]}},
    {"unknown_section": {}},
    {"risk": {"unknown_field": 1}},
])
def test_invalid_configs_rejected(cfg):
    with pytest.raises(ValidationError):
        AppConfig.model_validate(cfg)


def test_context_defaults_match_rulebook_and_validate_order():
    c = AppConfig().context
    assert (c.cpr_class_lookback_days, c.cpr_narrow_below_percentile, c.cpr_wide_above_percentile,
            c.cpr_very_wide_above_percentile) == (60, 30, 70, 90)
    assert (c.virgin_max_wick_entries, c.virgin_max_age_days, c.gap_min_size_pct, c.gap_big_size_pct) == (2, 6, .15, .5)
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"context": {"cpr_narrow_below_percentile": 80}})
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"context": {"gap_big_size_pct": 0.1}})

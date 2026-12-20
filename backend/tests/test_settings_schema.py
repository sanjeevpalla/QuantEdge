import pytest
from pydantic import ValidationError

from app.settings.schema import AppConfig


def test_defaults_match_spec():
    c = AppConfig()
    assert (c.risk.max_trades_per_day, c.risk.lots_per_trade) == (2, 1)
    assert c.app.mode == "PAPER" and c.execution.live_orders_enabled is False


@pytest.mark.parametrize("risk", [
    {"max_trades_per_day": 3},
    {"lots_per_trade": 2},
    {"slippage_gap_buffer_pct_of_stop": 10},
    {"block_naked_option_selling": False},
    {"allow_scale_in": True},
])
def test_risk_cannot_be_loosened(risk):
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"risk": risk})


def test_risk_can_be_tightened():
    c = AppConfig.model_validate({"risk": {"max_trades_per_day": 1, "slippage_gap_buffer_pct_of_stop": 30}})
    assert c.risk.max_trades_per_day == 1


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

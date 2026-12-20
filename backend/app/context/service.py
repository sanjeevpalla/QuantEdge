"""Build and store market context from stored candles."""

from datetime import date
from decimal import Decimal

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.context.bars import session_date
from app.context.builder import CONTEXT_VERSION, ContextParams, build_context
from app.core.clock import now_utc
from app.db.models import MarketContext
from app.market_data.candles_repo import coverage_status, index_instrument, load_bars, lookback_start
from app.settings.schema import ContextSection
from app.settings.service import get_active


def params_from_settings(section: ContextSection) -> ContextParams:
    return ContextParams(
        cpr_class_lookback_days=section.cpr_class_lookback_days,
        cpr_narrow_below_percentile=section.cpr_narrow_below_percentile,
        cpr_wide_above_percentile=section.cpr_wide_above_percentile,
        cpr_very_wide_above_percentile=section.cpr_very_wide_above_percentile,
        virgin_max_wick_entries=section.virgin_max_wick_entries,
        virgin_max_age_days=section.virgin_max_age_days,
        gap_min_size_pct=Decimal(str(section.gap_min_size_pct)),
        gap_big_size_pct=Decimal(str(section.gap_big_size_pct)),
        gap_max_days_open=section.gap_max_days_open,
        swing_daily_bars=section.swing_daily_bars,
        swing_intraday_bars=section.swing_intraday_bars,
        near_level_tolerance_pct=Decimal(str(section.near_level_tolerance_pct)),
    )


def compute_context(db: Session, underlying: str, as_of: date, include_today: bool = False) -> dict:
    version, config = get_active(db)
    params = params_from_settings(config.context)
    inst = index_instrument(db, underlying)
    if inst is None:
        return {"underlying": underlying, "trading_date": as_of.isoformat(), "data_quality": ["NO_INSTRUMENT"]}
    start = lookback_start(as_of, params.cpr_class_lookback_days + 2)
    bars = load_bars(db, inst.id, start, as_of)
    prior = [b for b in bars if session_date(b.ts) < as_of]
    today = [b for b in bars if session_date(b.ts) == as_of] if include_today else None
    ctx = build_context(underlying, as_of, prior, params, today_bars=today or None)
    ctx["settings_version"] = version

    if "previous_day" in ctx:
        prev = ctx["previous_day"]["date"]
        status = coverage_status(db, inst.id, date.fromisoformat(prev), date.fromisoformat(prev)).get(prev)
        if status != "COMPLETE":
            ctx["data_quality"].append(f"PREVIOUS_DAY_{status or 'NOT_FROM_REST_HISTORY'}")
    return ctx


def store_context(db: Session, ctx: dict) -> None:
    values = {"underlying": ctx["underlying"], "trading_date": date.fromisoformat(ctx["trading_date"]),
              "context_version": ctx.get("context_version", CONTEXT_VERSION),
              "settings_version": ctx.get("settings_version", 0), "context": ctx,
              "data_quality": ctx.get("data_quality", []), "computed_at": now_utc()}
    stmt = insert(MarketContext).values(**values)
    db.execute(stmt.on_conflict_do_update(index_elements=["underlying", "trading_date"],
                                          set_={k: stmt.excluded[k] for k in values if k not in ("underlying",
                                                                                                 "trading_date")}))

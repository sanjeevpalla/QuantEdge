"""Backtest data layer (DB + FYERS): expiry calendar, historical contract lists, option candles.

Everything fetched is stored (spec §16.1) and re-used: the calendar in `option_expiries`, contract lists in
`expired_contract_lists`, candles through the coverage-aware ingest. Missing data stays missing: a contract-day
with no candles makes the signal `NO_OPTION_DATA`, never an invented price.
"""

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.backtest.contracts import ExpiryCalendar, contract_info, strikes_from_symbols
from app.backtest.sim import OptBar
from app.broker.fyers.history import FyersHistoryClient, ProviderLimitReached
from app.broker.interfaces import InstrumentSpec
from app.core.clock import now_utc
from app.core.config import get_settings
from app.db.models import (
    Candle,
    DataCoverage,
    DataReconciliation,
    ExpiredContractList,
    Instrument,
    InstrumentVersion,
    OptionExpiry,
)
from app.market_data.backfill import SPOT_SYMBOLS
from app.market_data.candles_repo import REST_SOURCE
from app.market_data.ingest import ingest_range
from app.market_data.instruments import get_or_create
from app.options.chain import ContractInfo

PROVIDER = "FYERS"
RECONCILIATION_RULE = "single-source-1"


def calendar(
    db: Session, client: FyersHistoryClient | None, und: str, start: date, end: date, today: date
) -> ExpiryCalendar:
    """Option expiries from `start` to 60 days after `end`. Past expiries come from the provider's calendar
    (stored); expiries from today on come from the current instrument master."""
    horizon = end + timedelta(days=60)
    have = {
        r.expiry: r.monthly
        for r in db.scalars(
            select(OptionExpiry).where(
                OptionExpiry.underlying == und,
                OptionExpiry.provider == PROVIDER,
                OptionExpiry.expiry >= start,
                OptionExpiry.expiry <= horizon,
            )
        )
    }
    past_end = min(horizon, today - timedelta(days=1))
    if client is not None and start <= past_end:  # one call per 360 days; refreshed each run, upserted
        a = start
        while a <= past_end:
            b = min(a + timedelta(days=360), past_end)
            r = client.expiry_dates(SPOT_SYMBOLS[und], a, b)
            if r.get("s") == "ok":
                data = r["data"]["expiry_dates"]
                fut = set(data.get("futures", []))
                for e in data.get("options", []):
                    d = date.fromisoformat(e)
                    db.execute(
                        insert(OptionExpiry)
                        .values(underlying=und, expiry=d, monthly=e in fut, provider=PROVIDER)
                        .on_conflict_do_nothing(index_elements=["underlying", "expiry", "provider"])
                    )
                    have[d] = e in fut
            a = b + timedelta(days=1)
    # current listings (today and later): options in the master; monthly = a futures contract shares the expiry
    listed = set(
        db.scalars(
            select(Instrument.expiry).where(
                Instrument.underlying == und,
                Instrument.instrument_type == "OPT",
                Instrument.expiry >= today,
                Instrument.expiry <= horizon,
            )
        )
    )
    futs = set(
        db.scalars(
            select(Instrument.expiry).where(
                Instrument.underlying == und, Instrument.instrument_type == "FUT", Instrument.expiry >= today
            )
        )
    )
    for e in listed:
        have.setdefault(e, e in futs)
    exps = tuple(sorted(e for e in have if start <= e <= horizon))
    return ExpiryCalendar(und, exps, frozenset(e for e in exps if have[e]))


def contract_symbols(
    db: Session, client: FyersHistoryClient | None, und: str, expiry: date, monthly: bool, today: date
) -> dict[tuple[Decimal, str], str]:
    """(strike, CE|PE) -> provider symbol for every contract listed on `expiry`."""
    if expiry >= today:
        rows = db.execute(
            select(Instrument.strike, Instrument.option_type, InstrumentVersion.provider_symbol)
            .join(InstrumentVersion, InstrumentVersion.instrument_id == Instrument.id)
            .where(
                Instrument.underlying == und,
                Instrument.instrument_type == "OPT",
                Instrument.expiry == expiry,
                InstrumentVersion.provider == PROVIDER,
                InstrumentVersion.valid_to.is_(None),
            )
        )
        return {(Decimal(k), t): s for k, t, s in rows}
    row = db.scalars(
        select(ExpiredContractList).where(
            ExpiredContractList.underlying == und,
            ExpiredContractList.expiry == expiry,
            ExpiredContractList.provider == PROVIDER,
        )
    ).first()
    if row is None and client is not None:
        r = client.expired_symbols(SPOT_SYMBOLS[und], expiry)
        if r.get("s") == "ok":
            symbols = sorted(r["data"]["contracts"].get("options", []))
            h = hashlib.sha256(json.dumps(symbols).encode()).hexdigest()
            db.execute(
                insert(ExpiredContractList)
                .values(underlying=und, expiry=expiry, provider=PROVIDER, symbols=symbols, content_hash=h)
                .on_conflict_do_nothing(index_elements=["underlying", "expiry", "provider"])
            )
            row = db.scalars(
                select(ExpiredContractList).where(
                    ExpiredContractList.underlying == und,
                    ExpiredContractList.expiry == expiry,
                    ExpiredContractList.provider == PROVIDER,
                )
            ).first()
    if row is None:
        return {}
    out = strikes_from_symbols(und, expiry, monthly, row.symbols)
    # The provider's calendar sometimes flags weeklies as futures (monthly) expiries (FINNIFTY in 2021), so the
    # symbols use the other format: fall back to it rather than lose the expiry.
    return out or strikes_from_symbols(und, expiry, not monthly, row.symbols)


def ensure_option_day(
    db: Session, client: FyersHistoryClient | None, info: ContractInfo, day: date, today: date
) -> tuple[str | None, object]:
    """Make sure the contract's candles for `day` are stored (fetches only if coverage says so). Returns the
    coverage status and the instrument id."""
    spec = InstrumentSpec(
        info.contract_key,
        "NSE",
        info.underlying,
        "OPT",
        info.provider_symbol,
        None,
        info.lot_size,
        info.tick_size,
        info.expiry,
        info.strike,
        info.option_type,
    )
    inst = get_or_create(db, spec)
    if client is not None:
        fetch = client.get_contract_history if info.expiry < today else client.get_history
        ingest_range(db, fetch, PROVIDER, inst.id, info.provider_symbol, "5m", day, day, get_settings().raw_archive_dir)
    cov = db.scalars(
        select(DataCoverage.status).where(
            DataCoverage.instrument_id == inst.id,
            DataCoverage.provider == PROVIDER,
            DataCoverage.timeframe == "5m",
            DataCoverage.trading_date == day,
        )
    ).first()
    return cov, inst.id


def load_option_bars(db: Session, instrument_id, day: date) -> list[OptBar]:
    rows = db.scalars(
        select(Candle)
        .where(
            Candle.instrument_id == instrument_id,
            Candle.timeframe == "5m",
            Candle.source == REST_SOURCE,
            Candle.trading_date == day,
        )
        .order_by(Candle.ts)
    )
    return [
        OptBar(
            c.ts,
            Decimal(c.open),
            Decimal(c.high),
            Decimal(c.low),
            Decimal(c.close),
            int(c.volume or 0),
            c.open_interest,
        )
        for c in rows
    ]


def reconcile_single_source(db: Session, instrument_id, day: date, status: str | None) -> str | None:
    """Record which provider's candles a backtest used for a contract-day (spec §16.1). V1 has one options
    provider, so the method is SINGLE_SOURCE; a later second provider adds CROSS_CHECKED/CONFLICT here."""
    if status not in ("COMPLETE", "PARTIAL"):
        return None
    now = now_utc()
    db.execute(
        insert(DataReconciliation)
        .values(
            instrument_id=instrument_id,
            timeframe="5m",
            trading_date=day,
            canonical_provider=PROVIDER,
            method="SINGLE_SOURCE",
            compared_providers=[PROVIDER],
            rule_version=RECONCILIATION_RULE,
            decided_at=now,
            notes=f"coverage {status}",
        )
        .on_conflict_do_nothing(index_elements=["instrument_id", "timeframe", "trading_date"])
    )
    rid = db.scalars(
        select(DataReconciliation.id).where(
            DataReconciliation.instrument_id == instrument_id,
            DataReconciliation.timeframe == "5m",
            DataReconciliation.trading_date == day,
        )
    ).first()
    return str(rid) if rid else None


def contract_for(und: str, expiry: date, strike: Decimal, ot: str, symbol: str) -> ContractInfo | None:
    return contract_info(und, expiry, strike, ot, symbol)


def spot_ranges(db: Session, und: str, start: date, end: date) -> dict[date, tuple[Decimal, Decimal]]:
    """Each stored trading day's index low and high (5-minute candles)."""
    from sqlalchemy import func

    from app.market_data.candles_repo import INDEX_KEYS

    inst = db.scalars(select(Instrument).where(Instrument.contract_key == INDEX_KEYS[und])).first()
    if inst is None:
        return {}
    rows = db.execute(
        select(Candle.trading_date, func.min(Candle.low), func.max(Candle.high))
        .where(Candle.instrument_id == inst.id, Candle.timeframe == "5m", Candle.trading_date >= start,
               Candle.trading_date <= end)
        .group_by(Candle.trading_date)
    ).all()
    return {d: (Decimal(lo), Decimal(hi)) for d, lo, hi in rows}


def backfill_options(
    db: Session,
    client: FyersHistoryClient,
    und: str,
    start: date,
    end: date,
    today: date,
    expiries_ahead: int = 2,
    each_side: int = 10,
    log=print,
) -> dict:
    """Bulk download of option candles for backtests (spec §16.1): for every day with stored index candles, the
    `expiries_ahead` nearest listed expiries and, for each, the CE and PE strikes from `each_side` below the day's
    low to `each_side` above its high. Each contract is fetched once over the span of days it is needed
    (coverage-aware, so nothing stored is requested again). Lot sizes are not needed to store candles; backtests
    still reject contracts whose lot size the reference table does not cover."""
    from app.backtest.contracts import window
    from app.broker.fyers.symbols import contract_key

    days = spot_ranges(db, und, start, end)
    if not days:
        return {"underlying": und, "error": "no index candles in range: run backfill first"}
    cal = calendar(db, client, und, min(days), max(days), today)
    db.commit()
    need: dict[tuple[date, Decimal, str, str], set[date]] = {}
    no_list: set[date] = set()
    for d in sorted(days):
        lo, hi = days[d]
        # Days before the provider's calendar starts would map to a far-off expiry: skip anything > 70 days out.
        for e in [x for x in cal.expiries if d <= x <= d + timedelta(days=70)][:expiries_ahead]:
            syms = contract_symbols(db, client, und, e, e in cal.monthly, today)
            if not syms:
                no_list.add(e)
                continue
            for ot in ("CE", "PE"):
                strikes = sorted(k for (k, t) in syms if t == ot)
                picked = set(window(strikes, lo, each_side)) | set(window(strikes, hi, each_side))
                picked |= {k for k in strikes if lo <= k <= hi}
                for k in picked:
                    need.setdefault((e, k, ot, syms[(k, ot)]), set()).add(d)
    db.commit()
    log(f"{und}: {len(days)} index days, {len(need)} contracts to cover, {len(no_list)} expiries without a list")
    stats = {"contracts": len(need), "requests": 0, "statuses": {}, "errors": 0, "expiries_without_list": len(no_list)}
    raw = get_settings().raw_archive_dir
    for i, ((e, k, ot, sym), ds) in enumerate(sorted(need.items())):
        if stats.get("stopped"):
            break
        spec = InstrumentSpec(contract_key("NSE", und, "OPT", e, k, ot), "NSE", und, "OPT", sym, None, 0,
                              Decimal("0.05"), e, k, ot)
        inst = get_or_create(db, spec)
        fetch = client.get_contract_history if e < today else client.get_history
        try:
            r = ingest_range(db, fetch, PROVIDER, inst.id, sym, "5m", min(ds), min(max(ds), e), raw)
        except ProviderLimitReached as exc:
            # Keep what was saved; the contracts not reached stay unrequested, so a rerun picks them up.
            db.commit()
            stats["stopped"] = f"provider daily limit at contract {i + 1}/{len(need)}: {exc}"
            log(f"  stopped: {stats['stopped']}")
            continue
        stats["requests"] += r.requests_made
        stats["errors"] += 1 if r.error else 0
        for st in r.statuses.values():
            stats["statuses"][st] = stats["statuses"].get(st, 0) + 1
        if i % 50 == 49:
            db.commit()
            log(f"  {i + 1}/{len(need)} contracts, {stats['requests']} requests, expiry {e}")
    db.commit()
    return {"underlying": und} | stats


FUTURES_LIFE_DAYS = 95  # NSE index futures list three monthly series, so a contract trades for about 3 months


def futures_symbols(db: Session, client: FyersHistoryClient, und: str, start: date, today: date) -> dict[date, str]:
    """Monthly futures expiry -> provider symbol. Past expiries: the futures list FYERS reports for that expiry;
    current ones: the symbol master."""
    out: dict[date, str] = {}
    monthly = db.scalars(
        select(OptionExpiry.expiry).where(
            OptionExpiry.underlying == und, OptionExpiry.provider == PROVIDER, OptionExpiry.monthly.is_(True),
            OptionExpiry.expiry >= start, OptionExpiry.expiry < today,
        )
    )
    for e in sorted(monthly):
        r = client.expired_symbols(SPOT_SYMBOLS[und], e)
        futs = ((r.get("data") or {}).get("contracts") or {}).get("futures") or [] if r.get("s") == "ok" else []
        if futs:
            out[e] = sorted(futs)[0]
    rows = db.execute(
        select(Instrument.expiry, InstrumentVersion.provider_symbol)
        .join(InstrumentVersion, InstrumentVersion.instrument_id == Instrument.id)
        .where(
            Instrument.underlying == und, Instrument.instrument_type == "FUT", Instrument.expiry >= today,
            InstrumentVersion.provider == PROVIDER, InstrumentVersion.valid_to.is_(None),
        )
    )
    out.update({e: s for e, s in rows})
    return out


def backfill_futures(
    db: Session, client: FyersHistoryClient, und: str, start: date, end: date, today: date, log=print
) -> dict:
    """Bulk download of index futures 5-minute candles (spec §16.1): every monthly contract over its listed life
    (about three months before expiry), clipped to [start, end]. Coverage-aware, so stored days are skipped;
    days before a contract listed are recorded as not available, never filled in."""
    from app.broker.fyers.symbols import contract_key

    calendar(db, client, und, start, end, today)  # makes sure the monthly expiries are stored
    db.commit()
    syms = futures_symbols(db, client, und, start, today)
    monthly = sorted(db.scalars(
        select(OptionExpiry.expiry).where(OptionExpiry.underlying == und, OptionExpiry.provider == PROVIDER,
                                          OptionExpiry.monthly.is_(True), OptionExpiry.expiry >= start,
                                          OptionExpiry.expiry < today)
    ))
    missing = [e for e in monthly if e not in syms]
    log(f"{und}: {len(syms)} futures contracts, {len(missing)} past monthly expiries without a futures symbol")
    stats = {"contracts": len(syms), "requests": 0, "statuses": {}, "errors": 0,
             "expiries_without_symbol": [e.isoformat() for e in missing]}
    raw = get_settings().raw_archive_dir
    for e, sym in sorted(syms.items()):
        a, b = max(start, e - timedelta(days=FUTURES_LIFE_DAYS)), min(end, e)
        if a > b:
            continue
        spec = InstrumentSpec(contract_key("NSE", und, "FUT", e), "NSE", und, "FUT", sym, None, 0,
                              Decimal("0.05"), e)
        inst = get_or_create(db, spec)
        fetch = client.get_contract_history if e < today else client.get_history
        try:
            r = ingest_range(db, fetch, PROVIDER, inst.id, sym, "5m", a, b, raw)
        except ProviderLimitReached as exc:
            db.commit()
            stats["stopped"] = f"provider daily limit at {sym}: {exc}"
            log(f"  stopped: {stats['stopped']}")
            break
        db.commit()
        stats["requests"] += r.requests_made
        stats["errors"] += 1 if r.error else 0
        for st in r.statuses.values():
            stats["statuses"][st] = stats["statuses"].get(st, 0) + 1
    return {"underlying": und} | stats

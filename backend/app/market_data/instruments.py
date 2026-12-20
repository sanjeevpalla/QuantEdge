"""Upsert instruments and their versioned attributes from a parsed symbol master."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.broker.interfaces import InstrumentSpec
from app.db.models import Instrument, InstrumentVersion


def upsert_instruments(db: Session, specs: list[InstrumentSpec], provider: str, as_of: date) -> dict[str, int]:
    stats = {"new_instruments": 0, "new_versions": 0, "unchanged": 0}
    existing = {i.contract_key: i for i in db.scalars(
        select(Instrument).where(Instrument.contract_key.in_([s.contract_key for s in specs])))}
    ids = [i.id for i in existing.values()]
    current_versions = {v.instrument_id: v for v in db.scalars(select(InstrumentVersion).where(
        InstrumentVersion.instrument_id.in_(ids), InstrumentVersion.provider == provider,
        InstrumentVersion.valid_to.is_(None)))} if ids else {}
    for spec in specs:
        inst = existing.get(spec.contract_key)
        if inst is None:
            inst = Instrument(contract_key=spec.contract_key, exchange=spec.exchange, underlying=spec.underlying,
                              instrument_type=spec.instrument_type, expiry=spec.expiry, strike=spec.strike,
                              option_type=spec.option_type)
            db.add(inst)
            db.flush()
            existing[spec.contract_key] = inst
            stats["new_instruments"] += 1
        current = current_versions.get(inst.id)
        same = current is not None and (current.provider_symbol, current.provider_token, current.lot_size,
                                        current.tick_size) == (spec.provider_symbol, spec.provider_token,
                                                               spec.lot_size, spec.tick_size)
        if same:
            stats["unchanged"] += 1
            continue
        if current is not None:
            if current.valid_from == as_of:
                db.delete(current)
                db.flush()
            else:
                current.valid_to = as_of
        db.add(InstrumentVersion(instrument_id=inst.id, provider=provider, provider_symbol=spec.provider_symbol,
                                 provider_token=spec.provider_token, lot_size=spec.lot_size,
                                 tick_size=spec.tick_size, valid_from=as_of))
        stats["new_versions"] += 1
    return stats


def get_or_create(db: Session, spec: InstrumentSpec) -> Instrument:
    inst = db.scalars(select(Instrument).where(Instrument.contract_key == spec.contract_key)).first()
    if inst is None:
        inst = Instrument(contract_key=spec.contract_key, exchange=spec.exchange, underlying=spec.underlying,
                          instrument_type=spec.instrument_type, expiry=spec.expiry, strike=spec.strike,
                          option_type=spec.option_type)
        db.add(inst)
        db.flush()
    return inst

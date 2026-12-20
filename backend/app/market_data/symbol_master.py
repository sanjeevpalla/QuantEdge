"""Daily symbol-master refresh, shared by the CLI and the scheduler."""

from datetime import date

from sqlalchemy.dialects.postgresql import insert

from app.broker.fyers import symbols
from app.core.config import Settings
from app.db.models import InstrumentMasterSnapshot
from app.db.session import session_scope
from app.market_data.instruments import upsert_instruments


def refresh(settings: Settings, today: date) -> list[dict]:
    results = []
    for segment in symbols.SEGMENT_URLS:
        archived = symbols.download_and_archive(segment, settings.symbols_dir, today)
        specs, total = symbols.parse_master(archived.content)
        with session_scope() as db:
            stats = upsert_instruments(db, specs, symbols.PROVIDER, today)
            db.execute(insert(InstrumentMasterSnapshot).values(
                provider=symbols.PROVIDER, segment=segment, snapshot_date=today, source_url=archived.source_url,
                archive_path=str(archived.archive_path), sha256=archived.sha256, row_count=total,
                relevant_rows=len(specs)).on_conflict_do_nothing())
        results.append({"segment": segment, "rows": total, "nifty_banknifty_rows": len(specs),
                        "archive": str(archived.archive_path), **stats})
    return results

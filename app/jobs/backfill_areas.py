"""
One-off: goes through news reports already saved with no map position and counts each one against
the local government areas it names. New stories do this as they arrive, so run this once.

    python -m app.jobs.backfill_areas

Safe to run again: a story is only counted once per area.
"""

from sqlalchemy import text

from app.database import SessionLocal, ensure_schema
from app.jobs.runner import _record_area_mentions
from app.nlp import rules


def main() -> None:
    db = SessionLocal()
    try:
        ensure_schema(db)
        rows = db.execute(text("""
            SELECT id, raw_text, source_url, published_at
            FROM reports
            WHERE source_type = 'NEWS_SCRAPE'
              AND geocoded_latitude IS NULL
              AND verification_status <> 'REJECTED'
              AND source_url IS NOT NULL
        """)).fetchall()

        added = 0
        for row in rows:
            title, _, body = row.raw_text.partition("\n")
            if not rules.mentions_region(row.raw_text):
                continue
            added += _record_area_mentions(
                db, str(row.id), title, row.source_url, "news", row.published_at, rules.find_areas(title, body),
            )
        db.commit()
        print(f"Checked {len(rows)} reports with no position. Added {added} area counts.")
    finally:
        db.close()


if __name__ == "__main__":
    main()

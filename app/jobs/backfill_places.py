"""
One-off: reads the news reports already saved with today's rules and place list, and adds a pin for
each place a story names beside the waste. Stories are only read once, so older ones need this.

    python -m app.jobs.backfill_places            shows what it would do and changes nothing
    python -m app.jobs.backfill_places --apply    adds the pins

Every new pin is unconfirmed. A place that already has a pin nearby joins it and that pin keeps its
status, so this is safe to run again. Rejected reports are skipped, and rejecting a report later hides
every unconfirmed pin that rests on it alone. A place a reviewer took off a story stays off it.
"""

import sys
from types import SimpleNamespace

from sqlalchemy import text

from app.config import settings
from app.database import SessionLocal
from app.geocoding.resolver import normalise, place_index, resolve_in_gazetteer
from app.jobs.runner import GEOCODE_STATUS, RunStats, _publish_other_places, _publish_unconfirmed_site, compute_confidence
from app.nlp import rules
from app.nlp.extractor import waste_type_to_enum
from app.regions import states_mentioned


def _give_report_its_place(db, report_id: str, place: str, geo) -> None:
    """A report that had no position takes its first pin's, so a reviewer sees where it is."""
    db.execute(text("""
        UPDATE reports
        SET extracted_location_text = COALESCE(extracted_location_text, :place),
            geocode_status = CAST(:status AS "GeocodeStatus"),
            geocoded_latitude = :lat, geocoded_longitude = :lng, geocode_source = :source
        WHERE id = CAST(:rid AS uuid) AND geocoded_latitude IS NULL
    """), {"rid": report_id, "place": place, "status": GEOCODE_STATUS[geo.source],
           "lat": geo.latitude, "lng": geo.longitude, "source": geo.source})


def _add_pins(db, row, places: list[str], first_geo, waste_type: str, stats: RunStats, state=None) -> None:
    report_id = str(row.id)
    article = SimpleNamespace(published_at=row.published_at)
    if row.linked_site_id is None:
        if _publish_unconfirmed_site(db, report_id, article, first_geo, waste_type) == "created":
            stats.created_sites += 1
        else:
            stats.linked_sites += 1
        _give_report_its_place(db, report_id, places[0], first_geo)
        places = places[1:]
    _publish_other_places(db, report_id, article, places, None, waste_type, stats, state)


def main(apply: bool) -> None:
    db = SessionLocal()
    stats = RunStats()
    try:
        indexes: dict[str, dict[str, str]] = {}
        rows = db.execute(text("""
            SELECT id, raw_text, published_at, linked_site_id, removed_places FROM reports
            WHERE source_type = 'NEWS_SCRAPE' AND verification_status <> 'REJECTED'
            ORDER BY scraped_at
        """)).fetchall()

        for row in rows:
            title, _, body = row.raw_text.partition("\n")
            # Each story is read against the places of the focus state it names most.
            states = states_mentioned(row.raw_text)
            if not states:
                continue
            state = states[0]
            index = indexes.setdefault(state, place_index(db, state))
            ex = rules.extract(title, body, index)
            if not ex["is_dumping_related"]:
                continue
            removed = {normalise(p) for p in row.removed_places}
            wanted = [p for p in ex["location_mentions"] if not rules.is_whole_area(p) and normalise(p) not in removed]
            located = [(p, resolve_in_gazetteer(p, db, state)) for p in wanted]
            located = [(p, g) for p, g in located if g is not None]
            if not located:
                continue
            # The same test a new story has to pass in the runner.
            confidence = compute_confidence(ex["confidence"], located[0][1].source, full_text=bool(body.strip()))
            if confidence < settings.min_confidence_to_publish:
                continue

            places = [p for p, _ in located]
            print(f"{title[:70]}\n    {', '.join(places)}")
            if apply:
                _add_pins(db, row, places, located[0][1], waste_type_to_enum(ex["waste_type"]), stats, state)
                db.commit()

        if apply:
            print(f"Done. New pins: {stats.created_sites}. Joined a pin already there: {stats.linked_sites}.")
        else:
            print("Nothing was changed. Run again with --apply to add these pins.")
    finally:
        db.close()


if __name__ == "__main__":
    main("--apply" in sys.argv)

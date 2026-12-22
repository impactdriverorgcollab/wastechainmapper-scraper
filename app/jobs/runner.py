"""
Job runner: processes one news scrape end to end.

  1. Record a scrape_jobs row as RUNNING
  2. Read the feeds and drop articles that were already processed
  3. Download the remaining articles
  4. Ask Claude what each one describes
  5. Geocode the place it names
  6. Write a report (dumping) and/or a waste flow (collection event) to Postgres
  7. Mark the job DONE or FAILED

One bad article never stops the run: each article is its own transaction.
"""

import json
import logging
import threading
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal, ensure_schema
from app.geocoding.resolver import NIGERIA, GeoResult, place_index, resolve_any, resolve_in_gazetteer
from app.nlp import rules
from app.nlp.extractor import ExtractionResult, extract_from_text, waste_type_to_enum
from app.regions import BY_CODE, state_code, states_mentioned
from app.scrapers.news import ScrapedArticle, collect_candidates, fetch_articles, mentions_region

log = logging.getLogger(__name__)

# One run at a time per process. The server mode can be triggered by the scheduler and by hand.
_run_lock = threading.Lock()

GEOCODE_STATUS = {
    "gazetteer_exact": "RESOLVED_GAZETTEER",
    "gazetteer_fuzzy": "RESOLVED_GAZETTEER",
    "nominatim": "RESOLVED_NOMINATIM",
}
SOURCE_WEIGHT = {"gazetteer_exact": 1.0, "gazetteer_fuzzy": 0.85, "nominatim": 0.7}

# Applied on top of the source weight.
HEADLINE_ONLY_WEIGHT = 0.85   # the article page could not be downloaded
ALTERNATE_PLACE_WEIGHT = 0.8  # pinned from a secondary place name, not the main one
UNLOCATED_WEIGHT = 0.5        # no map position at all


@dataclass
class RunStats:
    created_reports: int = 0
    created_flows: int = 0
    created_sites: int = 0
    linked_sites: int = 0
    area_mentions: int = 0
    skipped_seen: int = 0
    not_relevant: int = 0
    extraction_failed: int = 0
    extracted_ok: int = 0
    failed: int = 0

    def as_dict(self) -> dict:
        return {
            "created": self.created_reports,
            "flows": self.created_flows,
            "sites_created": self.created_sites,
            "sites_linked": self.linked_sites,
            "area_mentions": self.area_mentions,
            "skipped": self.skipped_seen + self.not_relevant,
            "skipped_seen": self.skipped_seen,
            "not_relevant": self.not_relevant,
            "extraction_failed": self.extraction_failed,
            "failed": self.failed,
        }


def compute_confidence(
    nlp_confidence: float,
    geocode_source: Optional[str],
    *,
    full_text: bool = True,
    primary_place: bool = True,
) -> float:
    """
    Model certainty multiplied by how trustworthy the position and the text were.
    Exact gazetteer match 1.0, fuzzy 0.85, OpenStreetMap 0.7, no position 0.5.
    """
    if geocode_source in SOURCE_WEIGHT:
        score = nlp_confidence * SOURCE_WEIGHT[geocode_source]
        if not primary_place:
            score *= ALTERNATE_PLACE_WEIGHT
    else:
        score = nlp_confidence * UNLOCATED_WEIGHT
    if not full_text:
        score *= HEADLINE_ONLY_WEIGHT
    return round(min(max(score, 0.0), 1.0), 3)


# ── Database helpers ──────────────────────────────────────────────────────────

def _start_job(db: Session, job_id: Optional[str]) -> str:
    if job_id is None:
        row = db.execute(text("""
            INSERT INTO scrape_jobs (id, job_type, status, started_at, created_at)
            VALUES (gen_random_uuid(), 'news_scrape', 'RUNNING', NOW(), NOW())
            RETURNING id
        """)).fetchone()
        db.commit()
        return str(row[0])

    db.execute(text("""
        UPDATE scrape_jobs SET status = 'RUNNING', started_at = NOW()
        WHERE id = CAST(:id AS uuid)
    """), {"id": job_id})
    db.commit()
    return job_id


def _already_seen(db: Session, urls: list[str]) -> set[str]:
    """URLs we have processed before, either recorded as seen or already saved as a report."""
    if not urls:
        return set()
    rows = db.execute(text("""
        SELECT url FROM seen_articles WHERE url = ANY(:urls)
        UNION
        SELECT source_url FROM reports WHERE source_url = ANY(:urls)
    """), {"urls": urls}).fetchall()
    return {r[0] for r in rows}


def _mark_seen(db: Session, article: ScrapedArticle, outcome: str) -> None:
    # Both addresses are stored: the feed address is what the next run will see before
    # downloading anything, the publisher address is what the saved report points to.
    for url in {article.feed_url, article.url}:
        db.execute(text("""
            INSERT INTO seen_articles (url, source, outcome)
            VALUES (:url, :source, :outcome)
            ON CONFLICT (url) DO NOTHING
        """), {"url": url, "source": article.source, "outcome": outcome})


def _insert_waste_flow(db: Session, article: ScrapedArticle, ex: ExtractionResult, geo: GeoResult, waste_type: str) -> None:
    db.execute(text("""
        INSERT INTO waste_flows (
            id, waste_type, status,
            origin_lat, origin_lng, lga, ward,
            estimated_tonnage, collected_at, notes,
            created_at, updated_at
        ) VALUES (
            gen_random_uuid(),
            CAST(:waste_type AS "WasteType"),
            CAST('COLLECTED' AS "FlowStatus"),
            :lat, :lng, :lga, :ward,
            :tonnage, COALESCE(:collected_at, NOW()), :notes,
            NOW(), NOW()
        )
    """), {
        "waste_type": waste_type,
        "lat": geo.latitude,
        "lng": geo.longitude,
        "lga": geo.lga,
        "ward": geo.ward,
        "tonnage": ex["estimated_tonnage"],
        "collected_at": article.published_at,
        "notes": f"Auto-detected from news article: {article.url}\n{ex['summary']}".strip(),
    })


def _insert_report(
    db: Session,
    article: ScrapedArticle,
    ex: ExtractionResult,
    geo: Optional[GeoResult],
    confidence: float,
    waste_type: str,
    state: Optional[str] = None,
) -> str:
    """
    Saves the report and returns its id. state is the state the story is about. It matters most when the
    story could not be placed: it sends the report to that state's reviewers. With a position, the API
    sets the state and LGA from the position.
    """
    raw_text = f"{article.title}\n\n{article.full_text}"[:10000]
    row = db.execute(text("""
        INSERT INTO reports (
            id, raw_text, source_url, source_type,
            extracted_location_text, extracted_waste_type,
            extracted_severity, extracted_urgency,
            geocode_status, geocoded_latitude, geocoded_longitude, geocode_source,
            confidence_score, verification_status, state_code,
            published_at, scraped_at, created_at, updated_at
        ) VALUES (
            gen_random_uuid(),
            :raw_text, :source_url, 'NEWS_SCRAPE',
            :location_text, CAST(:waste_type AS "WasteType"),
            :severity, :urgency,
            CAST(:geocode_status AS "GeocodeStatus"),
            :lat, :lng, :geocode_source,
            :confidence, 'UNVERIFIED', :state_code,
            :published_at, NOW(), NOW(), NOW()
        )
        RETURNING id
    """), {
        "raw_text": raw_text,
        "source_url": article.url,
        "location_text": ex["primary_location"],
        "waste_type": waste_type,
        "severity": ex["severity"],
        "urgency": ex["urgency"],
        "geocode_status": GEOCODE_STATUS.get(geo.source, "UNRESOLVED") if geo else "UNRESOLVED",
        "lat": geo.latitude if geo else None,
        "lng": geo.longitude if geo else None,
        "geocode_source": geo.source if geo else None,
        "confidence": confidence,
        "state_code": None if geo else state_code(state),
        "published_at": article.published_at,
    }).fetchone()
    return str(row[0])


# Two reports about the same place should be one site. A site counts as "the same place" when it is
# within about 300 m, or has the same name and is within about 5 km (names in older data were typed
# by hand and their coordinates are rough).
_SAME_SITE_SQL = """
    SELECT id FROM dump_sites
    WHERE status <> 'INACTIVE'
      AND latitude IS NOT NULL AND longitude IS NOT NULL
      AND (
        (abs(latitude - :lat) < 0.003 AND abs(longitude - :lng) < 0.003)
        OR (LOWER(community_name) = LOWER(:name) AND abs(latitude - :lat) < 0.05 AND abs(longitude - :lng) < 0.05)
      )
    ORDER BY (LOWER(community_name) = LOWER(:name)) DESC, abs(latitude - :lat) + abs(longitude - :lng)
    LIMIT 1
"""


def _publish_unconfirmed_site(
    db: Session,
    report_id: str,
    article: ScrapedArticle,
    geo: GeoResult,
    waste_type: str,
    main_place: bool = True,
) -> str:
    """
    Puts a located dumping report on the map as an UNCONFIRMED site (tier LOW), or adds the report
    to the site that is already there. A reviewer upgrades it later: corroborating makes it
    corroborated, field-verifying makes it field-verified. Rejecting every report hides it again.
    A story can name several places, so main_place=False adds a pin without moving the report's own
    link. Every pin lists the report in source_report_ids. Returns "created" or "linked".
    """
    name = geo.display_name or ""
    existing = db.execute(text(_SAME_SITE_SQL), {"lat": geo.latitude, "lng": geo.longitude, "name": name}).fetchone()

    if existing:
        site_id = str(existing[0])
        db.execute(text("""
            UPDATE dump_sites
            SET source_report_ids = array_append(source_report_ids, CAST(:rid AS uuid))
            WHERE id = CAST(:sid AS uuid) AND NOT (CAST(:rid AS uuid) = ANY(source_report_ids))
        """), {"rid": report_id, "sid": site_id})
        outcome = "linked"
    else:
        row = db.execute(text("""
            INSERT INTO dump_sites (
                location, latitude, longitude, status, waste_type, confidence_tier,
                community_name, ward, lga, source_report_ids, image_urls,
                first_seen_at, created_at, updated_at
            ) VALUES (
                ST_MakePoint(CAST(:lng AS double precision), CAST(:lat AS double precision))::geography,
                CAST(:lat AS double precision), CAST(:lng AS double precision),
                'UNVERIFIED', CAST(:waste_type AS "WasteType"), 'LOW',
                :name, :ward, :lga, ARRAY[CAST(:rid AS uuid)], '{}',
                COALESCE(:published_at, NOW()), NOW(), NOW()
            )
            RETURNING id
        """), {
            "lat": geo.latitude, "lng": geo.longitude, "waste_type": waste_type,
            "name": name or None,
            # The gazetteer stores "Unknown" when OpenStreetMap has no ward. Showing that as a ward would mislead.
            "ward": None if (geo.ward or "Unknown") == "Unknown" else geo.ward,
            "lga": geo.lga, "rid": report_id, "published_at": article.published_at,
        }).fetchone()
        site_id = str(row[0])
        outcome = "created"

    if main_place:
        db.execute(text("UPDATE reports SET linked_site_id = CAST(:sid AS uuid) WHERE id = CAST(:rid AS uuid)"),
                   {"sid": site_id, "rid": report_id})
    return outcome


def _publish_other_places(
    db: Session, report_id: str, article, places: list[str], skip: Optional[str], waste_type: str, stats: "RunStats",
    state: Optional[str] = None,
) -> None:
    """
    A story that lists several places gets a pin for each, each one unconfirmed. Only places in our own
    list qualify, and never a name that covers a whole LGA.
    """
    for place in places:
        if place == skip or rules.is_whole_area(place):
            continue
        geo = resolve_in_gazetteer(place, db, state)
        if geo is None:
            continue
        if _publish_unconfirmed_site(db, report_id, article, geo, waste_type, main_place=False) == "created":
            stats.created_sites += 1
        else:
            stats.linked_sites += 1


def _record_area_mentions(db: Session, report_id: Optional[str], title: str, url: str, source: Optional[str],
                         published_at, areas: list[str]) -> int:
    """
    Counts a story against the areas it names. Used when a story has no place exact enough for a pin,
    so it still shows on the map as a count for the whole area. Returns how many rows were new.
    """
    added = 0
    for lga in areas:
        result = db.execute(text("""
            INSERT INTO area_mentions (lga, report_id, title, source_url, source, published_at)
            VALUES (:lga, CAST(:rid AS uuid), :title, :url, :source, :published_at)
            ON CONFLICT (lga, source_url) DO NOTHING
        """), {"lga": lga, "rid": report_id, "title": title[:300], "url": url, "source": source, "published_at": published_at})
        added += result.rowcount or 0
    return added


# ── One article ───────────────────────────────────────────────────────────────

def _story_states(article: ScrapedArticle, extraction: Optional[ExtractionResult] = None) -> list[str]:
    """
    The states a story is about, most likely first: the state the model names, then the focus states
    the text names (most often first), then the state whose search found it. A state outside the focus
    states can only come from the model, for example a Kano story with an Abuja dateline.
    """
    found = states_mentioned(f"{article.title} {article.full_text}")
    named = extraction.get("state") if extraction else None
    ordered = [named, *found, article.state]
    return list(dict.fromkeys(s for s in ordered if s))


def _places_of(db: Session, states: list[str]) -> dict[str, str]:
    """The gazetteer names of the focus states a story names, or every name when it names none."""
    focus = [s for s in states if s in BY_CODE]
    if not focus:
        return place_index(db)
    merged: dict[str, str] = {}
    for state in focus:
        merged.update(place_index(db, state))
    return merged


def _extract(db: Session, article: ScrapedArticle) -> Optional[ExtractionResult]:
    """Read one article with the configured extractor. None means "try again later"."""
    if settings.extractor == "claude":
        return extract_from_text(f"{article.title}\n\n{article.full_text}")
    # Rules never fail, so they never ask for a retry.
    places = _places_of(db, _story_states(article))
    return rules.extract(article.title, article.full_text, places, full_text=article.full_text_fetched)


def _areas_of(article: ScrapedArticle, states: list[str]) -> list[str]:
    """LGA codes the story names, in the focus states it is about. None for a story about another state."""
    focus = [s for s in states if s in BY_CODE]
    if states and not focus:
        return []
    return rules.find_areas(article.title, article.full_text, focus)


def _locate(db: Session, candidates: list[str], states: list[str]) -> tuple[Optional[GeoResult], Optional[str], Optional[str]]:
    """
    Finds the first candidate place inside the story's state, trying each state in turn.
    Returns (position, the name that matched, the state it was found in).
    """
    if not candidates:
        return None, None, (states[0] if states else None)
    if states and states[0] not in BY_CODE:
        # The story is about a state we do not cover yet. Search all of Nigeria, so a pin never lands
        # in a focus state by a shared name.
        geo, matched = resolve_any(candidates, db, region=NIGERIA)
        return geo, matched, states[0]
    for state in [s for s in states if s in BY_CODE]:
        geo, matched = resolve_any(candidates, db, state=state)
        if geo:
            return geo, matched, state
    return None, None, (states[0] if states else None)


def _process_article(db: Session, article: ScrapedArticle, stats: RunStats) -> Optional[str]:
    """
    Returns the outcome to remember for this article, or None when it should be retried
    on the next run (the language model was unreachable). Writes are left uncommitted for the caller.
    """
    # Free local check before paying for a model call: a downloaded story that never names Rivers,
    # Lagos, the FCT or a place in them is about somewhere else (Bristol, Cross River and Michigan
    # all came back from the keyword searches).
    # Headline-only items are left to the model, since their text is too short to judge.
    if article.full_text_fetched and not mentions_region(f"{article.title} {article.full_text}"):
        stats.not_relevant += 1
        return "off_region"

    extraction = _extract(db, article)
    if extraction is None:
        stats.extraction_failed += 1
        return None
    stats.extracted_ok += 1

    dumping = extraction["is_dumping_related"]
    collection = extraction["is_collection_event"]
    if not dumping and not collection:
        stats.not_relevant += 1
        return "not_relevant"

    primary = extraction["primary_location"]
    candidates = [p for p in [primary, *extraction["location_mentions"]] if p]
    states = _story_states(article, extraction)
    geo, matched, state = _locate(db, candidates, states)

    waste_type = waste_type_to_enum(extraction["waste_type"])
    outcomes: list[str] = []

    # A clean-up or collection event is recorded as waste moving, not as a new dump.
    if collection and geo:
        _insert_waste_flow(db, article, extraction, geo, waste_type)
        stats.created_flows += 1
        outcomes.append("flow")
        log.info("Waste flow recorded for '%s'", matched)

    if dumping:
        confidence = compute_confidence(
            extraction["confidence"],
            geo.source if geo else None,
            full_text=article.full_text_fetched,
            primary_place=(matched == primary),
        )
        report_id = _insert_report(db, article, extraction, geo, confidence, waste_type, state)
        stats.created_reports += 1

        # Put it on the map as an unconfirmed site, but only when the place is certain enough that a
        # wrong pin is unlikely: a name from our own gazetteer (not a live search guess) and a
        # confidence above the floor. Everything else waits in the review queue for a person.
        if (
            settings.publish_unconfirmed_sites
            and geo is not None
            and geo.source in ("gazetteer_exact", "gazetteer_fuzzy")
            and confidence >= settings.min_confidence_to_publish
        ):
            if _publish_unconfirmed_site(db, report_id, article, geo, waste_type) == "created":
                stats.created_sites += 1
            else:
                stats.linked_sites += 1
            _publish_other_places(db, report_id, article, extraction["location_mentions"], matched, waste_type, stats, state)
        else:
            # No pin. The story still counts towards the area it names.
            stats.area_mentions += _record_area_mentions(
                db, report_id, article.title, article.url, article.source, article.published_at,
                _areas_of(article, states),
            )
        outcomes.append("report")

    return "+".join(outcomes) if outcomes else "collection_without_location"


# ── Whole job ─────────────────────────────────────────────────────────────────

def run_news_scrape_job(job_id: Optional[str] = None) -> dict:
    if not _run_lock.acquire(blocking=False):
        log.warning("A scrape is already running in this process, skipping")
        return {"status": "already_running"}

    db: Session = SessionLocal()
    stats = RunStats()

    try:
        ensure_schema(db)
        job_id = _start_job(db, job_id)

        log.info("Reading articles with the '%s' extractor", settings.extractor)
        log.info("Reading articles with the '%s' extractor", settings.extractor)
        candidates = collect_candidates()
        seen = _already_seen(db, [c.feed_url for c in candidates])
        fresh = [c for c in candidates if c.feed_url not in seen]
        stats.skipped_seen = len(candidates) - len(fresh)

        # Cost guard: the newest items first, capped per run. The rest wait for the next run.
        fresh.sort(key=lambda c: c.published_at.timestamp() if c.published_at else 0, reverse=True)
        if len(fresh) > settings.max_articles_per_run:
            log.info("Capping this run at %d of %d new articles", settings.max_articles_per_run, len(fresh))
            fresh = fresh[: settings.max_articles_per_run]

        articles = fetch_articles(fresh)

        # The publisher address may be known now and already saved from an earlier run.
        known = _already_seen(db, [a.url for a in articles])

        for article in articles:
            if article.url in known:
                stats.skipped_seen += 1
                _mark_seen(db, article, "duplicate")
                db.commit()
                continue
            try:
                outcome = _process_article(db, article, stats)
                if outcome:
                    _mark_seen(db, article, outcome)
                db.commit()
            except Exception as exc:
                db.rollback()
                stats.failed += 1
                log.error("Article failed, continuing: %s (%s)", article.url, exc, exc_info=True)

        # If every model call failed (bad key, outage), say so loudly instead of reporting an
        # empty but successful run. Nothing was recorded as seen, so the next run retries.
        if stats.extraction_failed and stats.extracted_ok == 0:
            raise RuntimeError(
                f"All {stats.extraction_failed} language model calls failed. Check ANTHROPIC_API_KEY and the API status."
            )

        db.execute(text("""
            UPDATE scrape_jobs
            SET status = 'DONE', completed_at = NOW(),
                metadata = CAST(:meta AS jsonb)
            WHERE id = CAST(:id AS uuid)
        """), {"id": job_id, "meta": json.dumps(stats.as_dict())})
        db.commit()

        log.info("Job %s done: %s", job_id, stats.as_dict())
        return {"job_id": job_id, **stats.as_dict()}

    except Exception as exc:
        log.error("Job %s failed: %s", job_id, exc, exc_info=True)
        try:
            db.rollback()
            if job_id:
                db.execute(text("""
                    UPDATE scrape_jobs
                    SET status = 'FAILED', completed_at = NOW(), error_msg = :err,
                        metadata = CAST(:meta AS jsonb)
                    WHERE id = CAST(:id AS uuid)
                """), {"id": job_id, "err": str(exc)[:2000], "meta": json.dumps(stats.as_dict())})
                db.commit()
        except Exception:
            log.error("Could not record the failure on the job row", exc_info=True)
        raise
    finally:
        db.close()
        _run_lock.release()

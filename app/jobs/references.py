"""
Published references about waste in Rivers State, kept as a reading list beside the map:

  research   studies and reports, from OpenAlex (an open index of scholarly works, no key needed)
  notice     government notices, tenders, contract awards and sanitation plans, from news searches

These are not sites. Nothing here puts a pin on the map: a reviewer reads the source. Run on its own with

    python -m app.jobs.references

and it also runs at the end of each scrape.
"""

import logging
import re
from datetime import date, datetime
from typing import Optional
from urllib.parse import quote

import httpx
from sqlalchemy import text

from app.database import SessionLocal
from app.geocoding.resolver import place_index
from app.nlp import rules
from app.regions import mentions_state
from app.scrapers.news import HEADERS, _parse_rss, _plain

log = logging.getLogger(__name__)

OPENALEX = "https://api.openalex.org/works"
RESEARCH_SEARCHES = (
    '"Port Harcourt" solid waste',
    '"Rivers State" solid waste',
    '"Rivers State" waste management',
    '"Port Harcourt" dumpsite',
    '"Port Harcourt" plastic waste',
)
FROM_YEAR = 2010
PER_SEARCH = 25

# Official words that mark an announcement rather than a story about a dump.
NOTICE_SEARCHES = (
    '"Rivers State" (tender OR "invitation to bid" OR "contract award" OR procurement) (waste OR refuse OR sanitation)',
    'RIWAMA (notice OR announcement OR "public notice" OR directive)',
    '"Rivers State" "Ministry of Environment" (refuse OR waste OR sanitation) (notice OR plan OR directive)',
    '"Rivers State" ("sanitation plan" OR "environmental sanitation" OR "dumpsite closure")',
)
NOTICE_WORDS = re.compile(
    r"\b(tender|invitation to bid|bid|contract|award|procurement|notice|directive|plan|policy|ban|closure|levy|sanitation exercise|agency|ministry|riwama)\b",
    re.I,
)
WASTE_WORDS = re.compile(r"\b(waste|refuse|dump|dumpsite|sanitation|garbage|landfill|recycl)\w*", re.I)


def _abstract(inverted: Optional[dict]) -> str:
    """OpenAlex stores abstracts as word positions. This puts the words back in order."""
    if not inverted:
        return ""
    slots: dict[int, str] = {}
    for word, positions in inverted.items():
        for p in positions:
            slots[p] = word
    return " ".join(slots[i] for i in sorted(slots))


def research_from_openalex(payload: dict, index: dict[str, str]) -> list[dict]:
    """Works that are about Rivers State: the place must be in the title or the abstract, not just the query."""
    out = []
    for w in payload.get("results", []):
        title = (w.get("title") or "").strip()
        if not title:
            continue
        body = _abstract(w.get("abstract_inverted_index"))
        if not mentions_state(f"{title} {body}", "RI"):
            continue
        url = w.get("doi") or (w.get("primary_location") or {}).get("landing_page_url") or w.get("id")
        if not url:
            continue
        authors = ", ".join(a["author"]["display_name"] for a in (w.get("authorships") or [])[:4] if a.get("author"))
        venue = ((w.get("primary_location") or {}).get("source") or {}).get("display_name")
        published = w.get("publication_date")
        out.append({
            "kind": "research", "title": title[:500], "url": url, "authors": authors or None, "venue": venue,
            "published_on": date.fromisoformat(published) if published else None,
            "places": rules.find_places(title, body, index)[:5], "source": "OpenAlex",
        })
    return out


def notices_from_rss(xml_text: str) -> list[dict]:
    """News items that read as official announcements about waste, not as reports of a dump."""
    out = []
    for item in _parse_rss(xml_text):
        title = item["title"].strip()
        description = _plain(item["description"])
        blob = f"{title} {description}"
        if not (mentions_state(blob, "RI") and WASTE_WORDS.search(blob) and NOTICE_WORDS.search(blob)):
            continue
        published: Optional[datetime] = item["published_at"]
        out.append({
            "kind": "notice", "title": title[:500], "url": item["link"], "authors": None, "venue": None,
            "published_on": published.date() if published else None, "places": [], "source": "Google News",
        })
    return out


def _save(db, rows: list[dict]) -> int:
    saved = 0
    for r in rows:
        result = db.execute(text("""
            INSERT INTO research_references (kind, title, url, authors, published_on, venue, places, source)
            VALUES (:kind, :title, :url, :authors, :published_on, :venue, :places, :source)
            ON CONFLICT (url) DO NOTHING
        """), r)
        saved += result.rowcount or 0
    db.commit()
    return saved


def run() -> dict:
    db = SessionLocal()
    found = {"research": 0, "notices": 0, "saved": 0}
    try:
        # Rivers places only: the research and notices this job reads are about Rivers.
        index = place_index(db, "RI")
        rows: list[dict] = []
        with httpx.Client(timeout=30, headers=HEADERS, follow_redirects=True) as client:
            for query in RESEARCH_SEARCHES:
                try:
                    r = client.get(OPENALEX, params={
                        "search": query, "per-page": PER_SEARCH, "filter": f"from_publication_date:{FROM_YEAR}-01-01",
                        "select": "id,title,doi,publication_date,authorships,primary_location,abstract_inverted_index",
                    })
                    r.raise_for_status()
                    batch = research_from_openalex(r.json(), index)
                    found["research"] += len(batch)
                    rows += batch
                except httpx.HTTPError as e:
                    log.warning("OpenAlex search failed for %r: %s", query, e)
            for query in NOTICE_SEARCHES:
                try:
                    r = client.get(f"https://news.google.com/rss/search?q={quote(query)}&hl=en-NG&gl=NG&ceid=NG:en")
                    r.raise_for_status()
                    batch = notices_from_rss(r.text)
                    found["notices"] += len(batch)
                    rows += batch
                except httpx.HTTPError as e:
                    log.warning("Notice search failed for %r: %s", query, e)
        found["saved"] = _save(db, rows)
        log.info("References: %d research, %d notices found, %d new", found["research"], found["notices"], found["saved"])
    finally:
        db.close()
    return found


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    print(run())

"""
Geocoding pipeline for extracted location mentions.

Priority order:
1. Exact match in local gazetteer table (name or alias, ignoring case)
2. Fuzzy match in local gazetteer (rapidfuzz, high threshold)
3. Nominatim (OSM) with Rivers State bias
4. Give up and let the caller store the report as UNRESOLVED

The gazetteer is always tried for every candidate name before Nominatim is called, because
a local match is both more accurate and free.

Nominatim's usage policy allows 1 request per second and asks for an identifying
User-Agent. Both are handled here, and results (including misses) are cached for the
life of the process.
"""

import logging
import re
import time
from dataclasses import dataclass
from typing import Iterable, Optional

import httpx
from rapidfuzz import fuzz, process
from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_HEADERS = {
    "User-Agent": "WasteChainMapper/0.2 (juniorforge68@gmail.com)",
    "Referer": "https://github.com/impactdriverorgcollab/wastechainmapper-scraper",
}
# Bias Nominatim results towards Rivers State bounding box
RIVERS_STATE_VIEWBOX = "6.5,4.2,7.9,5.5"  # min_lng,min_lat,max_lng,max_lat
# Anything outside this box is rejected even if Nominatim returns it.
RIVERS_STATE_BOUNDS = (4.0, 6.0, 6.0, 8.5)  # min_lat, max_lat, min_lng, max_lng

# Similarity needed to accept a gazetteer match that is not an exact one. It is deliberately very
# high. Many Rivers State communities differ by one letter (Rumuola / Rumuofa / Rumuokoro are three
# different places kilometres apart), so a one-letter difference must never count as the same place.
# Formatting differences (case, hyphens, "community") are already handled by normalise(), so this
# only has to forgive a stray character in a long name. Misses fall back to a live OpenStreetMap
# search, which is far cheaper than a dump site pinned to the wrong community.
FUZZY_THRESHOLD = 94


@dataclass
class GeoResult:
    latitude: float
    longitude: float
    source: str          # "gazetteer_exact" | "gazetteer_fuzzy" | "nominatim"
    gazetteer_id: Optional[str] = None
    display_name: Optional[str] = None
    lga: Optional[str] = None
    ward: Optional[str] = None


def normalise(name: str) -> str:
    """Lower-case, drop punctuation and filler words so 'Trans-Amadi' equals 'trans amadi'."""
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", name.lower().replace("&", " and "))
    words = [w for w in cleaned.split() if w not in {"the", "community", "town", "area", "village"}]
    return " ".join(words)


def resolve_any(
    candidates: Iterable[str],
    db: Session,
    lga_hint: Optional[str] = None,
) -> tuple[Optional[GeoResult], Optional[str]]:
    """
    Try each candidate name against the gazetteer first, then each against Nominatim.
    Returns (result, the candidate that matched), or (None, None).
    """
    names = [n for n in dict.fromkeys(c.strip() for c in candidates if c and c.strip()) if len(n) >= 3]

    for name in names:
        result = _gazetteer_exact(name, db, lga_hint) or _gazetteer_fuzzy(name, db, lga_hint)
        if result:
            return result, name

    for name in names:
        result = _nominatim(name)
        if result:
            return result, name

    return None, None


def resolve_in_gazetteer(name: str, db: Session) -> Optional[GeoResult]:
    """Our own place list only, never a live search. Used wherever a wrong guess would become a pin."""
    return _gazetteer_exact(name, db, None) or _gazetteer_fuzzy(name, db, None)


def resolve_location(
    location_text: str,
    db: Session,
    lga_hint: Optional[str] = None,
) -> Optional[GeoResult]:
    """Single-name entry point. Returns None if the location cannot be resolved."""
    result, _ = resolve_any([location_text], db, lga_hint)
    return result


# ── Gazetteer exact ──────────────────────────────────────────────────────────

_EXACT_SQL = """
    SELECT id, community_name, ward, lga, centroid_lat, centroid_lng
    FROM gazetteer
    WHERE centroid_lat IS NOT NULL AND centroid_lng IS NOT NULL
      AND (
        LOWER(community_name) = LOWER(:name)
        OR EXISTS (SELECT 1 FROM unnest(aliases) AS a WHERE LOWER(a) = LOWER(:name))
      )
      {lga_clause}
    ORDER BY (LOWER(community_name) = LOWER(:name)) DESC
    LIMIT 1
"""


def _gazetteer_exact(name: str, db: Session, lga_hint: Optional[str]) -> Optional[GeoResult]:
    query = text(_EXACT_SQL.format(lga_clause="AND LOWER(lga) = LOWER(:lga)" if lga_hint else ""))
    params = {"name": name.strip()}
    if lga_hint:
        params["lga"] = lga_hint

    row = db.execute(query, params).fetchone()
    if not row:
        return None
    return GeoResult(
        latitude=row.centroid_lat,
        longitude=row.centroid_lng,
        source="gazetteer_exact",
        gazetteer_id=str(row.id),
        display_name=row.community_name,
        lga=row.lga,
        ward=row.ward,
    )


# ── Gazetteer fuzzy ──────────────────────────────────────────────────────────

# The whole gazetteer (a few hundred to a few thousand rows) is read once and reused for a few
# minutes, so each place name in a run does not trigger another full table read.
_GAZETTEER_TTL_SECONDS = 600
_gazetteer_cache: dict[Optional[str], tuple[float, dict[str, object]]] = {}


def clear_gazetteer_cache() -> None:
    _gazetteer_cache.clear()


def _load_candidates(db: Session, lga_hint: Optional[str]) -> dict[str, object]:
    """Every community name and alias, keyed by its normalised form, with its gazetteer row."""
    cached = _gazetteer_cache.get(lga_hint)
    if cached and time.time() - cached[0] < _GAZETTEER_TTL_SECONDS:
        return cached[1]

    query = text("""
        SELECT id, community_name, ward, lga, centroid_lat, centroid_lng, aliases
        FROM gazetteer
        WHERE centroid_lat IS NOT NULL AND centroid_lng IS NOT NULL
        {lga_clause}
    """.format(lga_clause="AND LOWER(lga) = LOWER(:lga)" if lga_hint else ""))
    rows = db.execute(query, {"lga": lga_hint} if lga_hint else {}).fetchall()

    candidates: dict[str, object] = {}
    # Official names win over another place's alias when both normalise to the same text.
    for row in rows:
        key = normalise(row.community_name)
        if key:
            candidates.setdefault(key, row)
    for row in rows:
        for label in row.aliases or []:
            key = normalise(label)
            if key:
                candidates.setdefault(key, row)

    _gazetteer_cache[lga_hint] = (time.time(), candidates)
    return candidates


def place_index(db: Session) -> dict[str, str]:
    """
    Every gazetteer name and alias in normalised form, mapped to the official community name.
    The rule-based extractor looks for these in article text to find where a story happened.
    """
    return {key: row.community_name for key, row in _load_candidates(db, None).items()}


def _gazetteer_fuzzy(name: str, db: Session, lga_hint: Optional[str]) -> Optional[GeoResult]:
    candidates = _load_candidates(db, lga_hint)
    if not candidates:
        return None

    target = normalise(name)
    if not target:
        return None

    # Same name once formatting is ignored ("Trans-Amadi" and "trans amadi"): that is an exact match.
    if target in candidates:
        row = candidates[target]
        return GeoResult(
            latitude=row.centroid_lat,
            longitude=row.centroid_lng,
            source="gazetteer_exact",
            gazetteer_id=str(row.id),
            display_name=row.community_name,
            lga=row.lga,
            ward=row.ward,
        )

    match = process.extractOne(target, list(candidates.keys()), scorer=fuzz.token_sort_ratio)
    if not match or match[1] < FUZZY_THRESHOLD:
        return None

    row = candidates[match[0]]
    log.info("Fuzzy gazetteer: '%s' -> '%s' (score %.0f)", name, row.community_name, match[1])
    return GeoResult(
        latitude=row.centroid_lat,
        longitude=row.centroid_lng,
        source="gazetteer_fuzzy",
        gazetteer_id=str(row.id),
        display_name=row.community_name,
        lga=row.lga,
        ward=row.ward,
    )


# ── Nominatim ────────────────────────────────────────────────────────────────

_last_nominatim_call: float = 0.0
_nominatim_cache: dict[str, Optional[GeoResult]] = {}


def _nominatim(location_text: str) -> Optional[GeoResult]:
    global _last_nominatim_call

    cache_key = normalise(location_text)
    if cache_key in _nominatim_cache:
        return _nominatim_cache[cache_key]

    # Enforce 1 req/s per Nominatim usage policy
    elapsed = time.time() - _last_nominatim_call
    if elapsed < 1.0:
        time.sleep(1.0 - elapsed)

    params = {
        "q": f"{location_text}, Rivers State, Nigeria",
        "format": "json",
        "limit": 1,
        "viewbox": RIVERS_STATE_VIEWBOX,
        "bounded": 0,       # allow results outside viewbox if nothing found inside
        "countrycodes": "ng",
    }

    try:
        r = httpx.get(NOMINATIM_URL, params=params, headers=NOMINATIM_HEADERS, timeout=10)
        _last_nominatim_call = time.time()
        r.raise_for_status()
        data = r.json()
    except Exception as exc:
        # Not cached: a network error says nothing about whether the place exists.
        log.warning("Nominatim error for '%s': %s", location_text, exc)
        return None

    result: Optional[GeoResult] = None
    if not data:
        log.info("Nominatim: no result for '%s'", location_text)
    else:
        hit = data[0]
        lat, lng = float(hit["lat"]), float(hit["lon"])
        min_lat, max_lat, min_lng, max_lng = RIVERS_STATE_BOUNDS
        if min_lat <= lat <= max_lat and min_lng <= lng <= max_lng:
            result = GeoResult(latitude=lat, longitude=lng, source="nominatim",
                               display_name=hit.get("display_name"))
        else:
            log.info("Nominatim: result outside Rivers State bounds for '%s'", location_text)

    _nominatim_cache[cache_key] = result
    return result

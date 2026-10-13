"""
Imports real water points for Rivers State from the Water Point Data Exchange (WPDx).

WPDx is a public dataset of boreholes, wells and springs with their working status, published on
the Humanitarian Data Exchange (licence CC BY-SA). For Rivers State the records come from a
2015 federal survey plus a 2018-2020 GRID3 update, so every row carries its survey date and the
website says so. Nothing here is live data.

    python -m app.importers.wpdx                 download the latest file and import
    python -m app.importers.wpdx --file x.csv    import a file already on disk
    python -m app.importers.wpdx --dry-run       read and count, change nothing

Running it again is safe: each point is keyed by its WPDx id, so it updates instead of duplicating.
"""

import argparse
import csv
import io
import json
import logging
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Iterator

from sqlalchemy import text

logger = logging.getLogger(__name__)

HDX_SEARCH = "https://data.humdata.org/api/3/action/package_search?rows=5&q="
HDX_QUERY = "Water Point Data Exchange NGA"
USER_AGENT = "WasteChainMapper/1.0 (water point import)"
STATE = "rivers"

# Rough box around Rivers State. A coordinate outside it is a data-entry error, not a place.
LAT_RANGE = (4.0, 6.1)
LNG_RANGE = (4.8, 7.8)

SOURCE_LABELS = {
    "borehole/tubewell": "Borehole",
    "protected spring": "Protected spring",
    "unprotected spring": "Unprotected spring",
    "protected well": "Protected well",
    "unprotected well": "Unprotected well",
    "undefined well": "Well",
    "rainwater harvesting": "Rainwater harvesting",
    "packaged water": "Packaged water",
    "piped water": "Piped water",
    "surface water": "Surface water",
}


@dataclass(frozen=True)
class WaterPoint:
    ref: str
    name: str
    latitude: float
    longitude: float
    lga: str | None
    is_active: bool
    condition: str
    technology: str | None
    population_served: int | None
    surveyed_at: datetime | None
    data_source: str
    description: str


def _condition(status: str, available: str) -> tuple[str, bool]:
    """Plain words for the status, and whether the point should still be shown as in service."""
    s = status.strip().lower()
    if s.startswith("abandoned"):
        return "Abandoned", False
    if s.startswith("non-functional") or available.strip().lower() == "no":
        return "Not working", True
    if s.startswith("functional"):
        return "Working", True
    return "Unknown", True


def _number(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _date(value: str) -> datetime | None:
    try:
        return datetime.strptime((value or "").strip()[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_row(row: dict) -> WaterPoint | None:
    """One WPDx row to a WaterPoint, or None if it is not a usable Rivers State point."""
    if (row.get("clean_adm1") or "").strip().lower() != STATE:
        return None
    ref = (row.get("wpdx_id") or "").strip()
    lat, lng = _number(row.get("lat_deg", "")), _number(row.get("lon_deg", ""))
    if not ref or lat is None or lng is None:
        return None
    if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LNG_RANGE[0] <= lng <= LNG_RANGE[1]):
        return None

    kind = SOURCE_LABELS.get((row.get("water_source_clean") or "").strip().lower(), "Water point")
    lga = (row.get("clean_adm2") or "").strip() or None
    condition, active = _condition(row.get("status_clean", ""), row.get("status_id", ""))
    tech = (row.get("water_tech_clean") or "").strip() or None
    pop = _number(row.get("local_population", ""))
    installed = (row.get("install_year") or "").strip()
    dataset = (row.get("dataset_title") or "").strip()

    bits = [f"{kind}, {condition.lower()} when surveyed"]
    if tech:
        bits.append(f"technology: {tech}")
    if installed:
        bits.append(f"installed {installed}")
    if pop:
        bits.append(f"about {int(pop):,} people live within 1 km")

    return WaterPoint(
        ref=ref,
        name=f"{kind}, {lga}" if lga else kind,
        latitude=lat,
        longitude=lng,
        lga=lga,
        is_active=active,
        condition=condition,
        technology=tech,
        population_served=int(pop) if pop is not None else None,
        surveyed_at=_date(row.get("report_date", "")),
        data_source=f"WPDx: {dataset}" if dataset else "WPDx",
        description="; ".join(bits),
    )


def parse_csv(stream: Iterable[str]) -> Iterator[WaterPoint]:
    csv.field_size_limit(10**8)
    for row in csv.DictReader(stream):
        # The second line of an HDX file holds machine tags (#geo+lat ...), not data.
        if (row.get("lat_deg") or "").startswith("#"):
            continue
        point = parse_row(row)
        if point:
            yield point


def download() -> str:
    """Fetch the Nigeria CSV from HDX. Returns the text."""
    def get(url: str) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.read()

    found = json.loads(get(HDX_SEARCH + urllib.parse.quote(HDX_QUERY)))["result"]["results"]
    package = next((p for p in found if "NGA" in p.get("title", "")), None)
    resource = next((r for r in (package or {}).get("resources", []) if r.get("format") == "CSV"), None)
    if not resource:
        raise RuntimeError("Could not find the Nigeria water point file on HDX.")
    logger.info("Downloading %s (%s)", package["title"], package.get("license_title"))
    return get(resource["download_url"]).decode("utf-8-sig")


_UPSERT = text("""
    INSERT INTO water_sources (
        name, source_type, location, latitude, longitude, lga, is_active, description,
        source_ref, data_source, surveyed_at, condition, technology, population_served
    ) VALUES (
        :name, 'EXTRACTION',
        ST_SetSRID(ST_MakePoint(CAST(:lng AS double precision), CAST(:lat AS double precision)), 4326)::geography,
        CAST(:lat AS double precision), CAST(:lng AS double precision), :lga, :is_active, :description,
        :ref, :data_source, :surveyed_at, :condition, :technology, :population_served
    )
    ON CONFLICT (source_ref) DO UPDATE SET
        name = EXCLUDED.name, location = EXCLUDED.location, latitude = EXCLUDED.latitude,
        longitude = EXCLUDED.longitude, lga = EXCLUDED.lga, is_active = EXCLUDED.is_active,
        description = EXCLUDED.description, data_source = EXCLUDED.data_source,
        surveyed_at = EXCLUDED.surveyed_at, condition = EXCLUDED.condition,
        technology = EXCLUDED.technology, population_served = EXCLUDED.population_served,
        updated_at = NOW()
""")


def store(db, points: Iterable[WaterPoint]) -> int:
    n = 0
    for p in points:
        db.execute(_UPSERT, {
            "name": p.name, "lat": p.latitude, "lng": p.longitude, "lga": p.lga,
            "is_active": p.is_active, "description": p.description, "ref": p.ref,
            "data_source": p.data_source, "surveyed_at": p.surveyed_at,
            "condition": p.condition, "technology": p.technology,
            "population_served": p.population_served,
        })
        n += 1
    db.commit()
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import Rivers State water points from WPDx")
    ap.add_argument("--file", help="a WPDx CSV already on disk")
    ap.add_argument("--dry-run", action="store_true", help="count only, write nothing")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)

    if args.file:
        with open(args.file, encoding="utf-8-sig", newline="") as f:
            points = list(parse_csv(f))
    else:
        points = list(parse_csv(io.StringIO(download(), newline="")))

    by_condition: dict[str, int] = {}
    for p in points:
        by_condition[p.condition] = by_condition.get(p.condition, 0) + 1
    logger.info("Found %d Rivers State water points: %s", len(points), by_condition)
    if args.dry_run:
        return 0

    from app.database import SessionLocal
    db = SessionLocal()
    try:
        logger.info("Stored %d water points", store(db, points))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

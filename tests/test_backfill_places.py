from types import SimpleNamespace

import pytest

from app.geocoding.resolver import GeoResult, normalise
from app.jobs import backfill_places, runner

STORY = (
    "Refuse takes over Woji and Choba in Port Harcourt\n\n"
    "Heaps of refuse have blocked the road at Woji and Choba, residents of Rivers State said. "
    "The dump has been growing for weeks and waste now covers the drains."
)
OFF_REGION = "Refuse takes over a town in Kano\n\nHeaps of refuse have blocked the road in Kano."
PLACES = {normalise(n): n for n in ("Woji", "Choba", "Port Harcourt")}


class SavedReportsDB:
    def __init__(self, rows, existing_site=None):
        self.rows = rows
        self.existing_site = existing_site
        self.statements = []
        self.commits = 0

    def execute(self, clause, params=None):
        sql = str(clause)
        self.statements.append((sql, params or {}))
        row = None
        if "RETURNING id" in sql:
            row = ("new-id",)
        elif "SELECT id FROM dump_sites" in sql and self.existing_site:
            row = (self.existing_site,)
        rows = self.rows if "FROM reports" in sql and sql.lstrip().startswith("SELECT") else []
        return SimpleNamespace(fetchone=lambda: row, fetchall=lambda: rows, rowcount=1)

    def commit(self):
        self.commits += 1

    def close(self):
        pass

    def ran(self, fragment):
        return [p for s, p in self.statements if fragment in s]


def saved(raw_text=STORY, linked=None, removed=()):
    return SimpleNamespace(id="report-1", raw_text=raw_text, published_at=None, linked_site_id=linked, removed_places=list(removed))


@pytest.fixture
def backfill(monkeypatch):
    def run(rows, apply=True, existing_site=None):
        db = SavedReportsDB(rows, existing_site)
        geo = lambda name, db, state=None: GeoResult(4.9, 7.1, "gazetteer_exact", display_name=name, lga="Obio-Akpor", ward="Unknown")
        monkeypatch.setattr(backfill_places, "SessionLocal", lambda: db)
        monkeypatch.setattr(backfill_places, "place_index", lambda db, state=None: PLACES)
        monkeypatch.setattr(backfill_places, "resolve_in_gazetteer", geo)
        monkeypatch.setattr(runner, "resolve_in_gazetteer", geo)
        backfill_places.main(apply)
        return db
    return run


def test_the_preview_changes_nothing(backfill, capsys):
    db = backfill([saved()], apply=False)
    assert not db.ran("INSERT INTO dump_sites") and not db.ran("UPDATE") and db.commits == 0
    assert "Woji, Choba" in capsys.readouterr().out


def test_each_place_gets_a_pin(backfill):
    db = backfill([saved(linked="site-9")])
    assert [p["name"] for p in db.ran("INSERT INTO dump_sites")] == ["Woji", "Choba"]


def test_a_report_with_a_site_keeps_it(backfill):
    db = backfill([saved(linked="site-9")])
    assert not db.ran("UPDATE reports")


def test_a_report_with_no_site_links_to_its_first_place(backfill):
    db = backfill([saved()])
    assert len(db.ran("UPDATE reports SET linked_site_id")) == 1
    assert db.ran("SET extracted_location_text")[0]["place"] == "Woji"


def test_running_it_again_joins_the_pins_already_there(backfill):
    db = backfill([saved(linked="site-9")], existing_site="site-9")
    assert not db.ran("INSERT INTO dump_sites")
    assert len(db.ran("array_append(source_report_ids")) == 2


def test_a_story_about_somewhere_else_is_left_alone(backfill):
    db = backfill([saved(OFF_REGION)])
    assert not db.ran("INSERT INTO dump_sites")


def test_rejected_reports_are_not_read(backfill):
    db = backfill([])
    assert "verification_status <> 'REJECTED'" in db.statements[0][0]


def test_a_place_a_reviewer_removed_stays_off_the_story(backfill):
    db = backfill([saved(linked="site-9", removed=["Choba"])])
    assert [p["name"] for p in db.ran("INSERT INTO dump_sites")] == ["Woji"]

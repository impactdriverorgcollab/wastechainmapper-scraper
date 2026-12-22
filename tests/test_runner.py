from types import SimpleNamespace

import pytest

from app.geocoding.resolver import GeoResult
from app.jobs import runner
from app.jobs.runner import RunStats, compute_confidence
from app.scrapers.news import ScrapedArticle


def test_confidence_weights():
    assert compute_confidence(0.8, "gazetteer_exact") == 0.8
    assert compute_confidence(0.8, "gazetteer_fuzzy") == 0.68
    assert compute_confidence(0.8, "nominatim") == 0.56
    assert compute_confidence(0.8, None) == 0.4


def test_confidence_penalties_stack_and_stay_in_range():
    assert compute_confidence(0.8, "nominatim", full_text=False) == pytest.approx(0.476, abs=0.001)
    assert compute_confidence(0.8, "gazetteer_exact", primary_place=False) == 0.64
    assert compute_confidence(5, "gazetteer_exact") == 1.0


class RecordingDB:
    """
    Records every statement. Inserts that end in RETURNING id give back an id, and the "is there
    already a site here" lookup finds `existing_site` (None means there is none).
    """

    def __init__(self, existing_site=None):
        self.statements = []
        self.existing_site = existing_site

    def execute(self, clause, params=None):
        sql = str(clause)
        self.statements.append((sql, params or {}))
        row = None
        if "RETURNING id" in sql:
            row = ("new-id",)
        elif "SELECT id FROM dump_sites" in sql and self.existing_site:
            row = (self.existing_site,)
        return SimpleNamespace(fetchone=lambda: row, fetchall=lambda: [], rowcount=1)

    def tables(self):
        out = []
        for sql, _ in self.statements:
            if "INSERT INTO reports" in sql:
                out.append("reports")
            if "INSERT INTO waste_flows" in sql:
                out.append("waste_flows")
        return out

    def ran(self, fragment):
        return [p for s, p in self.statements if fragment in s]


def extraction(**over):
    base = {"is_dumping_related": False, "is_collection_event": False, "location_mentions": [],
            "primary_location": "Woji", "waste_type": "plastic", "severity": "high", "urgency": "soon",
            "estimated_tonnage": 12.0, "confidence": 0.8, "summary": "Summary"}
    base.update(over)
    return base


ARTICLE = ScrapedArticle("Refuse in Woji", "https://example.com/a", "s",
                         "Refuse has piled up in Woji, Port Harcourt.", None, "test")
GEO = GeoResult(4.81, 7.04, "gazetteer_exact", display_name="Woji", lga="Obio-Akpor", ward="Woji")


def run(monkeypatch, ex, geo=GEO, existing_site=None):
    monkeypatch.setattr(runner, "_extract", lambda db, article: ex)
    monkeypatch.setattr(runner, "resolve_any", lambda cands, db, **kw: (geo, cands[0]) if geo and cands else (None, None))
    db, stats = RecordingDB(existing_site=existing_site), RunStats()
    outcome = runner._process_article(db, ARTICLE, stats)
    return db, stats, outcome


def test_clean_up_article_creates_a_flow_and_no_report(monkeypatch):
    # Regression: the old runner dropped any article where is_dumping_related was false,
    # so clean-up articles never reached the waste-flow branch.
    db, stats, outcome = run(monkeypatch, extraction(is_collection_event=True))
    assert db.tables() == ["waste_flows"] and outcome == "flow"
    flow_params = next(p for s, p in db.statements if "INSERT INTO waste_flows" in s)
    assert flow_params["lga"] == "Obio-Akpor" and flow_params["ward"] == "Woji"


def test_dumping_article_creates_a_report(monkeypatch):
    db, stats, outcome = run(monkeypatch, extraction(is_dumping_related=True))
    assert db.tables() == ["reports"] and outcome == "report"
    params = next(p for s, p in db.statements if "INSERT INTO reports" in s)
    assert params["geocode_status"] == "RESOLVED_GAZETTEER" and params["confidence"] == 0.8


def test_cleanup_of_a_dump_creates_both(monkeypatch):
    db, _, outcome = run(monkeypatch, extraction(is_dumping_related=True, is_collection_event=True))
    assert db.tables() == ["waste_flows", "reports"] and outcome == "flow+report"


def test_irrelevant_article_writes_nothing_but_is_remembered(monkeypatch):
    db, stats, outcome = run(monkeypatch, extraction())
    assert db.tables() == [] and outcome == "not_relevant" and stats.not_relevant == 1


def test_downloaded_story_about_another_place_skips_the_model(monkeypatch):
    def fail(db, article):
        raise AssertionError("the model should not be called for an off-region story")

    monkeypatch.setattr(runner, "_extract", fail)
    article = ScrapedArticle("Garbage truck drives into river in Bristol", "https://example.com/x", "s",
                             "A garbage truck in Bristol rolled into the river on Tuesday.", None, "test")
    stats = RunStats()
    assert runner._process_article(RecordingDB(), article, stats) == "off_region"
    assert stats.not_relevant == 1


def test_headline_only_items_still_go_to_the_model(monkeypatch):
    seen = []
    monkeypatch.setattr(runner, "_extract", lambda db, article: seen.append(article.title) or extraction())
    monkeypatch.setattr(runner, "resolve_any", lambda cands, db, **kw: (None, None))
    article = ScrapedArticle("Waste story", "https://example.com/y", "s", "Waste story", None, "test",
                             full_text_fetched=False)
    runner._process_article(RecordingDB(), article, RunStats())
    assert seen


def test_model_failure_is_not_remembered(monkeypatch):
    db, stats, outcome = run(monkeypatch, None)
    assert outcome is None and stats.extraction_failed == 1 and db.tables() == []


def test_unlocated_dump_is_saved_as_unresolved(monkeypatch):
    db, _, _ = run(monkeypatch, extraction(is_dumping_related=True, primary_location=None), geo=None)
    params = next(p for s, p in db.statements if "INSERT INTO reports" in s)
    assert params["geocode_status"] == "UNRESOLVED" and params["lat"] is None
    assert params["confidence"] == 0.4


def test_a_story_with_no_community_counts_towards_the_area_it_names(monkeypatch):
    article = ScrapedArticle("Heaps of refuse in Port Harcourt", "https://example.com/b", "s",
                             "Heaps of refuse have blocked drains in Port Harcourt.", None, "test")
    monkeypatch.setattr(runner, "_extract", lambda db, a: extraction(is_dumping_related=True, primary_location=None))
    monkeypatch.setattr(runner, "resolve_any", lambda cands, db, **kw: (None, None))
    db, stats = RecordingDB(), RunStats()
    runner._process_article(db, article, stats)
    rows = db.ran("INSERT INTO area_mentions")
    assert [r["lga"] for r in rows] == ["RI-port-harcourt"] and rows[0]["url"] == "https://example.com/b"
    assert stats.area_mentions == 1 and not db.ran("INSERT INTO dump_sites")


def test_a_story_with_a_pin_is_not_counted_again_by_area(monkeypatch):
    db, stats, _ = run(monkeypatch, extraction(is_dumping_related=True))
    assert stats.created_sites == 1 and stats.area_mentions == 0 and not db.ran("INSERT INTO area_mentions")


def test_collection_without_a_place_creates_no_flow(monkeypatch):
    db, _, outcome = run(monkeypatch, extraction(is_collection_event=True, primary_location=None), geo=None)
    assert db.tables() == [] and outcome == "collection_without_location"


# ── Unconfirmed sites ─────────────────────────────────────────────────────────

def test_a_located_dumping_story_goes_on_the_map_as_an_unconfirmed_site(monkeypatch):
    db, stats, _ = run(monkeypatch, extraction(is_dumping_related=True))
    site = db.ran("INSERT INTO dump_sites")
    assert len(site) == 1
    assert "'LOW'" in next(s for s, _ in db.statements if "INSERT INTO dump_sites" in s)   # tier: unconfirmed
    assert site[0]["name"] == "Woji" and site[0]["lga"] == "Obio-Akpor"
    assert site[0]["ward"] == "Woji"
    assert db.ran("UPDATE reports SET linked_site_id")                                      # the report points at it
    assert stats.created_sites == 1 and stats.linked_sites == 0


def test_an_unknown_ward_is_not_shown_as_a_ward(monkeypatch):
    geo = GeoResult(4.81, 7.04, "gazetteer_exact", display_name="Woji", lga="Obio-Akpor", ward="Unknown")
    db, _, _ = run(monkeypatch, extraction(is_dumping_related=True), geo=geo)
    assert db.ran("INSERT INTO dump_sites")[0]["ward"] is None


def test_a_second_story_about_the_same_place_joins_the_existing_site(monkeypatch):
    db, stats, _ = run(monkeypatch, extraction(is_dumping_related=True), existing_site="site-1")
    assert not db.ran("INSERT INTO dump_sites")
    assert db.ran("array_append(source_report_ids")
    assert db.ran("UPDATE reports SET linked_site_id")[0]["sid"] == "site-1"
    assert stats.created_sites == 0 and stats.linked_sites == 1


def test_a_live_search_guess_is_never_put_on_the_map_automatically(monkeypatch):
    # OpenStreetMap search can land on the wrong place. A person decides in the review queue.
    guess = GeoResult(4.81, 7.04, "nominatim", display_name="Somewhere")
    db, stats, _ = run(monkeypatch, extraction(is_dumping_related=True), geo=guess)
    assert db.tables() == ["reports"] and not db.ran("INSERT INTO dump_sites")
    assert stats.created_sites == 0


def test_an_unlocated_story_makes_no_site(monkeypatch):
    db, _, _ = run(monkeypatch, extraction(is_dumping_related=True, primary_location=None), geo=None)
    assert not db.ran("INSERT INTO dump_sites")


def test_a_low_confidence_story_waits_for_review(monkeypatch):
    db, _, _ = run(monkeypatch, extraction(is_dumping_related=True, confidence=0.2))
    assert db.tables() == ["reports"] and not db.ran("INSERT INTO dump_sites")


def test_a_cleanup_alone_does_not_create_a_dump_site(monkeypatch):
    db, _, _ = run(monkeypatch, extraction(is_collection_event=True))
    assert not db.ran("INSERT INTO dump_sites")


def test_publishing_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(runner.settings, "publish_unconfirmed_sites", False)
    db, _, _ = run(monkeypatch, extraction(is_dumping_related=True))
    assert db.tables() == ["reports"] and not db.ran("INSERT INTO dump_sites")


def several_places(monkeypatch, mentions, primary="Woji"):
    monkeypatch.setattr(runner, "resolve_in_gazetteer", lambda name, db, state=None: GeoResult(4.9, 7.1, "gazetteer_exact", display_name=name, lga="Obio-Akpor", ward="Unknown"))
    return run(monkeypatch, extraction(is_dumping_related=True, primary_location=primary, location_mentions=mentions))


def test_a_story_that_lists_several_places_gets_a_pin_for_each(monkeypatch):
    db, stats, _ = several_places(monkeypatch, ["Woji", "Choba", "Iwofe"])
    assert [p["name"] for p in db.ran("INSERT INTO dump_sites")] == ["Woji", "Choba", "Iwofe"]
    assert stats.created_sites == 3


def test_extra_pins_are_unconfirmed_and_the_report_keeps_its_main_link(monkeypatch):
    db, _, _ = several_places(monkeypatch, ["Woji", "Choba"])
    assert all("'LOW'" in s for s, _ in db.statements if "INSERT INTO dump_sites" in s)
    assert len(db.ran("UPDATE reports SET linked_site_id")) == 1


def test_a_whole_area_never_gets_a_pin(monkeypatch):
    db, _, _ = several_places(monkeypatch, ["Woji", "Port Harcourt", "Obio-Akpor"])
    assert [p["name"] for p in db.ran("INSERT INTO dump_sites")] == ["Woji"]


def test_a_place_outside_our_list_gets_no_pin(monkeypatch):
    monkeypatch.setattr(runner, "resolve_in_gazetteer", lambda name, db, state=None: None)
    db, _, _ = run(monkeypatch, extraction(is_dumping_related=True, location_mentions=["Woji", "Nowhere"]))
    assert [p["name"] for p in db.ran("INSERT INTO dump_sites")] == ["Woji"]


def test_extra_places_wait_when_the_main_place_is_not_good_enough_to_pin(monkeypatch):
    db, _, _ = several_places(monkeypatch, ["Woji", "Choba"])
    assert db.ran("INSERT INTO dump_sites")
    monkeypatch.setattr(runner.settings, "publish_unconfirmed_sites", False)
    db, _, _ = several_places(monkeypatch, ["Woji", "Choba"])
    assert not db.ran("INSERT INTO dump_sites")


def test_a_lagos_story_is_looked_up_in_lagos_only(monkeypatch):
    calls = []
    def fake(cands, db, **kw):
        calls.append(kw)
        return (GeoResult(6.6, 3.35, "gazetteer_exact", display_name=cands[0]), cands[0]) if kw.get("state") == "LA" else (None, None)
    monkeypatch.setattr(runner, "resolve_any", fake)
    article = ScrapedArticle("Refuse heaps at Mile 2, Lagos", "https://example.com/l", "s", "LAWMA has not cleared Mile 2.", None, "test")
    geo, matched, state = runner._locate(None, ["Mile 2"], runner._story_states(article))
    assert state == "LA" and matched == "Mile 2" and calls == [{"state": "LA"}]


def test_the_state_the_model_names_comes_first():
    article = ScrapedArticle("ABUJA - Refuse heaps in Kano market", "https://example.com/k", "s", "Traders in Kano complain.", None, "test")
    assert runner._story_states(article, {"state": "KN"})[0] == "KN"


def test_a_story_about_another_state_is_never_pinned_inside_a_focus_state(monkeypatch):
    seen = {}
    def fake(cands, db, **kw):
        seen.update(kw)
        return (None, None)
    monkeypatch.setattr(runner, "resolve_any", fake)
    geo, matched, state = runner._locate(None, ["Sabon Gari"], ["KN", "FC"])
    assert state == "KN" and "state" not in seen and seen["region"] is runner.NIGERIA


def test_a_headline_only_story_keeps_the_state_of_its_search():
    article = ScrapedArticle("Residents groan over refuse", "https://example.com/h", "s", "s", None, "google_news",
                             full_text_fetched=False, state="FC")
    assert runner._story_states(article) == ["FC"]


def test_an_unplaced_story_keeps_its_state_so_that_state_reviews_it(monkeypatch):
    db, _, _ = run(monkeypatch, extraction(is_dumping_related=True, primary_location=None), geo=None)
    params = next(p for s, p in db.statements if "INSERT INTO reports" in s)
    # ARTICLE is a Port Harcourt story.
    assert params["state_code"] == "RI"


def test_a_placed_story_leaves_the_state_to_its_position(monkeypatch):
    db, _, _ = run(monkeypatch, extraction(is_dumping_related=True))
    params = next(p for s, p in db.statements if "INSERT INTO reports" in s)
    assert params["state_code"] is None

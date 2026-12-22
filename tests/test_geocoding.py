from types import SimpleNamespace

from app.geocoding import resolver
from app.geocoding.resolver import normalise


class FakeDB:
    """Returns the same gazetteer rows for any query, like a tiny in-memory table."""

    def __init__(self, rows):
        self.rows = rows

    def execute(self, *_args, **_kwargs):
        return SimpleNamespace(fetchall=lambda: self.rows, fetchone=lambda: self.rows[0] if self.rows else None)


def row(name, lga="Obio-Akpor", ward="Ward", aliases=()):
    return SimpleNamespace(id="id-" + name, community_name=name, ward=ward, lga=lga,
                           centroid_lat=4.8, centroid_lng=7.0, aliases=list(aliases))


def test_normalise():
    assert normalise("Trans-Amadi") == normalise("trans amadi")
    assert normalise("The Rumuokoro Community") == "rumuokoro"


def test_formatting_differences_are_an_exact_match():
    db = FakeDB([row("Trans Amadi"), row("Diobu")])
    got = resolver._gazetteer_fuzzy("Trans-Amadi", db, None)
    assert got and got.display_name == "Trans Amadi" and got.source == "gazetteer_exact"


def test_extra_filler_words_are_ignored():
    db = FakeDB([row("Rumuokoro")])
    got = resolver._gazetteer_fuzzy("The Rumuokoro Community", db, None)
    assert got and got.display_name == "Rumuokoro" and got.source == "gazetteer_exact"


def test_fuzzy_does_not_pin_neighbouring_communities_together():
    db = FakeDB([row("Rumuola"), row("Rumuigbo")])
    assert resolver._gazetteer_fuzzy("Rumuokoro", db, None) is None


def test_one_letter_differences_are_different_places():
    # Real names from the OpenStreetMap gazetteer. Each pair is two separate villages, and an
    # earlier, looser threshold pinned a report about Rumuola on Rumuofa, kilometres away.
    db = FakeDB([row("Rumuofa", aliases=["Umuola"]), row("Rumuodumaya"), row("Rumuigbo")])
    assert resolver._gazetteer_fuzzy("Rumuola", db, None) is None
    assert resolver._gazetteer_fuzzy("Rumuodomaya", db, None) is None
    assert resolver._gazetteer_fuzzy("Rumuigbi", db, None) is None


def test_fuzzy_uses_aliases():
    db = FakeDB([row("Choba", aliases=["UNIPORT Road"])])
    assert resolver._gazetteer_fuzzy("uniport road", db, None).display_name == "Choba"


def test_result_carries_lga_and_ward():
    # Regression: the runner read geo.lga with hasattr(), which was always False, so every
    # waste flow was stored with no LGA and the LGA benchmark page listed everything as Unknown.
    db = FakeDB([row("Woji", lga="Obio-Akpor", ward="Woji")])
    got = resolver._gazetteer_exact("Woji", db, None)
    assert (got.lga, got.ward) == ("Obio-Akpor", "Woji")


def test_gazetteer_beats_nominatim(monkeypatch):
    def fail(name, region=None):
        raise AssertionError("Nominatim should not be called when the gazetteer matches")

    monkeypatch.setattr(resolver, "_nominatim", fail)
    db = FakeDB([row("Woji")])
    result, matched = resolver.resolve_any(["Woji"], db)
    assert result.source == "gazetteer_exact" and matched == "Woji"


def test_nominatim_is_tried_only_after_every_gazetteer_candidate(monkeypatch):
    calls = []
    monkeypatch.setattr(resolver, "_gazetteer_exact", lambda name, db, lga, scope=None: None)
    monkeypatch.setattr(resolver, "_gazetteer_fuzzy",
                        lambda name, db, lga, scope=None: SimpleNamespace(source="gazetteer_fuzzy") if name == "Second" else None)
    monkeypatch.setattr(resolver, "_nominatim", lambda name, region=None: calls.append(name))
    result, matched = resolver.resolve_any(["First", "Second"], None)
    assert matched == "Second" and calls == []


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_live_search_keeps_results_inside_the_chosen_region(monkeypatch):
    # Kano is a real place, but not one the Rivers State news collector should pin.
    sent = []

    def fake_get(url, params, headers, timeout):
        sent.append(params)
        return FakeResponse([{"lat": "12.0022", "lon": "8.5920", "display_name": "Kano"}])

    monkeypatch.setattr(resolver.httpx, "get", fake_get)
    monkeypatch.setattr(resolver, "_last_nominatim_call", 0.0)
    resolver._nominatim_cache.clear()

    assert resolver._nominatim("Sabon Gari") is None
    assert sent[-1]["q"] == "Sabon Gari, Rivers State, Nigeria"

    got = resolver._nominatim("Sabon Gari", resolver.NIGERIA)
    assert got and (got.latitude, got.longitude) == (12.0022, 8.592)
    assert sent[-1]["q"] == "Sabon Gari, Nigeria"


def test_live_search_refuses_places_outside_nigeria(monkeypatch):
    monkeypatch.setattr(resolver.httpx, "get",
                        lambda url, params, headers, timeout: FakeResponse([{"lat": "6.37", "lon": "2.39"}]))  # Cotonou
    monkeypatch.setattr(resolver, "_last_nominatim_call", 0.0)
    resolver._nominatim_cache.clear()
    assert resolver._nominatim("Cotonou", resolver.NIGERIA) is None

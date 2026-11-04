from app.geocoding.resolver import normalise
from app.jobs.references import _abstract, notices_from_rss, research_from_openalex

INDEX = {normalise(n): n for n in ("Woji", "Eleme", "Port Harcourt")}


def work(title, abstract_words=None, **over):
    inverted = {w: [i] for i, w in enumerate(abstract_words or [])}
    base = {"title": title, "doi": "https://doi.org/10.1/x", "publication_date": "2021-05-03", "abstract_inverted_index": inverted,
            "authorships": [{"author": {"display_name": "A. Okafor"}}], "primary_location": {"source": {"display_name": "J. Env."}}}
    base.update(over)
    return base


def test_the_abstract_is_put_back_in_order():
    assert _abstract({"waste": [1], "Solid": [0], "Port": [2]}) == "Solid waste Port"


def test_a_study_about_rivers_state_is_kept_with_its_places():
    out = research_from_openalex({"results": [work("Solid waste dumpsites in Woji, Port Harcourt")]}, INDEX)
    assert len(out) == 1 and out[0]["kind"] == "research" and "Woji" in out[0]["places"]
    assert out[0]["published_on"].year == 2021 and out[0]["authors"] == "A. Okafor"


def test_a_study_about_somewhere_else_is_left_out():
    assert research_from_openalex({"results": [work("Municipal waste in Lagos and Kano")]}, INDEX) == []


def test_a_study_with_no_link_is_left_out():
    assert research_from_openalex({"results": [work("Waste in Port Harcourt", doi=None, primary_location=None, id=None)]}, INDEX) == []


RSS = """<rss><channel>
<item><title>Rivers State invites bids for refuse collection contract in Port Harcourt</title><link>https://example.com/a</link>
<description>The Ministry of Environment published a tender notice.</description><pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Heaps of refuse block road in Woji</title><link>https://example.com/b</link>
<description>Residents of Port Harcourt complain.</description><pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Lagos invites bids for waste contract</title><link>https://example.com/c</link>
<description>A tender in Lagos.</description><pubDate>Mon, 02 Nov 2026 10:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_only_official_announcements_about_rivers_waste_are_kept():
    out = notices_from_rss(RSS)
    assert [n["url"] for n in out] == ["https://example.com/a"]
    assert out[0]["kind"] == "notice"

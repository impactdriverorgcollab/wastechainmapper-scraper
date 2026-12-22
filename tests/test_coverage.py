"""Wider coverage: searches by community, whole articles from feeds, and stories counted by area."""

from app.nlp import rules
from app.scrapers import news


def test_place_searches_cover_every_place_in_short_queries():
    searches = news.place_searches()
    assert all(s.count(" OR ") <= 3 + news.PLACES_PER_SEARCH - 1 for s in searches)
    joined = " ".join(searches)
    for place in news.SEARCH_PLACES:
        assert f'"{place}"' in joined


def test_a_feed_with_the_whole_article_needs_no_download(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError("the article page must not be downloaded")

    monkeypatch.setattr(news, "_fetch_article_text", refuse)
    c = news.Candidate("Refuse in Woji", "https://example.ng/a", "short", None, "example.ng", content="Refuse heaps. " * 60)
    article = news._to_article(c)
    assert article.full_text_fetched
    assert article.full_text.startswith("Refuse heaps.")


def test_a_short_feed_summary_still_downloads_the_page(monkeypatch):
    monkeypatch.setattr(news, "_fetch_article_text", lambda url: "the page text")
    c = news.Candidate("Refuse in Woji", "https://example.ng/a", "short", None, "example.ng", content="Only a teaser.")
    assert news._to_article(c).full_text == "the page text"


def test_parse_rss_reads_the_whole_article_when_the_feed_has_it():
    xml = """<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
      <title>T</title><link>https://a</link><description>D</description>
      <content:encoded><![CDATA[<p>The whole story</p>]]></content:encoded>
    </item></channel></rss>"""
    assert "The whole story" in news._parse_rss(xml)[0]["content"]


def test_general_feeds_judge_the_whole_article(monkeypatch):
    xml = """<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
      <title>Residents cry out</title><link>https://a</link><description>Short</description>
      <content:encoded><![CDATA[<p>Heaps of refuse have blocked the drains in Port Harcourt, Rivers State.</p>]]></content:encoded>
    </item></channel></rss>"""
    monkeypatch.setattr(news, "_fetch_text", lambda *_a, **_k: xml)
    assert len(news._general_feed_candidates("https://feed", "example.ng")) == 1


def test_areas_are_found_and_named_the_official_way():
    assert rules.find_areas("Refuse heaps in Port Harcourt", "") == ["RI-port-harcourt"]
    assert rules.find_areas("Dump in Obio/Akpor", "") == ["RI-obio-akpor"]
    assert rules.find_areas("Refuse at Omumma", "") == ["RI-omuma"]
    assert rules.find_areas("Refuse heaps", "Residents of Emuoha and Eleme complained.") == ["RI-emohua", "RI-eleme"]


def test_a_street_named_after_an_area_is_not_that_area():
    assert rules.find_areas("Refuse blocks Ikwerre Road", "") == []
    assert rules.find_areas("Refuse blocks Ikwerre Road in Port Harcourt", "") == ["RI-port-harcourt"]


def test_tai_needs_to_be_clearly_the_lga():
    assert rules.find_areas("Mr Tai spoke about refuse", "") == []
    assert rules.find_areas("Refuse dump in Tai LGA", "") == ["RI-tai"]


def test_the_state_alone_is_no_area():
    assert rules.find_areas("Refuse heaps across Rivers State", "") == []


def test_a_story_is_counted_against_three_areas_at_most():
    text = "Port Harcourt, Obio-Akpor, Eleme, Oyigbo and Etche"
    assert len(rules.find_areas(text, "")) == rules.MAX_AREAS_PER_STORY


def test_lagos_and_fct_areas_are_found_by_code():
    assert rules.find_areas("Refuse heaps in Alimosho", "") == ["LA-alimosho"]
    assert rules.find_areas("Dumpsite fire in Bwari", "Residents of AMAC also complained.") == ["FC-bwari", "FC-municipal-area-council"]
    # Ojo is also a surname, so it needs "LGA" after it.
    assert rules.find_areas("Mr Ojo spoke about refuse", "") == []


def test_areas_stay_in_the_states_given():
    assert rules.find_areas("Refuse in Surulere and Port Harcourt", "", ["LA"]) == ["LA-surulere"]

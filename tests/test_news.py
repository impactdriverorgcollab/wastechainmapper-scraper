import base64
from datetime import datetime, timedelta, timezone

from app.regions import mentions_state, states_mentioned
from app.scrapers import news

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Refuse heap blocks road in Rumuokoro - The Tide</title><link>https://example.com/a</link>
<description>&lt;a href="x"&gt;Residents groan&lt;/a&gt;</description><pubDate>{recent}</pubDate></item>
<item><title>Senator defects to rival party</title><link>https://example.com/b</link><description>politics</description></item>
<item><title>Refuse heap blocks road in Rumuokoro - Vanguard</title><link>https://example.com/c</link>
<description>same story, other outlet</description><pubDate>{recent}</pubDate></item>
<item><title>Old waste story in Port Harcourt</title><link>https://example.com/d</link>
<description>old</description><pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate></item>
</channel></rss>"""


def _rss():
    recent = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    return RSS.format(recent=recent)


def test_parse_rss_reads_items_and_dates():
    items = news._parse_rss(_rss())
    assert [i["link"] for i in items] == [
        "https://example.com/a", "https://example.com/b", "https://example.com/c", "https://example.com/d",
    ]
    assert items[0]["published_at"].tzinfo is not None
    assert items[1]["published_at"] is None


def test_parse_rss_survives_garbage():
    assert news._parse_rss("<not xml") == []


def test_waste_term_required():
    assert not news.is_relevant("Senator defects to rival party", "politics", require_location=False)
    assert news.is_relevant("Refuse heap in Rumuokoro", "", require_location=False)


def test_political_dumping_is_rejected_by_the_precise_filter():
    # Only a refuse material tied to dumping counts. A politician who "dumps" a party does not.
    assert not news.is_relevant("Senator dumps party", "politics", require_location=False)
    assert not news.is_relevant("Senator dumps party in Port Harcourt", "", require_location=True)
    assert news.is_relevant("Residents dump refuse on the roadside", "", require_location=False)


def test_google_results_only_need_a_refuse_word_because_google_already_matched_the_body():
    assert news.is_relevant("Residents groan over refuse in Rumuokoro", "", require_location=False)
    assert not news.is_relevant("Governor commissions new school", "education", require_location=False)


def test_general_feeds_also_need_a_rivers_place():
    # Before: "collection" or "rivers state" alone passed, so national feeds flooded the model.
    assert not news.is_relevant("Lagos waste collection contract signed", "", require_location=True)
    assert news.is_relevant("Waste piles up in Port Harcourt", "", require_location=True)


def test_region_matching():
    rivers = lambda text: mentions_state(text, "RI")
    assert rivers("Rivers waste management agency begins profiling")
    assert rivers("Flooding hits Obio/Akpor communities")
    assert rivers("Refuse piles up near Rumuokoro junction")
    # Seen in live results: other places that share a word with the region name.
    assert not news.mentions_region("Refuse dump collapses on building in Cross River")
    assert not news.mentions_region("Cross Rivers State begins clean-up in Calabar")
    assert not news.mentions_region("Garbage truck drives into river in Bristol")
    assert not news.mentions_region("Michigan announces $89 million for Detroit river cleanup")
    # Seen in live results: Lagos stories that use the ordinary word are Lagos stories, not Rivers ones.
    assert states_mentioned("Lagos warns of flooding as waste fills drains, canals and rivers across the city") == ["LA"]
    assert rivers("RIVERS: residents protest refuse heaps")
    # Names shared with places elsewhere.
    assert states_mentioned("From Ikeja to Ogba, Lagos traders report refuse piling up") == ["LA"]
    assert not news.mentions_region("Tai Solarin University students clear refuse")
    assert rivers("Refuse in Ogba/Egbema/Ndoni market")
    assert rivers("Dump in Tai LGA")
    # Seen in live results: a British article whose topic tags at the foot of the page include "Rivers".
    assert not news.mentions_region("Thames Water, I refuse to pay the sewage charge. " + "x " * 200 + "Utilities Rivers Pollution comment")


def test_lagos_and_the_fct_are_recognised():
    assert states_mentioned("LAWMA clears refuse heaps at Oshodi") == ["LA"]
    assert states_mentioned("Residents of Kubwa decry heaps of refuse") == ["FC"]
    assert states_mentioned("AEPB shuts illegal dumpsite in Lugbe, Abuja") == ["FC"]
    # Names that also mean something else do not place a story on their own.
    assert not news.mentions_region("Mr Ojo said the refuse was cleared")
    assert not news.mentions_region("Maryland residents complain about trash")
    # The state named most comes first.
    assert states_mentioned("ABUJA - Refuse heaps in Lekki and Ajah worry Lagos residents")[0] == "LA"


def test_every_search_belongs_to_one_state():
    for query, state in news.KEYWORDS + news._place_searches_by_state():
        assert state in ("RI", "LA", "FC")
    lagos = [q for q, st in news._place_searches_by_state() if st == "LA"]
    assert any('"Lekki"' in q for q in lagos) and not any('"Woji"' in q for q in lagos)


def test_tax_collection_is_not_waste():
    assert not news.is_relevant("Rivers State tax collection improves", "", require_location=False)


def test_is_recent():
    now = datetime.now(timezone.utc)
    assert news.is_recent(now - timedelta(days=3), 45)
    assert not news.is_recent(now - timedelta(days=90), 45)
    assert news.is_recent(None, 45)


def test_title_key_matches_syndicated_headlines():
    a = news._title_key("Refuse heap blocks road in Rumuokoro - The Tide")
    b = news._title_key("Refuse heap blocks road in Rumuokoro - Vanguard")
    assert a == b


def test_collect_candidates_filters_and_dedupes(monkeypatch):
    feed = _rss()
    monkeypatch.setattr(news, "_fetch_text", lambda url, timeout=20: feed)
    monkeypatch.setattr(news, "KEYWORDS", [("illegal dumping Rivers State", "RI")])
    monkeypatch.setattr(news, "_place_searches_by_state", lambda: [])
    monkeypatch.setattr(news, "GENERAL_FEEDS", ())
    got = news.collect_candidates()
    # The political item has no waste term, the 2024 item is too old, the syndicated copy is dropped.
    assert [c.feed_url for c in got] == ["https://example.com/a"]
    assert "Residents groan" in got[0].description and "<a" not in got[0].description


def test_legacy_google_token_decodes_embedded_url():
    token = base64.urlsafe_b64encode(b"\x08\x13\x22\x20https://example.com/story\xd2\x01\x00").decode().rstrip("=")
    assert news._legacy_decode(token) == "https://example.com/story"


def test_new_style_token_is_not_decoded_locally():
    token = base64.urlsafe_b64encode(b"\x08\x13\x22\xaa\x01AU_yqLNdrokVIjzPEiRHGBNLCubV").decode()
    assert news._legacy_decode(token) is None


def test_google_link_is_never_downloaded_as_the_article(monkeypatch):
    # Regression: the old code downloaded Google's redirect page and fed its markup to the model.
    fetched = []
    monkeypatch.setattr(news, "resolve_google_news_url", lambda link: None)
    monkeypatch.setattr(news, "_fetch_article_text", lambda url: fetched.append(url) or "")
    cand = news.Candidate("Title", "https://news.google.com/rss/articles/CBMi123", "Summary text",
                          None, "google_news")
    article = news._to_article(cand)
    assert fetched == []
    assert article.full_text == "Summary text"
    assert article.full_text_fetched is False


def test_decoded_google_link_downloads_the_publisher_page(monkeypatch):
    monkeypatch.setattr(news, "resolve_google_news_url", lambda link: "https://publisher.example/story")
    monkeypatch.setattr(news, "_fetch_article_text", lambda url: "Full story text " * 20)
    cand = news.Candidate("Title", "https://news.google.com/rss/articles/CBMi123", "Summary", None, "google_news")
    article = news._to_article(cand)
    assert article.url == "https://publisher.example/story"
    assert article.feed_url.startswith("https://news.google.com/")
    assert article.full_text_fetched is True

"""
News scrapers using RSS feeds, which avoids the 403 blocks that direct search-page scraping gets.

Sources:
  - Google News RSS  (keyword searches, plus searches for named communities and LGAs)
  - General feeds    (newspapers, TV stations' websites and an environment site, filtered by waste
                      and Rivers State terms)

Many feeds carry the whole article. When one does, the article page is not downloaded at all, which
avoids the publishers that refuse automated visitors.

The work is split in two so the caller can skip already-processed articles before any
article page is downloaded:

    candidates = collect_candidates()          # feed items only, cheap
    candidates = [c for c in candidates if not already_seen(c.feed_url)]
    articles   = fetch_articles(candidates)    # downloads and cleans the article pages
"""

import base64
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import quote, urlparse

import httpx
from bs4 import BeautifulSoup

from app.config import settings
from app.waste_terms import is_waste_story, mentions_material

log = logging.getLogger(__name__)

# Google News searches. Each one names a specific kind of event (dumping, a refuse heap, an
# evacuation) together with a place, because a broad word such as "waste" or "pollution" brings
# back gas flaring, oil spills, floods and stories from other countries. Quotes and OR work in
# Google News search.
KEYWORDS = [
    '"illegal dumping" "Port Harcourt"',
    '"illegal dumping" "Rivers State"',
    '"refuse" "Port Harcourt" heap OR dump OR uncollected',
    '"dumpsite" "Rivers State"',
    '"refuse dump" "Obio/Akpor"',
    'RIWAMA refuse evacuation',
    '"heaps of refuse" OR "heaps of garbage" OR "mountain of refuse" Rivers',
    '"uncollected refuse" OR "uncollected garbage" Port Harcourt',
    '"refuse" Eleme OR Oyigbo OR Ikwerre OR Etche OR Okrika dump',
    '"waste evacuation" OR "refuse evacuation" Rivers',
    '"Rivers State Waste Management Agency"',
    'RIWAMA dumpsite OR refuse OR waste',
    '"blocked drains" OR "blocked drainage" "Port Harcourt"',
    'flood refuse drains "Port Harcourt"',
    '"Port Harcourt" residents refuse stench',
]

# Places news stories actually name, searched in small groups. A search for a community finds the
# local story that a search for "Port Harcourt" misses. Each group stays short: Google News drops
# results when a query grows long.
SEARCH_PLACES = (
    "Rumuola", "Rumuokoro", "Rumuokwuta", "Rumuigbo", "Rumuodara", "Rumuibekwe",
    "Rumuomasi", "Rumuogba", "Rumueme", "Rukpokwu", "Rumuolumeni", "Rumuodomaya",
    "Diobu", "Mile 1", "Mile 2", "Mile 3", "Mile 4", "Borokiri", "D-Line",
    "Trans Amadi", "Woji", "Elelenwo", "Eliozu", "Elekahia", "Oroworukwo",
    "Choba", "Aluu", "Alakahia", "Ozuoba", "Iwofe", "Nkpolu",
    "Oyigbo", "Eleme", "Onne", "Ogbogoro", "Igwuruta", "Abuloma",
    "Okrika", "Bori", "Ahoada", "Omoku", "Buguma", "Bonny",
    "Opobo", "Isiokpo", "Omagwa", "Etche", "Degema", "Abonnema",
)
PLACES_PER_SEARCH = 6


def place_searches() -> list[str]:
    """One search per small group of places, for example: refuse OR dumpsite ("Woji" OR "Choba")."""
    groups = [SEARCH_PLACES[i:i + PLACES_PER_SEARCH] for i in range(0, len(SEARCH_PLACES), PLACES_PER_SEARCH)]
    return ['refuse OR dumpsite OR garbage OR "blocked drain" (' + " OR ".join(f'"{p}"' for p in g) + ")" for g in groups]


ITEMS_PER_KEYWORD = 30
ITEMS_PER_GENERAL_FEED = 50

# What counts as a waste story is defined once, with precise phrases, in app/waste_terms.py:
# refuse being dumped, piling up, blocking drains, or being cleared. The bare words "waste",
# "pollution", "flood" or "oil spill" are not enough on their own.

# National feeds carry stories from all over Nigeria, so they must also mention the region.
# Google News searches already contain the place in the query and skip this check.
# Names shared with places elsewhere stay out: Ogba is also a district of Lagos, and Tai is a surname
# and part of a university name in Ogun State. They count only in the full forms below.
LOCATION_TERMS = (
    "rivers state", "port harcourt", "niger delta", "obio", "akpor", "eleme", "ikwerre", "emohua",
    "ahoada", "ogba/egbema", "ogba egbema", "ogba-egbema", "onelga", "egbema", "ndoni", "khana", "gokana", "etche", "okrika", "degema",
    "asari-toru", "abua", "odual", "andoni", "opobo", "bonny", "akuku", "oyigbo", "omuma",
    "tai lga", "tai local government", "ogu/bolo", "ogoni", "riwama", "rumuokoro", "diobu", "trans amadi", "trans-amadi",
)

# Publishers' own RSS feeds, which they offer for this kind of use. Guardian, The Nation and
# Independent refuse automated readers even on their feeds, so they are not listed. National feeds
# only hold the latest items, so they catch stories as they appear rather than looking back.
GENERAL_FEEDS = (
    ("https://www.vanguardngr.com/feed/", "vanguardngr.com"),
    ("https://punchng.com/feed/", "punchng.com"),
    ("https://www.thetidenewsonline.com/feed/", "thetidenewsonline.com"),   # the Rivers State paper
    ("https://www.nigerdeltatoday.com/feed/", "nigerdeltatoday.com"),
    ("https://www.environewsnigeria.com/feed/", "environewsnigeria.com"),
    ("https://www.environewsnigeria.com/?s=rivers&feed=rss2", "environewsnigeria.com"),
    ("https://www.environewsnigeria.com/?s=port+harcourt&feed=rss2", "environewsnigeria.com"),
    ("https://www.arise.tv/feed/", "arise.tv"),
    ("https://www.channelstv.com/feed/", "channelstv.com"),
    ("https://www.tvcnews.tv/feed/", "tvcnews.tv"),
    ("https://www.ripplesnigeria.com/feed/", "ripplesnigeria.com"),
    ("https://dailypost.ng/feed/", "dailypost.ng"),
    ("https://thesun.ng/feed/", "thesun.ng"),
    ("https://tribuneonlineng.com/feed/", "tribuneonlineng.com"),
    ("https://www.premiumtimesng.com/feed/", "premiumtimesng.com"),
    ("https://www.blueprint.ng/feed/", "blueprint.ng"),
    ("https://saharareporters.com/rss.xml", "saharareporters.com"),
    ("https://businessday.ng/feed/", "businessday.ng"),
)

# Some feeds are slow to answer, and the Rivers paper is one of them.
FEED_TIMEOUT_SECONDS = 30
# A feed's text counts as the whole article only if it is at least this long.
MIN_FEED_ARTICLE_CHARS = 400
CONTENT_ENCODED = "{http://purl.org/rss/1.0/modules/content/}encoded"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; WasteChainMapperBot/0.2; "
        "+https://github.com/impactdriverorgcollab/wastechainmapper-scraper)"
    )
}

FETCH_WORKERS = 6
GOOGLE_NEWS_HOST = "news.google.com"


@dataclass
class Candidate:
    """A feed item that passed the cheap filters but whose page has not been downloaded."""
    title: str
    feed_url: str
    description: str
    published_at: Optional[datetime]
    source: str
    content: str = ""              # the whole article, when the feed carries it


@dataclass
class ScrapedArticle:
    title: str
    url: str                       # publisher URL when known, otherwise the feed URL
    summary: str
    full_text: str
    published_at: Optional[datetime]
    source: str
    feed_url: str = ""             # the URL as it appeared in the feed (used for de-duplication)
    full_text_fetched: bool = True  # False when only the headline and summary are available

    def __post_init__(self):
        if not self.feed_url:
            self.feed_url = self.url


# ── Helpers ───────────────────────────────────────────────────────────────────

def _fetch_text(url: str, timeout: int = 20) -> Optional[str]:
    try:
        r = httpx.get(url, headers=HEADERS, timeout=timeout, follow_redirects=True)
        r.raise_for_status()
        return r.text
    except Exception as exc:
        log.warning("fetch failed %s: %s", url, exc)
        return None


def _parse_rss(xml_text: str) -> list[dict]:
    """Return list of {title, link, description, content, published_at} dicts from an RSS 2.0 feed."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        log.warning("RSS parse error: %s", exc)
        return []

    items = []
    for item in root.iter("item"):
        def _t(tag: str) -> str:
            el = item.find(tag)
            return el.text.strip() if el is not None and el.text else ""

        published_at = None
        pub_raw = _t("pubDate")
        if pub_raw:
            try:
                published_at = parsedate_to_datetime(pub_raw)
                if published_at.tzinfo is None:
                    published_at = published_at.replace(tzinfo=timezone.utc)
            except Exception:
                pass

        items.append({
            "title": _t("title"),
            "link": _t("link"),
            "description": _t("description"),
            "content": _t(CONTENT_ENCODED),
            "published_at": published_at,
        })
    return items


def _plain(html: str) -> str:
    # Plain text such as "Waste.pdf" looks like a file name to the parser and triggers a warning.
    if "<" not in (html or ""):
        return (html or "").strip()
    return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)


_REGION_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(t.strip()) for t in LOCATION_TERMS) + r")\b"
)
_CROSS_RIVER_RE = re.compile(r"\bcross[ -]rivers?\b", re.IGNORECASE)
# The state on its own is only ever written with a capital, and the ordinary word is not: a Lagos story
# about "drains, canals and rivers" is not about Rivers State. Even with a capital it only counts at the
# start, where the headline is. Further down it is too often something else: the Guardian's "Rivers" topic
# tag at the foot of a British article, or a sentence that opens with the word.
_RIVERS_WORD_RE = re.compile(r"\b(?:Rivers|RIVERS)\b")
HEADLINE_CHARS = 160


def mentions_region(text: str) -> bool:
    """True if the text names Rivers State, Port Harcourt, a Rivers LGA or similar. 'Cross River' does not count."""
    cleaned = _CROSS_RIVER_RE.sub(" ", text)
    return bool(_REGION_RE.search(cleaned.lower()) or _RIVERS_WORD_RE.search(cleaned[:HEADLINE_CHARS]))


def is_relevant(title: str, description: str, require_location: bool) -> bool:
    """
    Is this feed item worth downloading?

    require_location=True is for the national feeds, which carry the whole country and no search
    filter, so the item must show a precise dumping or refuse-collection story AND name the region.

    require_location=False is for Google News searches. Google has already matched our precise
    phrases against the whole article, but the feed only gives a headline and snippet, so demanding
    the phrase there would drop real stories. They only need to mention a refuse material. The
    strict rules then judge the full article after it is downloaded.
    """
    combined = f"{title} {description}"
    if require_location:
        return is_waste_story(combined) and mentions_region(combined)
    return is_waste_story(combined) or mentions_material(combined)


def is_recent(published_at: Optional[datetime], max_age_days: Optional[int] = None) -> bool:
    """Items with no date are kept. The model decides, and the report carries no date."""
    if published_at is None:
        return True
    limit = max_age_days if max_age_days is not None else settings.max_article_age_days
    return published_at >= datetime.now(timezone.utc) - timedelta(days=limit)


def _title_key(title: str) -> str:
    """Normalised headline for spotting one story syndicated by several outlets."""
    base = re.sub(r"\s+-\s+[^-]{2,40}$", "", title)  # drop Google's " - Outlet name" suffix
    return re.sub(r"[^a-z0-9]+", " ", base.lower()).strip()


# ── Google News link decoding ─────────────────────────────────────────────────
# Google News RSS links point to a Google page that redirects with JavaScript, so
# downloading them returns Google's page and never the story. The page carries a
# signature that Google's own endpoint exchanges for the publisher URL.

_gnews_cache: dict[str, Optional[str]] = {}
_gnews_lock = threading.Lock()
# Google stops answering when these requests come quickly, and then every link in a run fails. So they
# go one at a time with a pause, and a "too many requests" answer waits and tries again.
_gnews_slots = threading.BoundedSemaphore(1)
GNEWS_PAUSE_SECONDS = 1.5
GNEWS_RETRIES = 3
GNEWS_BACKOFF_SECONDS = 20
_GNEWS_ID = re.compile(r"/(?:rss/)?articles/([^?/]+)")


def _legacy_decode(article_id: str) -> Optional[str]:
    """Older Google News tokens embed the URL in base64. Newer ones (AU_yqL...) do not."""
    try:
        padded = article_id + "=" * (-len(article_id) % 4)
        raw = base64.urlsafe_b64decode(padded)
    except Exception:
        return None
    match = re.search(rb"https?://[^\x00-\x20\x7f-\xff\"<>]+", raw)
    return match.group(0).decode() if match else None


def _gnews_request(url: str, data: Optional[bytes] = None, content_type: Optional[str] = None) -> str:
    """
    Plain urllib on purpose. Google answers httpx with its cookie-consent page (so the page
    holds no signature) but serves Python's standard urllib the real page. The Cookie header
    helps in regions where the consent page is shown to everyone.
    """
    headers = {"User-Agent": HEADERS["User-Agent"], "Cookie": "CONSENT=YES+cb; SOCS=CAI"}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, data=data, headers=headers)
    with _gnews_slots:
        for attempt in range(GNEWS_RETRIES):
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    body = resp.read().decode("utf-8", "replace")
                time.sleep(GNEWS_PAUSE_SECONDS)
                return body
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == GNEWS_RETRIES - 1:
                    raise
                log.warning("Google News asked us to slow down, waiting %ds", GNEWS_BACKOFF_SECONDS * (attempt + 1))
                time.sleep(GNEWS_BACKOFF_SECONDS * (attempt + 1))
    raise RuntimeError("unreachable")


def resolve_google_news_url(link: str) -> Optional[str]:
    """Return the publisher URL behind a Google News link, or None if it cannot be decoded."""
    m = _GNEWS_ID.search(urlparse(link).path)
    if not m:
        return None
    article_id = m.group(1)

    with _gnews_lock:
        if article_id in _gnews_cache:
            return _gnews_cache[article_id]

    result = _legacy_decode(article_id)
    if not result:
        try:
            page = _gnews_request(f"https://{GOOGLE_NEWS_HOST}/rss/articles/{article_id}")
            ts = re.search(r'data-n-a-ts="([^"]+)"', page)
            sg = re.search(r'data-n-a-sg="([^"]+)"', page)
            if ts and sg:
                inner = json.dumps([
                    "garturlreq",
                    [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None, 0, 1],
                     "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
                    article_id, int(ts.group(1)), sg.group(1),
                ])
                body = "f.req=" + quote(json.dumps([[["Fbv4je", inner, None, "generic"]]]))
                reply = _gnews_request(
                    f"https://{GOOGLE_NEWS_HOST}/_/DotsSplashUi/data/batchexecute",
                    data=body.encode(),
                    content_type="application/x-www-form-urlencoded;charset=UTF-8",
                )
                data = json.loads(reply.split("\n\n")[1])
                url = json.loads(data[0][2])[1]
                if isinstance(url, str) and url.startswith("http"):
                    result = url
            else:
                log.info("Google News page had no signature (consent page or changed markup)")
        except Exception as exc:
            log.warning("Could not decode Google News link: %s", exc)

    if result:
        with _gnews_lock:
            _gnews_cache[article_id] = result
    return result


# ── Article download ──────────────────────────────────────────────────────────

_CONTENT_SELECTORS = ["article", ".entry-content", ".post-content", ".article-body", "main"]


def _fetch_article_text(url: str) -> str:
    raw = _fetch_text(url, timeout=15)
    if not raw:
        return ""
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "aside", "form", "noscript"]):
        tag.decompose()
    for selector in _CONTENT_SELECTORS:
        el = soup.select_one(selector)
        if el:
            text = el.get_text(separator=" ", strip=True)
            if len(text) > 200:
                return text[:6000]
    return soup.get_text(separator=" ", strip=True)[:3000]


def _to_article(c: Candidate) -> ScrapedArticle:
    url = c.feed_url
    full = ""

    if len(c.content) >= MIN_FEED_ARTICLE_CHARS:
        full = c.content[:6000]             # the feed already gave us the article
    elif urlparse(c.feed_url).hostname == GOOGLE_NEWS_HOST:
        real = resolve_google_news_url(c.feed_url)
        if real:
            url = real
            full = _fetch_article_text(real)
        # No fallback download of the Google page itself: it only holds Google's own markup.
    else:
        full = _fetch_article_text(c.feed_url)

    return ScrapedArticle(
        title=c.title,
        url=url,
        summary=c.description[:400],
        full_text=full or c.description,
        published_at=c.published_at,
        source=c.source,
        feed_url=c.feed_url,
        full_text_fetched=bool(full),
    )


# ── Collection ────────────────────────────────────────────────────────────────

def _google_news_candidates(keyword: str) -> list[Candidate]:
    url = f"https://news.google.com/rss/search?q={quote(keyword)}&hl=en-NG&gl=NG&ceid=NG:en"
    raw = _fetch_text(url, timeout=FEED_TIMEOUT_SECONDS)
    if not raw:
        return []

    out: list[Candidate] = []
    for item in _parse_rss(raw)[:ITEMS_PER_KEYWORD]:
        description = _plain(item["description"])
        # The place is already in the search query, so only the waste terms are required.
        if is_relevant(item["title"], description, require_location=False) and is_recent(item["published_at"]):
            out.append(Candidate(item["title"], item["link"], description, item["published_at"], "google_news"))
    log.info("Google News RSS: %d candidates for '%s'", len(out), keyword)
    return out


def _general_feed_candidates(feed_url: str, source: str) -> list[Candidate]:
    raw = _fetch_text(feed_url, timeout=FEED_TIMEOUT_SECONDS)
    if not raw:
        return []

    out: list[Candidate] = []
    for item in _parse_rss(raw)[:ITEMS_PER_GENERAL_FEED]:
        description = _plain(item["description"])
        content = _plain(item["content"])
        # With the whole article to hand, judge the whole article, not just the headline.
        if is_relevant(item["title"], f"{description} {content}", require_location=True) and is_recent(item["published_at"]):
            out.append(Candidate(item["title"], item["link"], description, item["published_at"], source, content))
    log.info("%s RSS: %d candidates", source, len(out))
    return out


def collect_candidates() -> list[Candidate]:
    """Read every feed and return de-duplicated candidates. Downloads no article pages."""
    found: list[Candidate] = []
    for keyword in [*KEYWORDS, *place_searches()]:
        found.extend(_google_news_candidates(keyword))
    for feed_url, source in GENERAL_FEEDS:
        found.extend(_general_feed_candidates(feed_url, source))

    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    unique: list[Candidate] = []
    for c in found:
        key = _title_key(c.title)
        if not c.feed_url or c.feed_url in seen_urls or (key and key in seen_titles):
            continue
        seen_urls.add(c.feed_url)
        if key:
            seen_titles.add(key)
        unique.append(c)

    log.info("News scrape: %d unique candidates from %d feed items", len(unique), len(found))
    return unique


def fetch_articles(candidates: list[Candidate]) -> list[ScrapedArticle]:
    """Download and clean the article pages, several at a time."""
    if not candidates:
        return []
    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as pool:
        articles = list(pool.map(_to_article, candidates))

    # Two feed links can decode to the same publisher URL.
    seen: set[str] = set()
    unique: list[ScrapedArticle] = []
    for a in articles:
        if a.url in seen:
            continue
        seen.add(a.url)
        unique.append(a)

    full = sum(1 for a in unique if a.full_text_fetched)
    undecoded = sum(1 for a in unique if urlparse(a.url).hostname == GOOGLE_NEWS_HOST)
    log.info(
        "Fetched %d articles (%d with full text, %d headline only, of which %d links could not be decoded)",
        len(unique), full, len(unique) - full, undecoded,
    )
    return unique


def run_all_news_scrapers() -> list[ScrapedArticle]:
    """Convenience wrapper: collect and fetch everything, with no skip list."""
    return fetch_articles(collect_candidates())

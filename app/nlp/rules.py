"""
Rule-based extraction: the same answer shape as the Claude extractor, with no language model.

It reads an article with the precise patterns in app/waste_terms.py, finds the place by looking for
names from the gazetteer in the text, and fills in waste type, severity, urgency and tonnage from
keywords. Nothing here costs money, runs offline, and gives the same answer every time.

What it cannot do that a language model can: understand a story that never uses the usual words,
or tell which of two places is the one the story is really about. So it is deliberately cautious:

  - A story only counts if it is about the region AND names a refuse material tied to a dumping or
    collecting phrase. A story about somewhere else, or about "waste of time", is dropped.
  - Confidence stops at 0.75, below what a clear, well-located story could earn from a model, and
    every result still goes to a person to review before it reaches the map.

Switch to Claude with EXTRACTOR=claude once the account has credit.
"""

import re
from typing import Optional

from app import waste_terms as wt
from app.geocoding.resolver import normalise
from app.nlp.extractor import ExtractionResult
from app.scrapers.news import mentions_region

MAX_CONFIDENCE = 0.75

# Names of whole areas. A story naming only these is located coarsely, so a specific community
# in the same story is always preferred.
_COARSE = {
    normalise(n) for n in (
        "Port Harcourt", "Rivers State", "Rivers", "Niger Delta", "Obio-Akpor", "Obio Akpor", "Eleme", "Ikwerre",
        "Emohua", "Etche", "Gokana", "Khana", "Okrika", "Oyigbo", "Bonny", "Degema", "Andoni", "Tai", "Omuma",
        "Ahoada East", "Ahoada West", "Abua/Odual", "Akuku-Toru", "Asari-Toru", "Ogba/Egbema/Ndoni", "Ogu/Bolo",
        "Opobo/Nkoro",
    )
}
_MIN_NAME_LENGTH = 4


def find_places(title: str, body: str, place_index: dict[str, str]) -> list[str]:
    """
    Gazetteer places named in the text, best first: specific before coarse, the headline before the
    body, earlier before later. `place_index` maps a normalised name or alias to its official name.
    """
    title_n = f" {normalise(title)} "
    body_n = f" {normalise(body)} "
    found: dict[str, tuple[int, int, int, str]] = {}  # official name -> sort key

    for key, official in place_index.items():
        if len(key) < _MIN_NAME_LENGTH:
            continue
        needle = f" {key} "
        in_title = needle in title_n
        pos = body_n.find(needle)
        if not in_title and pos < 0:
            continue
        rank = (
            1 if key in _COARSE else 0,                 # specific places first
            0 if in_title else 1,                       # headline mentions first
            pos if pos >= 0 else 0,                     # then whichever is mentioned first
            -len(key),                                  # then the longer, more specific name
        )
        if official not in found or rank < found[official][:4]:
            found[official] = (*rank, official)

    # A story that only says "Port Harcourt" or names a whole LGA cannot be pinned to a site. The pin
    # would land on the middle of the city, which looks precise and is not. Such stories are kept
    # without a location, so they are saved but never reach the review queue or the map.
    return [name for *_, name in sorted(found.values()) if normalise(name) not in _COARSE]


def _sentence_with(text: str, patterns: list[str]) -> Optional[str]:
    """The first sentence containing one of the evidence phrases, for the summary."""
    if not patterns:
        return None
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        low = sentence.lower()
        if any(p.lower() in low for p in patterns):
            return sentence.strip()[:300]
    return None


def extract(
    title: str,
    body: str,
    place_index: dict[str, str],
    full_text: bool = True,
    assume_region: bool = False,
) -> ExtractionResult:
    """
    assume_region skips the "is this about Rivers State" check. Use it for sources that are already
    local, such as a citizen's message to a Rivers State reporting line.
    """
    text = f"{title}\n{body}"
    in_region = assume_region or mentions_region(text)

    dumping = wt.dumping_evidence(text) if in_region else []
    collection = wt.collection_evidence(text) if in_region else []
    places = find_places(title, body, place_index) if (dumping or collection) else []

    summary = _sentence_with(text, dumping or collection) or title[:300]

    if not dumping and not collection:
        return {
            "is_dumping_related": False, "is_collection_event": False, "location_mentions": [],
            "primary_location": None, "waste_type": "unknown", "severity": "unknown", "urgency": "unknown",
            "estimated_tonnage": None, "confidence": 0.0, "summary": title[:300],
        }

    primary = places[0] if places else None

    # Confidence is built up from independent signs, and capped.
    confidence = 0.35
    if dumping and len(dumping) >= 2:
        confidence += 0.10          # more than one kind of dumping phrase
    if any(re.search(r"illegal|dump[\s-]?site|heaps?\s+of|mountains?\s+of|uncollected", d, re.I) for d in dumping):
        confidence += 0.10          # an unmistakable phrase
    if primary:
        confidence += 0.15          # a named community
        if f" {normalise(primary)} " in f" {normalise(title)} ":
            confidence += 0.05      # and it is in the headline
    if wt.tonnage(text) is not None:
        confidence += 0.05
    if not full_text:
        confidence -= 0.10          # only the headline was available
    confidence = round(min(max(confidence, 0.0), MAX_CONFIDENCE), 2)

    return {
        "is_dumping_related": bool(dumping),
        "is_collection_event": bool(collection),
        "location_mentions": places[:5],
        "primary_location": primary,
        "waste_type": wt.waste_type(text),
        "severity": wt.severity(text) if dumping else "unknown",
        "urgency": wt.urgency(text) if dumping else "unknown",
        "estimated_tonnage": wt.tonnage(text),
        "confidence": confidence,
        "summary": summary,
    }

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
from app.regions import FOCUS_STATES
from app.scrapers.news import mentions_region

MAX_CONFIDENCE = 0.75

# Names of whole areas: each focus state, its capital and its LGAs (app/regions.py). A story naming
# only these is located coarsely, so a specific community in the same story is always preferred.
_COARSE = {normalise(n) for state in FOCUS_STATES for n in state.coarse}
_MIN_NAME_LENGTH = 4


def is_whole_area(name: str) -> bool:
    """True for a name that covers a whole LGA or the state, so it cannot be a pin."""
    return normalise(name) in _COARSE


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


def near_the_evidence(title: str, text: str, evidence: list[str], places: list[str], place_index: dict[str, str]) -> list[str]:
    """
    Keeps only places named in the headline, or in or beside a sentence about the waste. A place named
    elsewhere in the story, such as where a speaker is from, is not where the waste is, and a pin there
    would claim something the story does not.
    """
    sentences = re.split(r"(?<=[.!?])\s+", text)
    hits = {i for i, s in enumerate(sentences) if any(e.lower() in s.lower() for e in evidence)}
    nearby = {j for i in hits for j in (i - 1, i, i + 1) if 0 <= j < len(sentences)}
    window = " ".join([normalise(title), *(normalise(sentences[j]) for j in sorted(nearby))])
    window = f" {window} "

    def named(place: str) -> bool:
        return any(official == place and f" {key} " in window for key, official in place_index.items())

    return [p for p in places if named(p)]


# Each focus state's LGAs, and the ways the news writes them, mapped to the LGA code (RI-obio-akpor).
# normalise() has already turned "Obio/Akpor" and "Obio-Akpor" into the same text. Names that are also
# common words or surnames ("Tai", "Ojo") only count with "LGA" or "Local Government" after them.
_AREAS_BY_STATE = {state.code: {normalise(written): code for written, code in state.lgas} for state in FOCUS_STATES}
_AREAS = {key: code for areas in _AREAS_BY_STATE.values() for key, code in areas.items()}
MAX_AREAS_PER_STORY = 3


def find_areas(title: str, body: str, states: Optional[list[str]] = None) -> list[str]:
    """
    The LGA codes of the local government areas a story names, headline first. For a story with no
    community named, this is as exact as the place can honestly get, so it is counted against the area
    and gets no pin. "Ikwerre Road" is a street in Port Harcourt, not the Ikwerre area, so a name
    followed by a street word is skipped. With states, only those states' areas count.
    """
    text = f" {normalise(title)} . {normalise(body)} "
    areas = _AREAS if not states else {k: v for st in states if st in _AREAS_BY_STATE for k, v in _AREAS_BY_STATE[st].items()}
    found: list[tuple[int, str]] = []
    for key, lga in areas.items():
        for match in re.finditer(rf" {re.escape(key)}(?= )", text):
            following = text[match.end():].split(maxsplit=1)
            if following and following[0] in ("road", "street", "expressway", "junction", "roundabout", "bypass"):
                continue
            found.append((match.start(), lga))
            break
    ordered = list(dict.fromkeys(lga for _, lga in sorted(found)))
    return ordered[:MAX_AREAS_PER_STORY]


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
    assume_region skips the "is this about one of the focus states" check. Use it for sources that are
    already local, such as a citizen's message to the reporting line.
    """
    text = f"{title}\n{body}"
    in_region = assume_region or mentions_region(text)

    dumping = wt.dumping_evidence(text) if in_region else []
    collection = wt.collection_evidence(text) if in_region else []
    places = find_places(title, body, place_index) if (dumping or collection) else []
    places = near_the_evidence(title, text, dumping + collection, places, place_index)

    summary = _sentence_with(text, dumping or collection) or title[:300]

    if not dumping and not collection:
        return {
            "is_dumping_related": False, "is_collection_event": False, "location_mentions": [],
            "primary_location": None, "waste_type": "unknown", "severity": "unknown", "urgency": "unknown",
            "estimated_tonnage": None, "confidence": 0.0, "summary": title[:300], "state": None,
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
        "state": None,          # the runner decides the state from the places the story names
    }

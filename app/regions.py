"""
The states the news collector covers first: Rivers, Lagos and the FCT.

Each state has the words that place a story there, the Google News searches that find its stories,
the communities searched by name, its LGAs (for stories that name an area but no exact place),
and the box a live map search must stay inside. Adding a state means adding one entry to FOCUS_STATES.

Names shared with places elsewhere are left out or written in full: Ogba is a Lagos district and part
of a Rivers LGA, Mile 2 is in both Lagos and Port Harcourt, Ojo and Tai are also surnames, Karu and
Dutse are towns in other states, and Maryland is also an American state.
"""

import re
from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class Region:
    """Where a live search looks first, and the box a result must fall inside to be kept."""
    suffix: str                                   # added to the place name in the search
    viewbox: str                                  # min_lng,min_lat,max_lng,max_lat, a preference only
    bounds: tuple[float, float, float, float]     # min_lat, max_lat, min_lng, max_lng, enforced


# Anywhere in Nigeria. Used when nothing says which state a place is in.
NIGERIA = Region("Nigeria", "2.65,4.2,14.7,13.9", (4.2, 13.9, 2.65, 14.7))


@dataclass(frozen=True)
class FocusState:
    code: str                                     # the state's code in the platform (RI, LA, FC)
    name: str
    region: Region
    terms: tuple[str, ...]                        # lower-case words or phrases that place a story here
    keywords: tuple[str, ...]                     # Google News searches
    search_places: tuple[str, ...]                # communities searched by name, a few at a time
    # (as written, LGA code). Matched as whole words; a name followed by "road" or "street" is skipped.
    lgas: tuple[tuple[str, str], ...]
    # Names that cover the state or a whole LGA, so they can never be a pin.
    coarse: tuple[str, ...] = ()
    headline_word: Optional[re.Pattern] = None    # an extra capitalised word counted only in the headline
    excluded: Optional[re.Pattern] = None         # removed before matching
    feeds: tuple[tuple[str, str], ...] = field(default=())   # the state's own news feeds


RIVERS = FocusState(
    code="RI",
    name="Rivers State",
    region=Region("Rivers State, Nigeria", "6.5,4.2,7.9,5.5", (4.0, 6.0, 6.0, 8.5)),
    terms=(
        "rivers state", "port harcourt", "niger delta", "obio", "akpor", "eleme", "ikwerre", "emohua",
        "ahoada", "ogba/egbema", "ogba egbema", "ogba-egbema", "onelga", "egbema", "ndoni", "khana", "gokana", "etche",
        "okrika", "degema", "asari-toru", "abua", "odual", "andoni", "opobo", "bonny", "akuku", "oyigbo", "omuma",
        "tai lga", "tai local government", "ogu/bolo", "ogoni", "riwama", "rumuokoro", "diobu", "trans amadi", "trans-amadi",
    ),
    keywords=(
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
    ),
    search_places=(
        "Rumuola", "Rumuokoro", "Rumuokwuta", "Rumuigbo", "Rumuodara", "Rumuibekwe",
        "Rumuomasi", "Rumuogba", "Rumueme", "Rukpokwu", "Rumuolumeni", "Rumuodomaya",
        "Diobu", "Mile 1", "Mile 2", "Mile 3", "Mile 4", "Borokiri", "D-Line",
        "Trans Amadi", "Woji", "Elelenwo", "Eliozu", "Elekahia", "Oroworukwo",
        "Choba", "Aluu", "Alakahia", "Ozuoba", "Iwofe", "Nkpolu",
        "Oyigbo", "Eleme", "Onne", "Ogbogoro", "Igwuruta", "Abuloma",
        "Okrika", "Bori", "Ahoada", "Omoku", "Buguma", "Bonny",
        "Opobo", "Isiokpo", "Omagwa", "Etche", "Degema", "Abonnema",
    ),
    lgas=(
        ("Abua/Odual", "RI-abua-odual"), ("Ahoada East", "RI-ahoada-east"), ("Ahoada West", "RI-ahoada-west"),
        ("Akuku-Toru", "RI-akuku-toru"), ("Andoni", "RI-andoni"), ("Asari-Toru", "RI-asari-toru"), ("Bonny", "RI-bonny"),
        ("Degema", "RI-degema"), ("Eleme", "RI-eleme"), ("Emohua", "RI-emohua"), ("Emuoha", "RI-emohua"), ("Etche", "RI-etche"),
        ("Gokana", "RI-gokana"), ("Ikwerre", "RI-ikwerre"), ("Khana", "RI-khana"), ("Obio-Akpor", "RI-obio-akpor"),
        ("Obio Akpor", "RI-obio-akpor"), ("Ogba/Egbema/Ndoni", "RI-ogba-egbema-ndoni"), ("ONELGA", "RI-ogba-egbema-ndoni"),
        ("Ogu/Bolo", "RI-ogu-bolo"), ("Okrika", "RI-okrika"), ("Omuma", "RI-omuma"), ("Omumma", "RI-omuma"),
        ("Opobo/Nkoro", "RI-opobo-nkoro"), ("Oyigbo", "RI-oyigbo"), ("Port Harcourt", "RI-port-harcourt"),
        ("Portharcourt", "RI-port-harcourt"), ("Tai LGA", "RI-tai"), ("Tai Local Government", "RI-tai"),
    ),
    coarse=(
        "Port Harcourt", "Rivers State", "Rivers", "Niger Delta", "Obio-Akpor", "Obio Akpor", "Eleme", "Ikwerre",
        "Emohua", "Etche", "Gokana", "Khana", "Okrika", "Oyigbo", "Bonny", "Degema", "Andoni", "Tai", "Omuma",
        "Ahoada East", "Ahoada West", "Abua/Odual", "Akuku-Toru", "Asari-Toru", "Ogba/Egbema/Ndoni", "Ogu/Bolo",
        "Opobo/Nkoro",
    ),
    # The state on its own is only ever written with a capital, and the ordinary word is not: a Lagos story
    # about "drains, canals and rivers" is not about Rivers State. Even with a capital it only counts in the
    # headline. Further down it is too often something else, such as a "Rivers" topic tag on a British article.
    headline_word=re.compile(r"\b(?:Rivers|RIVERS)\b"),
    excluded=re.compile(r"\bcross[ -]rivers?\b", re.IGNORECASE),
    feeds=(
        ("https://www.thetidenewsonline.com/feed/", "thetidenewsonline.com"),   # the Rivers State paper
        ("https://www.nigerdeltatoday.com/feed/", "nigerdeltatoday.com"),
        ("https://www.environewsnigeria.com/?s=rivers&feed=rss2", "environewsnigeria.com"),
        ("https://www.environewsnigeria.com/?s=port+harcourt&feed=rss2", "environewsnigeria.com"),
    ),
)

LAGOS = FocusState(
    code="LA",
    name="Lagos State",
    region=Region("Lagos State, Nigeria", "2.69,6.36,4.37,6.71", (6.3, 6.75, 2.65, 4.4)),
    terms=(
        "lagos", "lawma", "lasepa", "ikeja", "lekki", "ikoyi", "victoria island", "yaba", "surulere", "ikorodu",
        "badagry", "alimosho", "agege", "oshodi", "isolo", "mushin", "apapa", "ajah", "festac", "amuwo odofin",
        "amuwo-odofin", "ojota", "olusosun", "ketu", "mile 12", "oworonshoki", "ebute metta", "ebute-metta",
        "idumota", "obalende", "gbagada", "ogudu", "ikotun", "igando", "egbeda", "iyana ipaja", "ajegunle", "makoko",
        "ijora", "eti-osa", "eti osa", "ibeju-lekki", "ibeju lekki", "ifako", "kosofe", "shomolu", "somolu", "bariga",
        "ojo lga", "ojo local government", "ajeromi", "abule egba", "sangotedo", "ojuelegba", "magodo", "ikosi",
    ),
    keywords=(
        '"illegal dumping" Lagos',
        '"refuse" Lagos heap OR dump OR uncollected',
        '"dumpsite" Lagos',
        'LAWMA refuse OR dumpsite OR waste',
        '"Lagos Waste Management Authority"',
        '"heaps of refuse" OR "heaps of garbage" OR "mountain of refuse" Lagos',
        '"uncollected refuse" OR "uncollected garbage" Lagos',
        '"blocked drains" OR "blocked drainage" Lagos',
        '"canal" refuse OR garbage Lagos residents',
        'Olusosun OR "Epe dumpsite" OR Solous landfill',
        'LASEPA refuse OR dumping OR waste',
    ),
    search_places=(
        "Ikeja", "Lekki", "Ajah", "Yaba", "Surulere", "Ikorodu", "Alimosho", "Agege", "Oshodi", "Mushin",
        "Apapa", "Ajegunle", "Makoko", "Ojota", "Ketu", "Mile 12", "Oworonshoki", "Ebute Metta", "Idumota",
        "Obalende", "Gbagada", "Ikotun", "Igando", "Egbeda", "Iyana Ipaja", "Festac", "Amuwo Odofin", "Badagry",
        "Epe", "Ikoyi", "Bariga", "Ojuelegba", "Ijora", "Abule Egba", "Sangotedo", "Ibeju-Lekki",
    ),
    lgas=(
        ("Agege", "LA-agege"), ("Ajeromi-Ifelodun", "LA-ajeromi-ifelodun"), ("Ajeromi/Ifelodun", "LA-ajeromi-ifelodun"),
        ("Alimosho", "LA-alimosho"), ("Amuwo-Odofin", "LA-amuwo-odofin"), ("Amuwo Odofin", "LA-amuwo-odofin"),
        ("Apapa", "LA-apapa"), ("Badagry", "LA-badagry"), ("Epe", "LA-epe"), ("Eti-Osa", "LA-eti-osa"),
        ("Eti Osa", "LA-eti-osa"), ("Ibeju-Lekki", "LA-ibeju-lekki"), ("Ibeju Lekki", "LA-ibeju-lekki"),
        ("Ifako-Ijaiye", "LA-ifako-ijaye"), ("Ifako-Ijaye", "LA-ifako-ijaye"), ("Ifako/Ijaye", "LA-ifako-ijaye"),
        ("Ikeja", "LA-ikeja"), ("Ikorodu", "LA-ikorodu"), ("Kosofe", "LA-kosofe"), ("Lagos Island", "LA-lagos-island"),
        ("Lagos Mainland", "LA-lagos-mainland"), ("Mushin", "LA-mushin"), ("Ojo LGA", "LA-ojo"),
        ("Ojo Local Government", "LA-ojo"), ("Oshodi-Isolo", "LA-oshodi-isolo"), ("Oshodi/Isolo", "LA-oshodi-isolo"),
        ("Shomolu", "LA-shomolu"), ("Somolu", "LA-shomolu"), ("Surulere", "LA-surulere"),
    ),
    coarse=(
        "Lagos", "Lagos State", "Agege", "Alimosho", "Apapa", "Badagry", "Epe", "Eti-Osa", "Ibeju-Lekki", "Ikeja",
        "Ikorodu", "Kosofe", "Lagos Island", "Lagos Mainland", "Mushin", "Oshodi-Isolo", "Shomolu", "Surulere",
        "Amuwo-Odofin", "Ajeromi-Ifelodun", "Ifako-Ijaiye",
    ),
    feeds=(
        ("https://www.environewsnigeria.com/?s=lagos&feed=rss2", "environewsnigeria.com"),
    ),
)

FCT = FocusState(
    code="FC",
    name="the FCT",
    region=Region("Federal Capital Territory, Nigeria", "6.78,8.41,7.73,9.41", (8.38, 9.45, 6.75, 7.76)),
    terms=(
        "abuja", "federal capital territory", "fct", "fcta", "fcda", "aepb", "abuja environmental protection board",
        "gwagwalada", "kuje", "bwari", "kwali", "abaji", "amac", "abuja municipal", "garki", "wuse", "maitama",
        "asokoro", "kubwa", "lugbe", "nyanya", "mpape", "jabi", "utako", "gwarinpa", "gwarimpa", "lokogoma", "jahi",
        "dei-dei", "dei dei", "zuba", "gosa", "galadimawa", "kabusa", "durumi", "life camp", "katampe", "wuye",
        "mabushi", "kuchingoro", "pyakasa", "piwoyi", "karmo", "jikwoyi", "karshi", "kurudu", "apo resettlement",
        "apo legislative", "kado",
    ),
    keywords=(
        '"illegal dumping" Abuja',
        '"refuse" Abuja heap OR dump OR uncollected',
        '"dumpsite" Abuja',
        'AEPB refuse OR dumpsite OR waste',
        '"Abuja Environmental Protection Board"',
        '"heaps of refuse" OR "heaps of garbage" OR "mountain of refuse" Abuja',
        '"blocked drains" OR "blocked drainage" Abuja',
        'FCTA refuse OR sanitation OR dumping',
    ),
    search_places=(
        "Kubwa", "Lugbe", "Nyanya", "Mpape", "Gwagwalada", "Kuje", "Bwari", "Garki", "Wuse", "Jabi", "Utako",
        "Gwarinpa", "Lokogoma", "Dei-Dei", "Zuba", "Karmo", "Jikwoyi", "Kurudu", "Durumi", "Galadimawa", "Kabusa",
        "Gosa", "Kado", "Jahi", "Life Camp", "Karshi", "Pyakasa", "Piwoyi", "Kuchingoro", "Maitama",
    ),
    lgas=(
        ("Abaji", "FC-abaji"), ("Bwari", "FC-bwari"), ("Gwagwalada", "FC-gwagwalada"), ("Kuje", "FC-kuje"),
        ("Kwali", "FC-kwali"), ("AMAC", "FC-municipal-area-council"), ("Abuja Municipal", "FC-municipal-area-council"),
        ("Municipal Area Council", "FC-municipal-area-council"),
    ),
    coarse=(
        "Abuja", "FCT", "Federal Capital Territory", "Abaji", "Bwari", "Gwagwalada", "Kuje", "Kwali", "AMAC",
        "Abuja Municipal", "Municipal Area Council",
    ),
    feeds=(
        ("https://dailytrust.com/feed/", "dailytrust.com"),
        ("https://leadership.ng/feed/", "leadership.ng"),
        ("https://www.environewsnigeria.com/?s=abuja&feed=rss2", "environewsnigeria.com"),
    ),
)

FOCUS_STATES: tuple[FocusState, ...] = (RIVERS, LAGOS, FCT)

# All 36 states and the FCT, by name, for reading the state a model names. Codes match the platform's.
STATE_CODES = {
    "abia": "AB", "adamawa": "AD", "akwa ibom": "AK", "anambra": "AN", "bauchi": "BA", "bayelsa": "BY", "benue": "BE",
    "borno": "BO", "cross river": "CR", "delta": "DE", "ebonyi": "EB", "edo": "ED", "ekiti": "EK", "enugu": "EN",
    "federal capital territory": "FC", "fct": "FC", "abuja": "FC", "gombe": "GO", "imo": "IM", "jigawa": "JI",
    "kaduna": "KD", "kano": "KN", "katsina": "KT", "kebbi": "KE", "kogi": "KO", "kwara": "KW", "lagos": "LA",
    "nasarawa": "NA", "niger": "NI", "ogun": "OG", "ondo": "ON", "osun": "OS", "oyo": "OY", "plateau": "PL",
    "rivers": "RI", "sokoto": "SO", "taraba": "TA", "yobe": "YO", "zamfara": "ZA",
}


def state_code(name: object) -> Optional[str]:
    """'Lagos State', 'lagos', 'LA' or 'FCT' to the state's code. None when it names no state."""
    if not isinstance(name, str):
        return None
    cleaned = re.sub(r"\s+state$", "", name.strip().lower()).strip()
    if cleaned.upper() in STATE_CODES.values():
        return cleaned.upper()
    return STATE_CODES.get(cleaned)
BY_CODE = {s.code: s for s in FOCUS_STATES}


def _pattern(state: FocusState) -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(re.escape(t) for t in state.terms) + r")\b")


_PATTERNS = {s.code: _pattern(s) for s in FOCUS_STATES}
HEADLINE_CHARS = 160


def _matches(state: FocusState, text: str) -> int:
    """How many times the text places itself in this state."""
    cleaned = state.excluded.sub(" ", text) if state.excluded else text
    count = len(_PATTERNS[state.code].findall(cleaned.lower()))
    if state.headline_word and state.headline_word.search(cleaned[:HEADLINE_CHARS]):
        count += 1
    return count


def states_mentioned(text: str) -> list[str]:
    """The focus states a text names, the one it names most first. Empty when it names none."""
    counts = [(s.code, _matches(s, text)) for s in FOCUS_STATES]
    return [code for code, n in sorted(counts, key=lambda c: -c[1]) if n > 0]


def mentions_state(text: str, code: str) -> bool:
    return _matches(BY_CODE[code], text) > 0

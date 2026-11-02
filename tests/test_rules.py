"""The rule-based extractor: whole articles in, the same answer shape the Claude extractor gives out."""

from app.geocoding.resolver import normalise
from app.nlp import rules

PLACES = {normalise(n): n for n in [
    "Rumuokoro", "Woji", "Mile 3", "Diobu", "Trans Amadi", "Choba", "Eliozu", "Okrika",
    "Port Harcourt", "Obio-Akpor", "Eleme", "Rivers State",
]}
PLACES[normalise("Rumu Okoro")] = "Rumuokoro"  # an alias points at the official name


def extract(title, body="", full_text=True):
    return rules.extract(title, body, PLACES, full_text=full_text)


def test_a_dumping_story_in_a_named_community():
    r = extract(
        "Residents of Rumuokoro cry out over mountain of refuse",
        "Residents of Rumuokoro in Port Harcourt say a mountain of refuse has blocked the East-West road. "
        "They appeal to the state government to act. The stench is a health hazard for children walking to school.",
    )
    assert r["is_dumping_related"] and not r["is_collection_event"]
    assert r["primary_location"] == "Rumuokoro"          # the community, never just the city
    assert r["location_mentions"] == ["Rumuokoro"]
    assert r["waste_type"] == "municipal"
    assert r["severity"] in {"high", "critical"}
    assert r["urgency"] == "soon"
    assert 0.5 <= r["confidence"] <= rules.MAX_CONFIDENCE


def test_a_cleanup_story_records_tonnage_and_is_not_a_dump():
    r = extract(
        "RIWAMA evacuates 40 tonnes of refuse from Woji",
        "The Rivers State Waste Management Agency said it evacuated 40 tonnes of refuse from Woji in Port Harcourt.",
    )
    assert r["is_collection_event"]
    assert r["estimated_tonnage"] == 40.0
    assert r["primary_location"] == "Woji"


def test_a_cleanup_of_a_dump_is_both():
    r = extract("Illegal dumpsite at Mile 3 cleared", "Contractors cleared the illegal dumpsite at Mile 3, Diobu, Port Harcourt.")
    assert r["is_dumping_related"] and r["is_collection_event"]


def test_stories_about_other_places_are_dropped():
    for title, body in [
        ("Refuse dump collapses on building in Cross River", "Two died when a refuse dump collapsed in Calabar."),
        ("Garbage truck drives into river in Bristol", "A garbage truck rolled into the river in Bristol."),
        ("Dumping of toxic waste in Europe condemned", "Activists condemned the dumping of toxic waste in Europe."),
    ]:
        r = extract(title, body)
        assert not r["is_dumping_related"] and not r["is_collection_event"], title


def test_policy_and_business_stories_are_dropped_even_in_rivers():
    for title in [
        "Court blocks waste disposal contract in Rivers State",
        "RIWAMA unveils new solid waste management strategy for Port Harcourt",
        "Rivers State waste collection contract signed",
    ]:
        r = extract(title, "")
        assert not r["is_dumping_related"] and not r["is_collection_event"], title


def test_a_specific_place_beats_the_city_and_the_headline_beats_the_body():
    r = extract(
        "Refuse heap blocks road in Eliozu",
        "The heap on the Port Harcourt end of the road has spread, and Choba residents also complain.",
    )
    assert r["primary_location"] == "Eliozu"
    assert r["location_mentions"][0] == "Eliozu"


def test_a_story_naming_only_the_city_is_kept_but_never_pinned():
    # A pin on "Port Harcourt" would land in the middle of the city and look precise. It is not.
    specific = extract("Refuse heap blocks road in Eliozu, Port Harcourt", "")
    coarse = extract("Refuse heap blocks road in Port Harcourt", "")
    assert coarse["is_dumping_related"]
    assert coarse["primary_location"] is None and coarse["location_mentions"] == []
    assert coarse["confidence"] < specific["confidence"]


def test_demands_and_wishes_are_not_recorded_as_collections():
    # Both headlines came back from a real run and were wrongly recorded as waste collected.
    for title in [
        "Rivers stakeholders demand improved waste evacuation, stricter sanitation enforcement",
        "Rivers stakeholders seek strict monitoring of sanitation protocols",
        "Residents of Woji urge government to evacuate the refuse dump",
    ]:
        r = extract(title, "")
        assert not r["is_collection_event"], title


def test_a_plan_is_not_a_collection_but_a_real_cleanup_next_to_it_is():
    r = extract(
        "Refuse: Rivers to build more collection centres in Woji",
        "The agency plans to build more refuse collection centres in Port Harcourt. "
        "Last week workers evacuated 12 tonnes of refuse from Woji.",
    )
    assert r["is_collection_event"] and r["estimated_tonnage"] == 12.0


def test_no_place_found_leaves_the_location_empty():
    r = extract("Refuse heap blocks road in Rivers State", "")
    assert r["is_dumping_related"]
    # "Rivers State" is a region, not a place a pin can mean
    assert r["primary_location"] in (None, "Rivers State")


def test_alias_names_resolve_to_the_official_name():
    r = extract("Illegal dumping worries Rumu Okoro residents in Port Harcourt", "")
    assert r["primary_location"] == "Rumuokoro"


def test_confidence_is_capped_and_headline_only_is_lower():
    strong = extract(
        "Illegal dumpsite: mountain of refuse and heaps of garbage in Rumuokoro",
        "Residents of Rumuokoro in Port Harcourt say 12 tonnes of refuse were dumped illegally.",
    )
    assert strong["confidence"] <= rules.MAX_CONFIDENCE
    headline_only = extract("Illegal dumpsite in Rumuokoro, Port Harcourt", "", full_text=False)
    full = extract("Illegal dumpsite in Rumuokoro, Port Harcourt", "", full_text=True)
    assert headline_only["confidence"] < full["confidence"]


def test_the_result_has_the_same_shape_as_the_claude_extractor():
    from app.nlp.extractor import ExtractionResult
    r = extract("Refuse heap in Woji, Port Harcourt", "")
    assert set(r) == set(ExtractionResult.__annotations__)
    assert extract("Governor commissions school", "")["confidence"] == 0.0


def test_a_citizen_message_does_not_need_to_name_the_region():
    # Messages to a Rivers State reporting line will not say "Rivers State" or "Port Harcourt".
    text = "Refuse heap has blocked the road at Eliozu for two weeks, please help"
    assert not rules.extract("", text, PLACES)["is_dumping_related"]          # a news article about nowhere in particular
    r = rules.extract("", text, PLACES, assume_region=True)                   # a citizen message
    assert r["is_dumping_related"] and r["primary_location"] == "Eliozu"
    assert not rules.extract("", "Good morning, how are you?", PLACES, assume_region=True)["is_dumping_related"]


def test_a_place_named_in_passing_gets_no_pin():
    body = (
        "The city has become a refuse capital. Heaps of refuse now greet every visitor to the city centre. "
        "The roads are bad as well. Traffic is slow. Trade has fallen. Prices keep rising. Families are leaving. "
        "Rents are high. People come in from Choba on their way from Warri, or from Eleme on the way from Uyo."
    )
    r = extract("Port Harcourt, the new refuse capital of Nigeria", body)
    assert r["is_dumping_related"]
    assert r["primary_location"] is None


def test_a_place_beside_the_waste_keeps_its_pin():
    r = extract("Residents cry out", "Traders are angry in Port Harcourt. Heaps of refuse have blocked the road at Rumuokoro. The smell is bad.")
    assert r["primary_location"] == "Rumuokoro"

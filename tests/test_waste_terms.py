"""
Does the rule set point at refuse being dumped or cleared, and away from everything else?

The positives are the kinds of headline Rivers State papers print. The negatives are real traps:
headlines that came back from broad keyword searches ("waste", "pollution", "river") and had
nothing to do with the stories this platform tracks.
"""

import pytest

from app import waste_terms as wt

DUMPING = [
    "Residents of Rumuokoro cry out over mountain of refuse on East-West road",
    "Illegal dumpsite at Mile 3 market threatens health of traders",
    "Illegal dumping: Rivers govt warns residents in Port Harcourt",
    "Heaps of garbage block drainage in Obio/Akpor",
    "Uncollected refuse overwhelms Diobu as contractors withdraw",
    "Refuse piles up in Eleme after strike",
    "Traders dump waste in the creek at Okrika waterfront",
    "Gutters in Woji clogged by garbage ahead of rainy season",
    "Open dump on Aba Road burns for third day",
    "Rubbish heap spreads onto the carriageway at Choba",
    "Indiscriminate dumping of refuse worries Etche community",
    "Stench from dumpsite forces schools to close in Obio/Akpor",
    "Mound of rubbish swallows half of Mile 3 road",
    "Refuse dumped in the canal causes flooding in Diobu",
    "Garbage, plastic bottles clog Woji creek",
    "Refuse heap blocks the road in Rumuokoro",
]

COLLECTION = [
    "RIWAMA evacuates 40 tonnes of refuse from Woji",
    "Rivers govt begins clean-up exercise: refuse cleared from Rumuola market",
    "Contractors remove heaps of garbage from Trans Amadi",
    "Agency lifts uncollected waste across Port Harcourt",
    "Over 300 tons of waste evacuated from Mile 1 market",
]

NOT_ABOUT_REFUSE = [
    "Senator dumps party for rival ahead of primaries",
    "Gas explosion in Rivers community puts Niger Delta pollution crisis under spotlight",
    "Ijaw group calls for mass action over gas pollution in Bille",
    "Oil spill devastates fishing community in Ogoni",
    "Flood displaces hundreds in Ahoada East",
    "Governor says Port Harcourt road project is a waste of public funds",
    "Dumping of foreign rice hurts local farmers, millers say",
    "Residents lament waste of time at the licence office",
    "Rivers State tax collection improves in third quarter",
    "Council commissions new school building in Obio/Akpor",
    # Other meanings of the same words
    "Residents dump their frustrations on the governor over bad roads",
    "Investors dump shares as oil prices fall",
    "Police clear checkpoints as residents protest",
    "Governor flags off clean-up of football stadium",
    "Clean-up exercise: students tidy school compound in Port Harcourt",
    "Trash talk between rival politicians heats up in Rivers",
    "Collection of taxes begins at the market",
    "Debris from the crash blocks the expressway",
]


# About waste policy and business. They may be worth reading as a topic, but they show no refuse
# on the ground and no clean-up, so they must never be recorded as an incident or a collection.
POLICY_AND_BUSINESS = [
    "Court blocks waste disposal contract awarded by the state",
    "Government clears waste management firm of fraud allegations",
    "Council removes waste agency chairman over corruption",
    "Rivers assembly collects views on waste management bill",
    "Opposition blocks refuse levy proposal in assembly",
    "Waste collection contract signed in Lagos",
    "RIWAMA unveils new solid waste management strategy",
]

# Plans and promises: nothing has been collected yet, so no collection may be recorded. (The first
# one came from a real run.) A promise to remove existing heaps does still show a dumping problem.
PLANS = [
    "RIWAMA, Mayor of Housing to build more refuse collection centres in Port Harcourt",
    "Agency plans to evacuate refuse from Woji next week",
    "Government will clear the dump at Mile 3",
    "Rivers govt vows to remove heaps of refuse from Diobu",
    "Council set to begin refuse evacuation in Eleme",
]


@pytest.mark.parametrize("headline", PLANS)
def test_plans_and_promises_are_never_recorded_as_a_collection(headline):
    assert not wt.collection_evidence(headline), (headline, wt.collection_evidence(headline))


@pytest.mark.parametrize("headline", POLICY_AND_BUSINESS)
def test_policy_and_business_stories_are_never_recorded_as_events(headline):
    assert not wt.dumping_evidence(headline), (headline, wt.dumping_evidence(headline))
    assert not wt.collection_evidence(headline), (headline, wt.collection_evidence(headline))


@pytest.mark.parametrize("headline", DUMPING)
def test_dumping_headlines_are_recognised(headline):
    assert wt.dumping_evidence(headline), headline
    assert wt.is_waste_story(headline)


@pytest.mark.parametrize("headline", COLLECTION)
def test_collection_headlines_are_recognised(headline):
    assert wt.collection_evidence(headline), headline
    assert wt.is_waste_story(headline)


@pytest.mark.parametrize("headline", NOT_ABOUT_REFUSE)
def test_other_stories_are_not_waste_stories(headline):
    assert not wt.dumping_evidence(headline), (headline, wt.dumping_evidence(headline))
    assert not wt.collection_evidence(headline), (headline, wt.collection_evidence(headline))
    assert not wt.is_waste_story(headline)


def test_a_plan_in_one_sentence_does_not_hide_a_real_cleanup_in_another():
    text = "The agency plans to build more collection centres. Yesterday it evacuated 10 tonnes of refuse from Woji."
    assert wt.collection_evidence(text)


def test_real_actions_that_use_the_word_to_or_due_to_are_still_recorded():
    assert wt.collection_evidence("Workers have begun to clear the refuse dump at Mile 3.")
    assert wt.collection_evidence("Due to the flooding, refuse was evacuated from the market.")


def test_policy_talk_is_a_topic_not_an_event():
    # Worth downloading, but it must never be recorded as refuse actually collected.
    text = "RIWAMA unveils new solid waste management strategy for the state"
    assert wt.is_waste_story(text)
    assert not wt.collection_evidence(text)
    assert not wt.dumping_evidence(text)


def test_a_waste_of_time_does_not_count_as_refuse():
    assert not wt.mentions_material("What a waste of time and money")
    assert wt.mentions_material("Waste is piling up on the road")


@pytest.mark.parametrize("text, expected", [
    ("Plastic bottles and sachets clog the creek", "plastic"),
    ("Hospital waste found dumped behind the clinic", "medical"),
    ("Rubble and construction debris dumped on the road", "construction"),
    ("E-waste burning at the scrap market", "electronic"),
    ("Industrial effluent flows into the creek", "industrial"),
    ("Market waste and food waste rot in the sun", "organic"),
    ("Heaps of refuse on the roadside", "municipal"),
    ("Plastic waste and rubble dumped at the junction", "mixed"),
    ("Something unrelated", "unknown"),
])
def test_waste_type(text, expected):
    assert wt.waste_type(text) == expected


def test_figures_of_speech_do_not_make_a_story_critical():
    # A real run marked a political piece about "governance breakdown" as critical.
    assert wt.severity("Mounting refuse dumps signal governance collapse in Rivers") != "critical"
    assert wt.severity("The dead end street is full of refuse") != "critical"
    assert wt.severity("Two people died when a refuse dump collapsed on a building") == "critical"


def test_severity_and_urgency():
    assert wt.severity("Cholera outbreak linked to refuse heap") == "critical"
    assert wt.severity("Refuse blocked the drain and caused flooding, with a bad stench") == "high"
    assert wt.severity("A small pile of refuse") == "low"
    assert wt.urgency("Residents appeal to government to act") == "soon"
    assert wt.urgency("Community demands immediate action") == "immediate"
    assert wt.urgency("Refuse was seen at the junction") == "unknown"


def test_tonnage():
    assert wt.tonnage("RIWAMA evacuated 40 tonnes of refuse") == 40.0
    assert wt.tonnage("removed 1,250 metric tons of solid waste") == 1250.0
    assert wt.tonnage("about 12.5 tonnes of household refuse") == 12.5
    assert wt.tonnage("The refuse weighed a lot") is None
    assert wt.tonnage("40 tonnes of rice arrived at the port") is None

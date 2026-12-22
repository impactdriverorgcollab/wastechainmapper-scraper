from types import SimpleNamespace

import anthropic
import httpx

from app.nlp import extractor
from app.nlp.extractor import validate_extraction, waste_type_to_enum


def test_validate_fills_defaults_and_clamps():
    out = validate_extraction({"is_dumping_related": "true", "confidence": 7, "estimated_tonnage": "-4",
                               "waste_type": "radioactive", "severity": "HIGH"})
    assert out["is_dumping_related"] is True
    assert out["confidence"] == 1.0
    assert out["estimated_tonnage"] is None
    assert out["waste_type"] == "unknown"
    assert out["severity"] == "high"
    assert out["is_collection_event"] is False


def test_validate_rejects_non_objects():
    assert validate_extraction([1, 2]) is None
    assert validate_extraction("text") is None


def test_generic_places_are_not_locations():
    out = validate_extraction({"primary_location": "Rivers State",
                               "location_mentions": ["Nigeria", "Rumuokoro", "Rumuokoro", 5]})
    assert out["primary_location"] is None
    assert out["location_mentions"] == ["Rumuokoro"]


def test_bad_confidence_type_does_not_crash():
    assert validate_extraction({"confidence": "very"})["confidence"] == 0.0


def test_parse_json_handles_fences_and_prose():
    assert extractor._parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extractor._parse_json('Here you go: {"a": 1} Hope that helps') == {"a": 1}


def test_api_error_returns_none_not_a_negative_answer(monkeypatch):
    # Regression: an outage used to look like "not about dumping", and the article was dropped.
    def boom(**kwargs):
        raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
    monkeypatch.setattr(extractor, "get_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=boom)))
    assert extractor.extract_from_text("anything") is None


def test_waste_type_mapping():
    assert waste_type_to_enum("Plastic") == "PLASTIC"
    assert waste_type_to_enum("???") == "UNKNOWN"
    assert waste_type_to_enum(None) == "UNKNOWN"


def _fake_client(monkeypatch, response, seen=None):
    def create(**kwargs):
        if seen is not None:
            seen.update(kwargs)
        return response
    monkeypatch.setattr(extractor, "get_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))


def test_thinking_blocks_before_the_answer_are_skipped(monkeypatch):
    answer = '{"is_dumping_related": true, "primary_location": "Rumuokoro", "waste_type": "plastic", "confidence": 0.8}'
    response = SimpleNamespace(stop_reason="end_turn", content=[
        SimpleNamespace(type="thinking", thinking="", signature="sig"),
        SimpleNamespace(type="text", text=answer),
    ])
    seen: dict = {}
    _fake_client(monkeypatch, response, seen)
    result = extractor.extract_from_text("Refuse piles up at Rumuokoro market")
    assert result is not None and result["is_dumping_related"] and result["primary_location"] == "Rumuokoro"
    assert seen["model"] == "claude-haiku-5-5"
    assert seen["extra_body"] == {"output_config": {"effort": "medium"}}
    assert "temperature" not in seen and seen["max_tokens"] >= 2000


def test_a_declined_article_is_recorded_as_not_relevant(monkeypatch):
    _fake_client(monkeypatch, SimpleNamespace(stop_reason="refusal", content=[]))
    result = extractor.extract_from_text("some text")
    assert result is not None
    assert not result["is_dumping_related"] and not result["is_collection_event"]
    # Each call gets its own copy, so a caller changing it cannot change the next one.
    result["summary"] = "changed"
    assert extractor.DECLINED["summary"] == ""

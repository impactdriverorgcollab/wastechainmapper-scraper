import hashlib
import hmac

from app.webhooks.whatsapp import _message_text, signature_is_valid


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_valid_signature():
    assert signature_is_valid(b'{"a":1}', sign(b'{"a":1}', "s3cret"), "s3cret")


def test_tampered_or_missing_signature_is_rejected():
    assert not signature_is_valid(b'{"a":2}', sign(b'{"a":1}', "s3cret"), "s3cret")
    assert not signature_is_valid(b"{}", None, "s3cret")
    assert not signature_is_valid(b"{}", "md5=abc", "s3cret")


def test_message_types():
    assert _message_text({"type": "text", "text": {"body": " Dump at Woji "}})[0] == "Dump at Woji"
    assert _message_text({"type": "image", "image": {"caption": "Look"}})[0] == "Look"
    text, lat, lng, name = _message_text(
        {"type": "location", "location": {"latitude": 4.8, "longitude": 7.0, "name": "Woji"}})
    assert (lat, lng, name, text) == (4.8, 7.0, "Woji", "Woji")
    assert _message_text({"type": "sticker"}) == ("", None, None, None)

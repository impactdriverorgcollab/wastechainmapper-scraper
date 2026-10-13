"""
WhatsApp Cloud API webhook handler.

Receives citizen reports: text or photo caption, with an optional location pin.
Writes a report row with source_type = WHATSAPP_CITIZEN.

Setup:
1. In Meta Developer Console, set webhook URL to https://your-domain/webhooks/whatsapp
2. Set the verify token to WHATSAPP_VERIFY_TOKEN in your .env
3. Set WHATSAPP_APP_SECRET so incoming posts can be checked against their signature
4. Subscribe to the 'messages' field

The incoming message format follows WhatsApp Cloud API v18+.
"""

import asyncio
import hashlib
import hmac
import logging
from typing import Optional

from fastapi import APIRouter, Request, Response, HTTPException, Query
from sqlalchemy import text

from app.config import settings
from app.database import SessionLocal
from app.geocoding.resolver import place_index, resolve_any
from app.jobs.runner import GEOCODE_STATUS, compute_confidence
from app.nlp import rules
from app.nlp.extractor import ExtractionResult, extract_from_text, waste_type_to_enum

log = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["webhooks"])

_warned_unsigned = False


def signature_is_valid(body: bytes, header: Optional[str], secret: str) -> bool:
    """Check Meta's X-Hub-Signature-256 header: 'sha256=' + HMAC-SHA256 of the raw body."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


@router.get("/whatsapp")
async def whatsapp_verify(
    hub_mode: str = Query(alias="hub.mode"),
    hub_verify_token: str = Query(alias="hub.verify_token"),
    hub_challenge: str = Query(alias="hub.challenge"),
):
    """WhatsApp webhook verification handshake."""
    expected = settings.whatsapp_verify_token
    if expected and hub_mode == "subscribe" and hmac.compare_digest(hub_verify_token, expected):
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Verification failed")


@router.post("/whatsapp")
async def whatsapp_receive(request: Request):
    """Receive incoming WhatsApp messages."""
    global _warned_unsigned
    body = await request.body()

    if settings.whatsapp_app_secret:
        if not signature_is_valid(body, request.headers.get("x-hub-signature-256"), settings.whatsapp_app_secret):
            raise HTTPException(status_code=403, detail="Bad signature")
    elif not _warned_unsigned:
        log.warning("WHATSAPP_APP_SECRET is not set: webhook posts are accepted without a signature check")
        _warned_unsigned = True

    try:
        payload = await request.json()
    except Exception:
        # Malformed body: answering 200 stops WhatsApp retrying something that can never work.
        return {"status": "ignored"}

    loop = asyncio.get_running_loop()
    try:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []):
                    # Processing makes blocking calls (Claude, Postgres, Nominatim),
                    # so it runs off the event loop.
                    await loop.run_in_executor(None, _process_message, msg)
    except Exception as exc:
        log.error("WhatsApp webhook error: %s", exc, exc_info=True)

    # Always return 200: WhatsApp retries on any other status.
    return {"status": "ok"}


def _message_text(msg: dict) -> tuple[str, Optional[float], Optional[float], Optional[str]]:
    """Return (text, pin_lat, pin_lng, pin_name) for the message types we handle."""
    msg_type = msg.get("type")
    raw_text, lat, lng, name = "", None, None, None

    if msg_type == "text":
        raw_text = msg.get("text", {}).get("body", "")
    elif msg_type in ("image", "document", "video"):
        raw_text = msg.get(msg_type, {}).get("caption", "")
    elif msg_type == "location":
        loc = msg.get("location", {})
        lat, lng, name = loc.get("latitude"), loc.get("longitude"), loc.get("name") or loc.get("address")
        raw_text = " ".join(filter(None, [loc.get("name"), loc.get("address")]))

    return raw_text.strip(), lat, lng, name


def _read_message(raw_text: str) -> Optional[ExtractionResult]:
    """Read a citizen's message with the configured extractor. None means it could not be read."""
    if not raw_text:
        return None
    if settings.extractor == "claude":
        return extract_from_text(f"WhatsApp citizen report: {raw_text}")
    # A citizen writing to a Rivers State reporting line will not say "Rivers State", so the region is assumed.
    with SessionLocal() as db:
        return rules.extract("", raw_text, place_index(db), assume_region=True)


def _process_message(msg: dict) -> None:
    raw_text, pin_lat, pin_lng, pin_name = _message_text(msg)
    # Sender names stay out of the stored report. Only the message content is kept.
    if not raw_text and pin_lat is None:
        return

    message_id = msg.get("id")
    source_url = f"whatsapp:{message_id}" if message_id else None
    has_pin = pin_lat is not None and pin_lng is not None

    extraction = _read_message(raw_text)

    # A message that is neither about waste nor carries a pin ("hello", "thanks") is not a report.
    if extraction is not None and not extraction["is_dumping_related"] and not has_pin:
        return
    if extraction is None and not has_pin:
        log.warning("Could not read WhatsApp message %s, dropped", message_id)
        return

    db = SessionLocal()
    try:
        if source_url and db.execute(
            text("SELECT 1 FROM reports WHERE source_url = :u LIMIT 1"), {"u": source_url}
        ).fetchone():
            return  # WhatsApp redelivered a message we already saved

        lat, lng, geocode_source = pin_lat, pin_lng, ("whatsapp_pin" if has_pin else None)
        # The enum has no pin value. Pins are stored as RESOLVED_GAZETTEER and the exact
        # source is kept in geocode_source.
        geocode_status = "RESOLVED_GAZETTEER" if has_pin else "UNRESOLVED"
        location_text = pin_name

        if not has_pin and extraction and extraction["primary_location"]:
            candidates = [extraction["primary_location"], *extraction["location_mentions"]]
            geo, _ = resolve_any(candidates, db)
            if geo:
                lat, lng, geocode_source = geo.latitude, geo.longitude, geo.source
                geocode_status = GEOCODE_STATUS.get(geo.source, "UNRESOLVED")
            location_text = extraction["primary_location"]

        base = extraction["confidence"] if extraction else 0.5
        # A pin is as precise as an exact gazetteer match.
        confidence = compute_confidence(base, "gazetteer_exact" if has_pin else geocode_source)

        db.execute(text("""
            INSERT INTO reports (
                id, raw_text, source_url, source_type,
                extracted_location_text, extracted_waste_type,
                extracted_severity, extracted_urgency,
                geocode_status, geocoded_latitude, geocoded_longitude, geocode_source,
                confidence_score, verification_status,
                scraped_at, created_at, updated_at
            ) VALUES (
                gen_random_uuid(),
                :raw_text, :source_url, 'WHATSAPP_CITIZEN',
                :location_text, CAST(:waste_type AS "WasteType"),
                :severity, :urgency,
                CAST(:geocode_status AS "GeocodeStatus"),
                :lat, :lng, :geocode_source,
                :confidence, 'UNVERIFIED',
                NOW(), NOW(), NOW()
            )
        """), {
            "raw_text": (raw_text or "Location pin")[:10000],
            "source_url": source_url,
            "location_text": location_text,
            "waste_type": waste_type_to_enum(extraction["waste_type"]) if extraction else "UNKNOWN",
            "severity": extraction["severity"] if extraction else "unknown",
            "urgency": extraction["urgency"] if extraction else "unknown",
            "geocode_status": geocode_status,
            "lat": lat,
            "lng": lng,
            "geocode_source": geocode_source,
            "confidence": confidence,
        })
        db.commit()
        log.info("WhatsApp report saved (message %s)", message_id)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

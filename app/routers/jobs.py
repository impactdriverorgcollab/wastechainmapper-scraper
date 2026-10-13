"""Manual job trigger endpoints, useful for testing and one-off runs."""

import hmac
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException

from app.config import settings
from app.jobs.runner import run_news_scrape_job

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("/news-scrape")
async def trigger_news_scrape(
    background_tasks: BackgroundTasks,
    x_jobs_token: Optional[str] = Header(default=None),
):
    """
    Trigger an immediate news scrape (runs in the background).
    A run costs money (language model calls), so the endpoint needs the shared secret
    JOBS_TRIGGER_TOKEN in the X-Jobs-Token header and is disabled while that is unset.
    """
    expected = settings.jobs_trigger_token
    if not expected:
        raise HTTPException(status_code=503, detail="Manual triggering is disabled. Set JOBS_TRIGGER_TOKEN to enable it.")
    if not x_jobs_token or not hmac.compare_digest(x_jobs_token, expected):
        raise HTTPException(status_code=401, detail="Invalid token")

    background_tasks.add_task(run_news_scrape_job)
    return {"status": "queued", "message": "News scrape job started in background"}

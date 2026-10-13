import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.config import settings
from app.jobs.scheduler import start_scheduler, stop_scheduler
from app.routers.jobs import router as jobs_router
from app.webhooks.whatsapp import router as whatsapp_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(
    title="WasteChainMapper Scraper",
    description="News scraping, NLP extraction, and geocoding for illegal dump site detection",
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(jobs_router)
app.include_router(whatsapp_router)


@app.get("/health")
def health():
    return {"status": "ok"}


if __name__ == "__main__":
    # Reload is for local development only: run `uvicorn main:app --reload` yourself if you want it.
    uvicorn.run("main:app", host="0.0.0.0", port=settings.port)

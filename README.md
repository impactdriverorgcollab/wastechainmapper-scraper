# wastewatch-scraper (WasteChainMapper news scraper)

Automated news intelligence pipeline for WasteChainMapper. Runs on a GitHub Actions schedule, so no server is required.

It reads Nigerian news RSS feeds twice daily, asks Claude to classify each article and extract structured incident data, places the incident on the map using a local Rivers State gazetteer, and writes the result to the shared PostgreSQL database as an **unverified** report for a person to review.

## How it works

```
RSS feeds (Google News searches, Vanguard, Punch)
  -> cheap filters: precise dumping and refuse-collection phrases, Rivers State terms, age, de-duplication
  -> skip anything already processed (seen_articles table)
  -> download the article (Google News links are decoded to the publisher page first)
  -> local check: does the story name Rivers State or a Rivers community?
  -> read the story: is this real dumping? a clean-up? where? what kind of waste?
       (precise rules by default, or Claude when EXTRACTOR=claude)
  -> geocoder: place name -> lat/lng (gazetteer exact -> gazetteer fuzzy -> Nominatim)
  -> INSERT into reports (dumping) and/or waste_flows (clean-up or collection)
```

The job runs at **07:00 and 19:00 WAT** (06:00 and 18:00 UTC) through GitHub Actions. It can also be started from the Actions tab.

### What goes where

| The article says | Written to |
|---|---|
| Waste is being dumped in a named community | a `reports` row (`UNVERIFIED`) **and** an **unconfirmed** site on the map (tier LOW). A second story about the same place joins the same site. |
| Waste is being dumped, but only the city is named, or the place was found by a live search | a `reports` row only. A reviewer decides whether it goes on the map. |
| Authorities are collecting or clearing waste at a place | `waste_flows`, status `COLLECTED` |
| Both (a clean-up of a dump) | both |
| Neither, a plan, a demand, policy talk, or another place | nothing, but the URL is remembered so it is not read again |

A site is only put on the map automatically when its place was matched in our own gazetteer (never a live-search guess) and confidence is at least `MIN_CONFIDENCE_TO_PUBLISH` (0.4). Turn the automatic step off with `PUBLISH_UNCONFIRMED_SITES=false`, and every report then waits for review as before.

A reviewer then upgrades the site (corroborated, then field-verified). Rejecting every report on an unconfirmed site hides it again.

### Confidence score

`confidence = model certainty x location weight`, then two small penalties.

| Location found by | Weight |
|---|---|
| Exact gazetteer match | 1.00 |
| Close gazetteer match | 0.85 |
| OpenStreetMap search | 0.70 |
| Not found | 0.50 |

Multiplied again by 0.85 when only the headline was available, and by 0.80 when the pin came from a secondary place name.

## Two ways to read an article

Set `EXTRACTOR` in `.env`.

| `EXTRACTOR` | What reads the article | Cost | Needs |
|---|---|---|---|
| `rules` (default) | Precise phrase rules in `app/waste_terms.py` and `app/nlp/rules.py` | Free, works offline | Nothing. No Anthropic key. |
| `claude` | A Claude model | A small charge per article | `ANTHROPIC_API_KEY` and credit on the account |

Both give the same answer shape, so everything after reading (placing on the map, scoring, saving) is identical, and every result still goes to a person to review.

### What the rules look for

A story counts only if it is about the region **and** names a refuse material (refuse, garbage, rubbish, trash, waste, sewage) tied to a dumping or clearing phrase. A bare mention of "waste", "pollution", "flood" or "oil spill" is not enough.

| Counts as dumping | Counts as collection |
|---|---|
| illegal dumping, dumpsite, refuse dump | refuse evacuated, cleared, removed, lifted |
| heaps or mountains of refuse, uncollected garbage | a clean-up exercise on refuse, with or without tonnes |
| refuse piling up, overflowing, burning | "waste evacuation begins" |
| refuse blocking a road, drain or gutter | "40 tonnes of refuse" |

What the rules deliberately reject, each learned from a real headline:

- **Other meanings:** "a waste of time", a politician who "dumps" a party, "Debris from a crash blocks the road".
- **Waste policy and business:** "Court blocks waste disposal contract", "Government clears waste management firm", "refuse collection centres". These are topics, never events.
- **Plans, promises and demands:** "to build more centres", "will clear", "vows to remove", "stakeholders demand improved evacuation". Nothing has been collected yet, so no waste flow is recorded. A real clean-up in another sentence of the same article still counts.
- **Other places:** Lagos, Accra, Cross River, Bristol, Kashmir.
- **Only the city named:** a story that says only "Port Harcourt" is saved without a location. A pin there would land in the middle of the city and look precise when it is not.

The rules cap confidence at 0.75 and are stricter than a language model, so they will miss stories written in unusual words. Run with `EXTRACTOR=claude` when you want better recall.

### Claude

Keyword matching cannot tell "dumped refuse" from "dumped a candidate" in every case. Claude reads for meaning, returns a fixed JSON shape, and tells a new dump from a clean-up. Its reply is validated before use, and a failed call is retried on the next run, never recorded as "not relevant". If every call fails (no credit, bad key) the run fails loudly.

## Setup

**1. Install**
```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -r requirements.txt
pip install -r requirements-dev.txt   # tests
```

**2. Environment**
```bash
cp .env.example .env
# Fill in DATABASE_URL. ANTHROPIC_API_KEY is only needed for EXTRACTOR=claude. Never commit .env.
```

**3. GitHub Actions (production)**

Add these repository secrets (`Settings -> Secrets and variables -> Actions`):

| Secret | Description |
|--------|-------------|
| `DATABASE_URL` | PostgreSQL connection string (`postgresql://user:pass@host/db`) |
| `ANTHROPIC_API_KEY` | Optional. Only for `EXTRACTOR=claude` |

The scheduled run needs nothing else. The "Run workflow" button appears after the workflow file is on the default branch.

**4. Run once locally**
```bash
python run_once.py
```

**5. Tests** (no database or network needed)
```bash
python -m pytest
```

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `EXTRACTOR` | `rules` | `rules` (free, no key) or `claude` |
| `ANTHROPIC_MODEL` | `claude-haiku-4-5-20251001` | Model used when `EXTRACTOR=claude` |
| `PUBLISH_UNCONFIRMED_SITES` | `true` | Put located dumping stories on the map as unconfirmed sites |
| `MIN_CONFIDENCE_TO_PUBLISH` | `0.4` | Confidence a story needs before it is put on the map automatically |
| `MAX_ARTICLES_PER_RUN` | `60` | Cost cap. Newest articles first, the rest wait for the next run |
| `MAX_ARTICLE_AGE_DAYS` | `45` | Older feed items are ignored |

## Server mode (optional)

Only needed for the WhatsApp webhook or manual triggering over HTTP. **Do not run it alongside the GitHub Actions schedule**, or both would scrape at the same times.

- `uvicorn main:app` serves `/health`, `POST /jobs/news-scrape` and the WhatsApp webhook, and runs the scheduler.
- `POST /jobs/news-scrape` needs the header `X-Jobs-Token` and is disabled until `JOBS_TRIGGER_TOKEN` is set.
- The WhatsApp webhook checks Meta's `X-Hub-Signature-256` header when `WHATSAPP_APP_SECRET` is set. Set it.
- `worker.py` (Render worker) runs the scheduler only. It does not serve the webhook.

## Looking back further (first run, or an empty queue)

A normal run only looks at stories from the last 45 days, because it runs twice a day and only new items matter. If the queue is empty, the last run may simply have found no relevant news. To fill it from older stories, run once with a longer window:

```bash
export MAX_ARTICLE_AGE_DAYS=200
python run_once.py
unset MAX_ARTICLE_AGE_DAYS
```

Stories that name a local government area but no community get no pin. They are counted against the area and show as "News by area" on the map. To count the stories already saved, run this once:

```bash
python -m app.jobs.backfill_areas
```

A story that names several places gets one unconfirmed pin for each place on our list. To add pins for the stories already saved, preview first, then apply:

```bash
python -m app.jobs.backfill_places           # shows what it would do, changes nothing
python -m app.jobs.backfill_places --apply   # adds the pins
```

Stories that name only a city are saved without a place and show at the end of the admin review queue, where a reviewer picks the community by hand.

## Real water points (not news)

News cannot tell you where the boreholes are. `app/importers/wpdx.py` loads 643 real Rivers State water points (boreholes, wells, springs, with working status, technology and people nearby) from the Water Point Data Exchange, a public dataset (CC BY-SA, credited in the site footer). The records date from 2015 and 2018, and each shows its survey date.

Run the database upgrade first (`wastewatch-api/prisma/manual/upgrade-existing-database.sql`), then:

```bash
python -m app.importers.wpdx --dry-run   # count only
python -m app.importers.wpdx             # download and store
```

Running it again updates the same rows rather than adding copies. It does not need to run on a schedule.

## Known limits

- Some publishers answer with 403 or time out. Those articles fall back to the headline and summary, and the run log says how many.
- Google News decoding relies on an undocumented Google endpoint. If it stops working, Google-sourced articles become headline-only. They still work, with a lower confidence score, and the Vanguard and Punch feeds are unaffected.
- The gazetteer is loaded from OpenStreetMap data (`npx ts-node scripts/load-gazetteer.ts` in the API repo, see its README). Names it does not know fall back to a live OpenStreetMap search, which is less precise. Reports that cannot be placed are stored as `UNRESOLVED` and never reach the review queue.
- Pins from a secondary place name or a whole city (for example "Port Harcourt") are coarse. Field checks fix that.

## Project structure

```
app/
  config.py          # Pydantic settings (reads .env)
  database.py        # SQLAlchemy engine, SessionLocal, ensure_schema()
  scrapers/news.py   # feeds, filters, Google News decoding, article download
  waste_terms.py     # what counts as dumping, collection, waste type, severity, tonnage
  nlp/rules.py       # rule-based extraction (default, no AI)
  nlp/extractor.py   # Claude extraction, validation
  geocoding/resolver.py   # gazetteer exact, fuzzy, Nominatim
  jobs/runner.py     # one run: collect -> extract -> geocode -> write
  jobs/scheduler.py  # APScheduler (server mode)
  routers/jobs.py    # POST /jobs/news-scrape (token protected)
  webhooks/whatsapp.py    # WhatsApp Cloud API webhook
tests/               # pytest, no network
main.py              # FastAPI app (server mode)
worker.py            # scheduler only (server mode)
run_once.py          # one-shot entry point for GitHub Actions
.github/workflows/scrape.yml
```

## Local development with the API

The scraper writes directly to the same Postgres database as `wastewatch-api`. Run the API first to apply migrations, then run the scraper against the same `DATABASE_URL`. The scraper also creates the small `seen_articles` table itself if the API migration has not been applied yet.

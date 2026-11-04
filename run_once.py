"""
One-shot runner for GitHub Actions.
Runs the news scrape job once and exits: no server, no scheduler.
Exits with status 1 if the job fails, so the Actions run turns red and GitHub emails you.
"""

import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    stream=sys.stdout,
)

from app.jobs.runner import run_news_scrape_job

if __name__ == "__main__":
    try:
        result = run_news_scrape_job()
        print(f"Done: {result}")
        # The reading list is a side task: if it fails, the scrape still counts as done.
        try:
            from app.jobs.references import run as run_references
            print(f"References: {run_references()}")
        except Exception as exc:
            logging.getLogger(__name__).warning("References were not updated: %s", exc)
        sys.exit(0)
    except Exception as exc:
        logging.getLogger(__name__).error("Scrape job failed: %s", exc, exc_info=True)
        sys.exit(1)

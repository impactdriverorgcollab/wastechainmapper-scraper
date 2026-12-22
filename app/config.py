from typing import Literal

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str

    # How each article is read:
    #   rules   precise keyword and phrase rules (app/nlp/rules.py). Free, offline, needs no key.
    #   claude  a Claude model (app/nlp/extractor.py). Needs ANTHROPIC_API_KEY and account credit.
    extractor: Literal["rules", "claude"] = "rules"

    # Only used when extractor is "claude".
    anthropic_api_key: str = ""
    # Model used for classification and extraction. Claude Haiku 5.5 is the small, fast model this
    # task needs, at about a tenth of the cost of Haiku 4.5.
    anthropic_model: str = "claude-haiku-5-5"
    # How much the model thinks before answering: low, medium or high. Medium is Haiku 5.5's default.
    anthropic_effort: Literal["low", "medium", "high"] = "medium"

    # Located dumping reports go on the map as UNCONFIRMED sites (tier LOW) until a reviewer checks them.
    # Only places matched in our own gazetteer qualify, never a live-search guess, and only above this confidence.
    publish_unconfirmed_sites: bool = True
    min_confidence_to_publish: float = 0.4

    # Cost guards for one run.
    max_articles_per_run: int = 60
    max_article_age_days: int = 45

    whatsapp_verify_token: str = ""
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    # Meta app secret, used to check the X-Hub-Signature-256 header on webhook posts.
    whatsapp_app_secret: str = ""

    # Shared secret for POST /jobs/news-scrape. The endpoint is disabled while this is empty.
    jobs_trigger_token: str = ""

    port: int = 8000

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()

import os

# Settings are read when app.config is first imported, so set dummies before any test imports it.
os.environ.setdefault("DATABASE_URL", "postgresql://user:pass@localhost:5432/test")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")


import pytest


@pytest.fixture(autouse=True)
def _fresh_gazetteer_cache():
    """The gazetteer is cached for a few minutes in real use. Tests must each start empty."""
    from app.geocoding import resolver
    resolver.clear_gazetteer_cache()
    yield
    resolver.clear_gazetteer_cache()

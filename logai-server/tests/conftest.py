import os

# Set test env vars before any app imports
os.environ.setdefault("SUPABASE_URL", "http://127.0.0.1:1")
os.environ.setdefault("SUPABASE_ANON_KEY", "test-anon-key")
os.environ.setdefault("SUPABASE_SERVICE_ROLE_KEY", "test-service-key")
os.environ.setdefault("SUPABASE_JWT_SECRET", "test-jwt-secret-at-least-32-chars-long!!")
os.environ.setdefault("OPENAI_API_KEY", "test-openai-key")
os.environ.setdefault("ENABLE_DOCS", "true")  # the OpenAPI tests need /openapi.json

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_nutrition_lookup_network(monkeypatch):
    """ground_items resolves embed/match at call time; by default no test
    reaches OpenAI or match_food — every item simply falls back."""
    from app.services import nutrition_lookup

    monkeypatch.setattr(nutrition_lookup, "embed_texts", lambda texts: [[0.0] for _ in texts])
    monkeypatch.setattr(nutrition_lookup, "match_food", lambda vector, brand=None, k=5: [])


@pytest.fixture(autouse=True)
def _no_live_meal_network(monkeypatch):
    """Upload tests exercise _process_photo; the live-meal refresh it kicks off
    would otherwise reach Supabase/OpenAI. Tests of the live meal itself call
    app.services.episodes.update_live_meal directly, or patch this again."""
    from app.routers import uploads

    monkeypatch.setattr(uploads, "update_live_meal", lambda episode_id: None)

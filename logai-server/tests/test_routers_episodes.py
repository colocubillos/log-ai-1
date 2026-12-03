"""Episode API (cart / confirm / dismiss / close / close-stale) against a
recording fake of the Supabase client — no network.

The fake records every query the routers and services issue (table, op,
payload, filters) so tests assert on what was written, not on how many
times a mock was called. Every module that imports get_supabase_client is
patched at its import site so the router, the episode + meal_state +
nutrition services and the audit middleware all see the same fake."""
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from app.core.config import settings
from app.main import app
from app.services.episode_analysis import PROMPT_VERSION, derive_consumed

client = TestClient(app)
# Starlette re-raises after the bare-Exception handler has produced the 500;
# this client inspects the response the caller actually sees.
error_client = TestClient(app, raise_server_exceptions=False)

USER_ID = "user-1"
OTHER_USER_ID = "user-2"
EPISODE_ID = "11111111-1111-4111-8111-111111111111"
EPISODE_ID_2 = "22222222-2222-4222-8222-222222222222"
ANALYSIS_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SHADOW_ANALYSIS_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
MEAL_ID = "33333333-3333-4333-8333-333333333333"
CONFIRMATION_ID = "55555555-5555-4555-8555-555555555555"
PHOTO_A = "aaaaaaaa-0000-4000-8000-00000000000a"
PHOTO_B = "bbbbbbbb-0000-4000-8000-00000000000b"
PHOTO_C = "cccccccc-0000-4000-8000-00000000000c"

PATCH_TARGETS = (
    "app.routers.episodes.get_supabase_client",
    "app.services.episodes.get_supabase_client",
    "app.services.meal_state.get_supabase_client",
    "app.services.nutrition.get_supabase_client",
    "app.routers.meals.get_supabase_client",
    "app.middleware.audit.get_supabase_client",
)


# --- fake supabase ----------------------------------------------------------------

@dataclass
class Result:
    data: object = None


@dataclass
class Query:
    table: str
    op: str
    payload: object = None
    filters: list = field(default_factory=list)

    def filter(self, name: str):
        """Args of the first filter call named `name` (eq, in_, ...), else None."""
        for fname, args, _ in self.filters:
            if fname == name:
                return args
        return None

    def eq(self, column: str):
        for fname, args, _ in self.filters:
            if fname == "eq" and args and args[0] == column:
                return args[1]
        return None


class _Chain:
    def __init__(self, fake: "FakeSupabase", query: Query):
        self._fake = fake
        self._query = query

    def __getattr__(self, name):
        def method(*args, **kwargs):
            self._query.filters.append((name, args, kwargs))
            return self

        return method

    def execute(self):
        self._fake.queries.append(self._query)
        return self._fake.respond(self._query)


class _Table:
    def __init__(self, fake: "FakeSupabase", name: str):
        self._fake = fake
        self._name = name

    def select(self, *columns):
        return _Chain(self._fake, Query(self._name, "select", payload=columns))

    def insert(self, payload):
        return _Chain(self._fake, Query(self._name, "insert", payload=payload))

    def update(self, payload):
        return _Chain(self._fake, Query(self._name, "update", payload=payload))

    def upsert(self, payload, **kwargs):
        return _Chain(self._fake, Query(self._name, "upsert", payload=payload, filters=[("upsert", (), kwargs)]))

    def delete(self):
        return _Chain(self._fake, Query(self._name, "delete"))


class FakeSupabase:
    """`responders[(table, op)]` is a callable Query -> Result (or a raise).
    Unconfigured queries return an empty Result."""

    def __init__(self):
        self.queries: list[Query] = []
        self.responders: dict[tuple[str, str], object] = {}
        self.on("episode_confirmations", "insert", Result(data=[{"id": CONFIRMATION_ID}]))
        self.storage = MagicMock()
        self.storage.from_.return_value.create_signed_urls.return_value = []

    def table(self, name: str):
        return _Table(self, name)

    def on(self, table: str, op: str, responder):
        self.responders[(table, op)] = responder if callable(responder) else (lambda q, r=responder: r)

    def respond(self, query: Query) -> Result:
        responder = self.responders.get((query.table, query.op))
        if responder is None:
            return Result(data=[])
        return responder(query)

    def of(self, table: str, op: str) -> list[Query]:
        return [q for q in self.queries if q.table == table and q.op == op]

    def one(self, table: str, op: str) -> Query:
        matches = self.of(table, op)
        assert len(matches) == 1, f"expected one {op} on {table}, got {len(matches)}"
        return matches[0]

    @property
    def data_queries(self) -> list[Query]:
        """Everything except the audit middleware's own row."""
        return [q for q in self.queries if q.table != "audit_log"]


@pytest.fixture
def sb():
    fake = FakeSupabase()
    with ExitStack() as stack:
        for target in PATCH_TARGETS:
            stack.enter_context(patch(target, return_value=fake))
        yield fake


def _auth(user_id: str = USER_ID) -> dict:
    token = jwt.encode({"sub": user_id, "email": "t@example.com"}, settings.supabase_jwt_secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


# --- fixtures data --------------------------------------------------------------

FULL_A = {"calories": 500, "protein_g": 30, "carbs_g": 60, "fat_g": 15, "fiber_g": 5, "sugar_g": 8, "sodium_mg": 700, "water_ml": 0}
FULL_B = {"calories": 150, "protein_g": 2, "carbs_g": 38, "fat_g": 0, "fiber_g": 0, "sugar_g": 36, "sodium_mg": 10, "water_ml": 330}


def _item(dish: str, fraction: float, full: dict, **overrides) -> dict:
    item = {
        "dish_name": dish,
        "brand": None,
        "is_liquid": False,
        "detection_method": "visual_estimate",
        "first_seen_frame": 1,
        "last_seen_frame": 3,
        "portion_size_start": "one plate",
        "consumed_fraction": fraction,
        "consumed_confidence": 0.8,
        "consumed_evidence": "plate mostly empty by the last frame",
        "nutrition_full_portion": full,
        "nutrition_consumed": derive_consumed(full, fraction),
    }
    item.update(overrides)
    return item


ITEM_A = _item("Chicken burrito", 0.75, FULL_A)
ITEM_B = _item("Coca-Cola", 0.5, FULL_B, brand="Coca-Cola", is_liquid=True, detection_method="packaged_brand", consumed_confidence=0.6)

PARSED = {
    "wearer_eating": True,
    "wearer_confidence": 0.9,
    "wearer_evidence": "hand brings food to mouth in frames 2-4",
    "items": [ITEM_A, ITEM_B],
    "episode_notes": "lunch",
}


def _analysis(analysis_id: str = ANALYSIS_ID, provider: str = "openai", parsed: dict | None = PARSED, **overrides) -> dict:
    row = {
        "id": analysis_id,
        "episode_id": EPISODE_ID,
        "provider": provider,
        "model": "gpt-4o" if provider == "openai" else "gemini-2.5-pro",
        "prompt_version": PROMPT_VERSION,
        "latency_ms": 4200,
        "cost_usd": 0.0123,
        "parsed": parsed,
        "error": None,
    }
    row.update(overrides)
    return row


def _episode(state: str = "analyzed", episode_id: str = EPISODE_ID, **overrides) -> dict:
    row = {
        "id": episode_id,
        "user_id": USER_ID,
        "state": state,
        "source": "necklace",
        "opened_at": "2026-09-19T12:00:00+00:00",
        "last_food_at": "2026-09-19T12:20:00+00:00",
        "closed_at": "2026-09-19T12:27:00+00:00",
        "frame_count": 9,
        "sampled_photo_ids": [PHOTO_A, PHOTO_B, PHOTO_C],
        "wearer_eating": True,
        "wearer_confidence": 0.9,
        "primary_analysis_id": ANALYSIS_ID,
        "meal_id": None,
        "analysis_attempts": 1,
    }
    row.update(overrides)
    return row


PHOTO_ROWS = {
    PHOTO_A: {"id": PHOTO_A, "storage_path": f"{USER_ID}/{PHOTO_A}.webp", "created_at": "2026-09-19T12:00:00+00:00"},
    PHOTO_B: {"id": PHOTO_B, "storage_path": f"{USER_ID}/{PHOTO_B}.webp", "created_at": "2026-09-19T12:10:00+00:00"},
    PHOTO_C: {"id": PHOTO_C, "storage_path": f"{USER_ID}/{PHOTO_C}.webp", "created_at": "2026-09-19T12:20:00+00:00"},
}


def _photos_by_id(query: Query) -> Result:
    ids = query.filter("in_")[1]
    return Result(data=[PHOTO_ROWS[i] for i in ids if i in PHOTO_ROWS])


def _signed(paths: list[str]) -> list[dict]:
    return [{"error": None, "path": p, "signedURL": f"https://signed.example/{p}?token=x", "signedUrl": f"https://signed.example/{p}?token=x"} for p in paths]


def _owned_episode_responder(episode: dict | None):
    """Scoped select: returns the episode only when the query's user_id filter
    matches the row's owner (mirrors what PostgREST would do)."""
    def respond(query: Query) -> Result:
        if episode is None or query.eq("user_id") != episode["user_id"]:
            return Result(data=[])
        if query.eq("id") not in (None, episode["id"]):
            return Result(data=[])
        return Result(data=[episode])
    return respond


OLD_ITEM_IDS = ["old-item-1", "old-item-2"]


def _meal_items_select(query: Query) -> Result:
    """replace_meal_items reads the old ids; _recalculate_meal_totals the macros."""
    if query.payload == ("id",):
        return Result(data=[{"id": i} for i in OLD_ITEM_IDS])
    return Result(data=[{"calories": 375, "protein_g": 22, "carbs_g": 45, "fat_g": 11}])


def _wire_confirm(sb: FakeSupabase, episode: dict, analysis: dict = None, update_data=None):
    analysis = _analysis() if analysis is None else analysis
    sb.on("eating_episodes", "select", _owned_episode_responder(episode))
    sb.on("episode_analyses", "select", lambda q: Result(data=[analysis] if analysis["id"] in q.filter("in_")[1] else []))
    sb.on("meals", "insert", Result(data=[{"id": MEAL_ID}]))
    sb.on("meal_items", "select", _meal_items_select)
    sb.on(
        "eating_episodes", "update",
        (lambda q: Result(data=[{**episode, **q.payload}])) if update_data is None else (lambda q: Result(data=update_data)),
    )


# --- list ---------------------------------------------------------------------

def test_list_requires_auth(sb):
    response = client.get("/api/v1/episodes")
    assert response.status_code == 401
    assert sb.of("eating_episodes", "select") == []


def test_list_rejects_unknown_state(sb):
    response = client.get("/api/v1/episodes", params={"state": "bogus"}, headers=_auth())
    assert response.status_code == 422
    assert sb.of("eating_episodes", "select") == []


def test_list_rejects_limit_out_of_range(sb):
    assert client.get("/api/v1/episodes", params={"limit": 0}, headers=_auth()).status_code == 422
    assert client.get("/api/v1/episodes", params={"limit": 101}, headers=_auth()).status_code == 422


def test_list_returns_thumbnails_from_one_batch_signing_and_item_counts(sb):
    ep1 = _episode()
    ep2 = _episode(episode_id=EPISODE_ID_2, sampled_photo_ids=[PHOTO_C], primary_analysis_id=SHADOW_ANALYSIS_ID)
    ep3 = _episode(episode_id="44444444-4444-4444-8444-444444444444", sampled_photo_ids=[], primary_analysis_id=None)
    sb.on("eating_episodes", "select", Result(data=[ep1, ep2, ep3]))
    sb.on("photos", "select", _photos_by_id)
    one_item = {**PARSED, "items": [ITEM_A]}
    sb.on("episode_analyses", "select", lambda q: Result(data=[
        _analysis(), _analysis(SHADOW_ANALYSIS_ID, parsed=one_item),
    ]))
    signer = sb.storage.from_.return_value.create_signed_urls
    signer.side_effect = lambda paths, ttl: _signed(paths)

    response = client.get("/api/v1/episodes", params={"state": "analyzed", "limit": 5}, headers=_auth())

    assert response.status_code == 200, response.text
    episodes = response.json()["episodes"]
    assert [e["id"] for e in episodes] == [ep1["id"], ep2["id"], ep3["id"]]

    # Scoped to the caller, filtered by state, limited.
    listing = sb.one("eating_episodes", "select")
    assert listing.eq("user_id") == USER_ID
    assert listing.eq("state") == "analyzed"
    assert listing.filter("limit") == (5,)

    # One batch signing call over the first sampled frame of each episode
    # that has one; the episode without sampled frames is skipped.
    signer.assert_called_once()
    paths, ttl = signer.call_args.args
    assert sorted(paths) == sorted([PHOTO_ROWS[PHOTO_A]["storage_path"], PHOTO_ROWS[PHOTO_C]["storage_path"]])
    assert ttl == 3600
    assert episodes[0]["thumbnail_url"] == f"https://signed.example/{PHOTO_ROWS[PHOTO_A]['storage_path']}?token=x"
    assert episodes[1]["thumbnail_url"] == f"https://signed.example/{PHOTO_ROWS[PHOTO_C]['storage_path']}?token=x"
    assert episodes[2]["thumbnail_url"] is None

    # item_count from each episode's primary analysis, fetched in one query.
    analyses_query = sb.one("episode_analyses", "select")
    assert sorted(analyses_query.filter("in_")[1]) == sorted([ANALYSIS_ID, SHADOW_ANALYSIS_ID])
    assert [e["item_count"] for e in episodes] == [2, 1, 0]
    assert episodes[0]["wearer_eating"] is True
    assert episodes[0]["wearer_confidence"] == 0.9
    assert episodes[0]["frame_count"] == 9


def test_list_defaults_to_analyzed(sb):
    sb.on("eating_episodes", "select", Result(data=[]))
    response = client.get("/api/v1/episodes", headers=_auth())
    assert response.status_code == 200
    assert response.json() == {"episodes": []}
    assert sb.one("eating_episodes", "select").eq("state") == "analyzed"
    sb.storage.from_.return_value.create_signed_urls.assert_not_called()
    # Episodes are confidential data: the audit middleware logs the read.
    audit = sb.one("audit_log", "insert").payload
    assert (audit["user_id"], audit["action"], audit["table_name"]) == (USER_ID, "read", "episodes")


# --- detail -----------------------------------------------------------------------

def test_detail_404_for_another_users_episode(sb):
    sb.on("eating_episodes", "select", _owned_episode_responder(_episode(user_id=OTHER_USER_ID)))
    response = client.get(f"/api/v1/episodes/{EPISODE_ID}", headers=_auth())
    assert response.status_code == 404
    assert response.json() == {"error": "Episode not found"}
    query = sb.one("eating_episodes", "select")
    assert query.eq("id") == EPISODE_ID
    assert query.eq("user_id") == USER_ID
    assert sb.of("episode_analyses", "select") == []


def test_detail_422_on_non_uuid_id(sb):
    response = client.get("/api/v1/episodes/not-a-uuid", headers=_auth())
    assert response.status_code == 422
    assert sb.data_queries == []


def test_detail_returns_cart_from_primary_and_signed_frames_in_sampled_order(sb):
    # Sampled order deliberately differs from photo creation order and from
    # the order the photos query returns rows in.
    episode = _episode(sampled_photo_ids=[PHOTO_C, PHOTO_A, PHOTO_B])
    sb.on("eating_episodes", "select", _owned_episode_responder(episode))
    sb.on("photos", "select", lambda q: Result(data=[PHOTO_ROWS[PHOTO_A], PHOTO_ROWS[PHOTO_B], PHOTO_ROWS[PHOTO_C]]))
    shadow = _analysis(SHADOW_ANALYSIS_ID, provider="gemini", parsed=None, error="ReadTimeout", latency_ms=None, cost_usd=None)
    sb.on("episode_analyses", "select", Result(data=[_analysis(), shadow]))
    signer = sb.storage.from_.return_value.create_signed_urls
    signer.side_effect = lambda paths, ttl: _signed(paths)

    response = client.get(f"/api/v1/episodes/{EPISODE_ID}", headers=_auth())

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == EPISODE_ID
    assert body["state"] == "analyzed"
    assert body["item_count"] == 2

    frames = body["frames"]
    assert [f["photo_id"] for f in frames] == [PHOTO_C, PHOTO_A, PHOTO_B]
    assert [f["taken_at"] for f in frames] == [PHOTO_ROWS[p]["created_at"] for p in (PHOTO_C, PHOTO_A, PHOTO_B)]
    assert [f["url"] for f in frames] == [
        f"https://signed.example/{PHOTO_ROWS[p]['storage_path']}?token=x" for p in (PHOTO_C, PHOTO_A, PHOTO_B)
    ]
    signer.assert_called_once()
    assert signer.call_args.args == ([PHOTO_ROWS[p]["storage_path"] for p in (PHOTO_C, PHOTO_A, PHOTO_B)], 3600)
    assert body["thumbnail_url"] == frames[0]["url"]

    cart = body["cart"]
    assert [c["index"] for c in cart] == [0, 1]
    assert cart[0]["dish_name"] == "Chicken burrito"
    assert cart[0]["consumed_fraction"] == 0.75
    assert cart[0]["nutrition_full_portion"] == FULL_A
    assert cart[0]["nutrition_consumed"] == derive_consumed(FULL_A, 0.75)
    assert cart[1]["brand"] == "Coca-Cola"
    assert cart[1]["is_liquid"] is True
    assert cart[1]["detection_method"] == "packaged_brand"

    assert body["wearer_evidence"] == PARSED["wearer_evidence"]
    assert body["episode_notes"] == "lunch"
    assert body["provider"] == "openai"
    assert body["model"] == "gpt-4o"
    assert body["prompt_version"] == PROMPT_VERSION

    analyses = body["analyses"]
    assert [a["provider"] for a in analyses] == ["openai", "gemini"]
    assert analyses[0] == {
        "id": ANALYSIS_ID, "provider": "openai", "model": "gpt-4o", "prompt_version": PROMPT_VERSION,
        "latency_ms": 4200, "cost_usd": 0.0123, "wearer_eating": True, "item_count": 2, "error": None,
    }
    assert analyses[1]["error"] == "ReadTimeout"
    assert analyses[1]["item_count"] == 0
    assert analyses[1]["wearer_eating"] is None


def test_detail_confirmation_is_null_when_not_yet_confirmed(sb):
    episode = _episode()
    sb.on("eating_episodes", "select", _owned_episode_responder(episode))
    sb.on("photos", "select", _photos_by_id)
    sb.on("episode_analyses", "select", Result(data=[_analysis()]))

    response = client.get(f"/api/v1/episodes/{EPISODE_ID}", headers=_auth())

    assert response.status_code == 200, response.text
    assert response.json()["confirmation"] is None


def test_detail_confirmation_is_populated_once_confirmed(sb):
    episode = _episode(state="confirmed", meal_id=MEAL_ID)
    sb.on("eating_episodes", "select", _owned_episode_responder(episode))
    sb.on("photos", "select", _photos_by_id)
    sb.on("episode_analyses", "select", Result(data=[_analysis()]))
    confirmation_row = {
        "final_items": [{
            "source": "model", "index": 0, "dish_name": "Chicken burrito", "brand": None,
            "consumed_fraction": 0.75, "model_consumed_fraction": 0.75,
            "nutrition_consumed": derive_consumed(FULL_A, 0.75), "detection_method": "visual_estimate",
        }],
        "removed_item_indexes": [1],
        "adjusted": True,
        "dismiss_reason": None,
        "confirmed_at": "2026-09-19T12:30:00+00:00",
    }
    sb.on("episode_confirmations", "select", Result(data=[confirmation_row]))

    response = client.get(f"/api/v1/episodes/{EPISODE_ID}", headers=_auth())

    assert response.status_code == 200, response.text
    confirmation = response.json()["confirmation"]
    assert confirmation is not None
    assert confirmation["removed_item_indexes"] == [1]
    assert confirmation["adjusted"] is True
    assert confirmation["dismiss_reason"] is None
    assert confirmation["confirmed_at"] == "2026-09-19T12:30:00+00:00"
    assert confirmation["final_items"][0]["dish_name"] == "Chicken burrito"

    query = sb.one("episode_confirmations", "select")
    assert query.eq("episode_id") == EPISODE_ID


def test_detail_without_signing_still_returns_cart(sb):
    episode = _episode()
    sb.on("eating_episodes", "select", _owned_episode_responder(episode))
    sb.on("photos", "select", _photos_by_id)
    sb.on("episode_analyses", "select", Result(data=[_analysis()]))
    sb.storage.from_.return_value.create_signed_urls.side_effect = RuntimeError("storage down")

    response = client.get(f"/api/v1/episodes/{EPISODE_ID}", headers=_auth())
    assert response.status_code == 200, response.text
    body = response.json()
    assert [f["url"] for f in body["frames"]] == [None, None, None]
    assert len(body["cart"]) == 2


# --- confirm ----------------------------------------------------------------------
# Confirm is the review/edit of an auto-logged meal: it writes the cart onto
# the episode's meal via meal_state.log_episode_meal, transitions to
# confirmed and upserts the one confirmation row. It may be repeated.

REFRESH = "app.services.meal_state.refresh_daily"


def _confirm(body: dict, client_=client):
    return client_.post(f"/api/v1/episodes/{EPISODE_ID}/confirm", json=body, headers=_auth())


def test_confirm_without_auto_logged_meal_creates_links_and_confirms(sb):
    episode = _episode()
    _wire_confirm(sb, episode)
    body = {"items": [{"index": 0, "keep": True}, {"index": 1, "keep": True}], "added_items": []}

    with patch(REFRESH) as refresh:
        response = _confirm(body)

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "confirmed", "meal_id": MEAL_ID, "kept": 2}

    meal = sb.one("meals", "insert").payload
    assert meal == {
        "user_id": USER_ID,
        "state": "closed",
        "source": "necklace",
        "started_at": episode["opened_at"],
        "closed_at": episode["closed_at"],
    }

    items = [q.payload for q in sb.of("meal_items", "insert")]
    assert [i["meal_id"] for i in items] == [MEAL_ID, MEAL_ID]
    assert [i["dish_name"] for i in items] == ["Chicken burrito", "Coca-Cola"]
    assert [i["portion_eaten_percent"] for i in items] == [75, 50]
    consumed_a = derive_consumed(FULL_A, 0.75)
    for key in ("calories", "protein_g", "carbs_g", "fat_g", "fiber_g", "sugar_g", "sodium_mg", "water_ml"):
        assert items[0][key] == consumed_a[key]
    assert items[0]["portion_size"] == "one plate"
    assert items[0]["confidence"] == pytest.approx(0.8)
    assert items[1]["brand"] == "Coca-Cola"
    assert items[1]["is_liquid"] is True
    assert items[1]["confidence"] == pytest.approx(0.6)
    assert items[1]["detection_method"] == "packaged_brand"

    totals_update = sb.one("meals", "update")
    assert totals_update.eq("id") == MEAL_ID
    assert totals_update.payload == {"total_calories": 375, "total_protein_g": 22, "total_carbs_g": 45, "total_fat_g": 11}

    link, transition = sb.of("eating_episodes", "update")
    assert link.payload == {"meal_id": MEAL_ID}
    assert link.filter("is_") == ("meal_id", "null")
    assert sorted(link.filter("in_")[1]) == ["analyzed", "confirmed"]
    photos_link = sb.one("photos", "update")
    assert photos_link.payload == {"meal_id": MEAL_ID}
    assert photos_link.eq("episode_id") == EPISODE_ID
    assert transition.payload == {"state": "confirmed"}
    assert sorted(transition.filter("in_")[1]) == ["analyzed", "confirmed"]

    confirmation = sb.one("episode_confirmations", "upsert")
    assert confirmation.filters[0][2] == {"on_conflict": "episode_id"}
    payload = dict(confirmation.payload)
    assert payload.pop("confirmed_at")
    assert payload == {
        "episode_id": EPISODE_ID,
        "user_id": USER_ID,
        "analysis_id": ANALYSIS_ID,
        "final_items": [
            {
                "source": "model", "index": 0, "dish_name": "Chicken burrito", "brand": None,
                "consumed_fraction": 0.75, "model_consumed_fraction": 0.75,
                "nutrition_consumed": derive_consumed(FULL_A, 0.75), "detection_method": "visual_estimate", "grams": None, "nutrition_source": None, "food_ref_id": None,
            },
            {
                "source": "model", "index": 1, "dish_name": "Coca-Cola", "brand": "Coca-Cola",
                "consumed_fraction": 0.5, "model_consumed_fraction": 0.5,
                "nutrition_consumed": derive_consumed(FULL_B, 0.5), "detection_method": "packaged_brand", "grams": None, "nutrition_source": None, "food_ref_id": None,
            },
        ],
        "removed_item_indexes": [],
        "adjusted": False,
        "dismiss_reason": None,
    }
    # The confirmation is written only after the transition landed.
    assert sb.queries.index(confirmation) > sb.queries.index(transition)
    refresh.assert_called_once_with(USER_ID, date(2026, 9, 19))


def test_confirm_replaces_auto_logged_items_without_adding_a_meal(sb):
    _wire_confirm(sb, _episode(meal_id=MEAL_ID))
    sb.on("meal_items", "insert", lambda q: Result(data=[{"id": f"new-{q.payload['dish_name']}"}]))
    body = {"items": [{"index": 0, "keep": True, "consumed_fraction": 1.0}, {"index": 1, "keep": False}]}

    with patch(REFRESH) as refresh:
        response = _confirm(body)

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "confirmed", "meal_id": MEAL_ID, "kept": 1}
    assert sb.of("meals", "insert") == []
    assert [q.payload["dish_name"] for q in sb.of("meal_items", "insert")] == ["Chicken burrito"]
    assert sb.one("meal_items", "insert").payload["calories"] == FULL_A["calories"]
    # Old rows are removed by id, after the new ones went in.
    delete = sb.one("meal_items", "delete")
    assert delete.filter("in_") == ("id", OLD_ITEM_IDS)
    assert sb.queries.index(delete) > sb.queries.index(sb.one("meal_items", "insert"))
    totals, close_live = sb.of("meals", "update")
    assert totals.eq("id") == MEAL_ID and "total_calories" in totals.payload
    # A still-active live meal is closed; already-closed meals are untouched.
    assert close_live.eq("id") == MEAL_ID and close_live.eq("state") == "active"
    assert close_live.payload["state"] == "closed"
    # No re-link, no photo update: the meal id never changes.
    assert [q.payload for q in sb.of("eating_episodes", "update")] == [{"state": "confirmed"}]
    assert sb.of("photos", "update") == []
    refresh.assert_called_once_with(USER_ID, date(2026, 9, 19))


def test_reconfirm_of_confirmed_episode_edits_the_same_meal(sb):
    _wire_confirm(sb, _episode(state="confirmed", meal_id=MEAL_ID))
    with patch(REFRESH):
        response = _confirm({"items": [{"index": 0, "keep": True, "dish_name": "Burrito bowl"}]})

    assert response.status_code == 200, response.text
    assert response.json()["meal_id"] == MEAL_ID
    assert sb.of("meals", "insert") == []
    assert sb.one("episode_confirmations", "upsert").payload["adjusted"] is True


def test_confirm_with_override_is_adjusted_and_rederives_nutrition(sb):
    _wire_confirm(sb, _episode())
    body = {
        "items": [
            {"index": 0, "keep": True, "consumed_fraction": 1.0, "dish_name": "Chicken burrito bowl"},
            {"index": 1, "keep": False},
        ],
    }

    with patch(REFRESH):
        response = _confirm(body)

    assert response.status_code == 200, response.text
    assert response.json()["kept"] == 1
    confirmation = sb.one("episode_confirmations", "upsert").payload
    assert confirmation["adjusted"] is True
    assert confirmation["removed_item_indexes"] == [1]
    assert confirmation["final_items"] == [{
        "source": "model", "index": 0, "dish_name": "Chicken burrito bowl", "brand": None,
        "consumed_fraction": 1.0, "model_consumed_fraction": 0.75,
        "nutrition_consumed": FULL_A, "detection_method": "visual_estimate", "grams": None, "nutrition_source": "vlm_estimate", "food_ref_id": None,
    }]
    items = [q.payload for q in sb.of("meal_items", "insert")]
    assert len(items) == 1
    assert items[0]["dish_name"] == "Chicken burrito bowl"
    assert items[0]["portion_eaten_percent"] == 100
    assert items[0]["calories"] == FULL_A["calories"]
    assert items[0]["sodium_mg"] == FULL_A["sodium_mg"]


def test_confirm_regrounds_edited_grams_and_added_names(sb, monkeypatch):
    from app.services import nutrition_lookup
    banana = {"id": "ref-banana", "source": "usda_fndds", "name": "Banana, raw", "similarity": 0.8,
              "calories": 89, "protein_g": 1, "carbs_g": 23, "fat_g": 0, "portions": [{"desc": "1 medium", "grams": 118}]}
    monkeypatch.setattr(nutrition_lookup, "embed_texts", lambda texts: [[float("banana" in t)] for t in texts])
    monkeypatch.setattr(nutrition_lookup, "match_food", lambda v, brand=None, k=5: [banana] if v == [1.0] and not brand else [])
    parsed = {**PARSED, "items": [dict(PARSED["items"][0], portion_grams_start=300), PARSED["items"][1]]}
    _wire_confirm(sb, _episode(), _analysis(parsed=parsed))
    body = {
        # no reference row for the burrito -> the model's numbers scale with grams
        "items": [{"index": 0, "keep": True, "consumed_fraction": 1.0, "grams": 600}, {"index": 1, "keep": False}],
        "added_items": [{"dish_name": "banana", "consumed_fraction": 1.0}],
    }

    with patch(REFRESH):
        response = _confirm(body)

    assert response.status_code == 200, response.text
    burrito, added = [q.payload for q in sb.of("meal_items", "insert")]
    assert burrito["calories"] == FULL_A["calories"] * 2 and burrito["grams"] == 600  # model said 300 g
    assert burrito["nutrition_source"] == "vlm_estimate"
    assert added["calories"] == 105 and added["nutrition_source"] == "usda_fndds" and added["food_ref_id"] == "ref-banana"


def test_confirm_with_added_items_writes_user_sourced_manual_items(sb):
    _wire_confirm(sb, _episode())
    body = {
        "items": [{"index": 0, "keep": True}, {"index": 1, "keep": True}],
        "added_items": [{"dish_name": "Side salad", "consumed_fraction": 0.5, "calories": 120, "protein_g": 3, "carbs_g": 10, "fat_g": 7}],
    }

    with patch(REFRESH):
        response = _confirm(body)

    assert response.status_code == 200, response.text
    assert response.json()["kept"] == 3
    confirmation = sb.one("episode_confirmations", "upsert").payload
    assert confirmation["adjusted"] is True
    assert confirmation["final_items"][2] == {
        "source": "user", "index": None, "dish_name": "Side salad", "brand": None,
        "consumed_fraction": 0.5, "model_consumed_fraction": None,
        "nutrition_consumed": {"calories": 120, "protein_g": 3, "carbs_g": 10, "fat_g": 7, "fiber_g": 0, "sugar_g": 0, "sodium_mg": 0, "water_ml": 0},
        "detection_method": "manual", "grams": None, "nutrition_source": "manual", "food_ref_id": None,
    }
    added = [q.payload for q in sb.of("meal_items", "insert")][2]
    assert added["detection_method"] == "manual"
    assert added["portion_eaten_percent"] == 50
    # User macros are consumed values: stored as given, not scaled by the fraction.
    assert (added["calories"], added["protein_g"], added["carbs_g"], added["fat_g"]) == (120, 3, 10, 7)
    assert added["confidence"] == pytest.approx(1.0)
    assert added["is_liquid"] is False


def test_confirm_all_removed_and_nothing_added_is_422_dismiss_instead(sb):
    # "I ate nothing" is a dismissal, not a confirmation with an empty cart.
    _wire_confirm(sb, _episode())
    with patch(REFRESH) as refresh:
        response = _confirm({"items": [{"index": 0, "keep": False}, {"index": 1, "keep": False}]})

    assert response.status_code == 422, response.text
    assert response.json() == {"error": "Nothing to confirm — dismiss instead"}
    assert [q for q in sb.data_queries if q.op != "select"] == []
    refresh.assert_not_called()


def test_confirm_empty_cart_with_no_added_items_is_422(sb):
    _wire_confirm(sb, _episode(), analysis=_analysis(parsed={**PARSED, "items": []}))
    response = _confirm({"items": []})
    assert response.status_code == 422
    assert response.json() == {"error": "Nothing to confirm — dismiss instead"}
    assert sb.of("episode_confirmations", "upsert") == []


def test_confirm_all_removed_but_one_added_still_confirms(sb):
    _wire_confirm(sb, _episode())
    body = {
        "items": [{"index": 0, "keep": False}, {"index": 1, "keep": False}],
        "added_items": [{"dish_name": "Apple", "consumed_fraction": 1.0, "calories": 95}],
    }
    with patch(REFRESH):
        response = _confirm(body)

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "confirmed", "meal_id": MEAL_ID, "kept": 1}
    confirmation = sb.one("episode_confirmations", "upsert").payload
    assert confirmation["removed_item_indexes"] == [0, 1]
    assert [f["source"] for f in confirmation["final_items"]] == ["user"]
    assert [q.payload["dish_name"] for q in sb.of("meal_items", "insert")] == ["Apple"]


def test_confirm_fraction_equal_to_snapped_model_value_is_not_adjusted(sb):
    # The cart pre-selects the nearest step to the model's fraction; the
    # wearer submitting that step is acceptance, not a correction.
    item = _item("Chicken burrito", 0.62, FULL_A)
    _wire_confirm(sb, _episode(), analysis=_analysis(parsed={**PARSED, "items": [item]}))
    with patch(REFRESH):
        response = _confirm({"items": [{"index": 0, "keep": True, "consumed_fraction": 0.5}]})

    assert response.status_code == 200, response.text
    confirmation = sb.one("episode_confirmations", "upsert").payload
    assert confirmation["adjusted"] is False
    final = confirmation["final_items"][0]
    assert final["consumed_fraction"] == 0.5
    assert final["model_consumed_fraction"] == 0.62          # stored unsnapped
    assert final["nutrition_consumed"] == derive_consumed(FULL_A, 0.5)


def test_confirm_fraction_off_the_snapped_step_is_adjusted(sb):
    item = _item("Chicken burrito", 0.62, FULL_A)
    _wire_confirm(sb, _episode(), analysis=_analysis(parsed={**PARSED, "items": [item]}))
    with patch(REFRESH):
        response = _confirm({"items": [{"index": 0, "keep": True, "consumed_fraction": 0.75}]})

    assert response.status_code == 200, response.text
    confirmation = sb.one("episode_confirmations", "upsert").payload
    assert confirmation["adjusted"] is True
    assert confirmation["final_items"][0]["model_consumed_fraction"] == 0.62


def test_confirm_untouched_cart_with_unsnapped_model_fraction_is_not_adjusted(sb):
    item = _item("Chicken burrito", 0.62, FULL_A)
    _wire_confirm(sb, _episode(), analysis=_analysis(parsed={**PARSED, "items": [item]}))
    with patch(REFRESH):
        response = _confirm({"items": []})

    assert response.status_code == 200, response.text
    confirmation = sb.one("episode_confirmations", "upsert").payload
    assert confirmation["adjusted"] is False
    assert confirmation["final_items"][0]["consumed_fraction"] == 0.62


def test_confirm_409_when_not_confirmable(sb):
    for state in ("closed", "open", "dismissed"):
        sb.queries.clear()
        _wire_confirm(sb, _episode(state=state))
        response = _confirm({"items": []})
        assert response.status_code == 409, state
        assert response.json() == {"error": "Episode is not in a confirmable state"}
        assert [q for q in sb.data_queries if q.op != "select"] == [], state


def test_confirm_404_for_another_users_episode(sb):
    _wire_confirm(sb, _episode(user_id=OTHER_USER_ID))
    response = _confirm({"items": []})
    assert response.status_code == 404
    assert sb.of("episode_confirmations", "upsert") == []


def test_confirm_422_on_fraction_out_of_range(sb):
    _wire_confirm(sb, _episode())
    response = _confirm({"items": [{"index": 0, "keep": True, "consumed_fraction": 1.5}]})
    assert response.status_code == 422
    assert sb.data_queries == []


def test_confirm_422_on_index_out_of_range(sb):
    _wire_confirm(sb, _episode())
    response = _confirm({"items": [{"index": 5, "keep": True}]})
    assert response.status_code == 422
    assert response.json() == {"error": "Item index out of range"}
    assert sb.of("meals", "insert") == []


def test_confirm_409_and_meal_soft_deleted_when_link_loses_race(sb):
    # Dismissed (or linked by another request) between our read and the link.
    _wire_confirm(sb, _episode(), update_data=[])
    with patch(REFRESH) as refresh:
        response = _confirm({"items": [{"index": 0, "keep": True}]})

    assert response.status_code == 409
    assert response.json() == {"error": "Episode is not in a confirmable state"}
    deletes = [q for q in sb.of("meals", "update") if "deleted_at" in q.payload]
    assert [q.eq("id") for q in deletes] == [MEAL_ID]
    assert sb.of("photos", "update") == []
    assert sb.of("episode_confirmations", "upsert") == []
    refresh.assert_not_called()


def test_confirm_409_without_confirmation_when_transition_loses_race(sb):
    _wire_confirm(sb, _episode(meal_id=MEAL_ID), update_data=[])
    with patch(REFRESH):
        response = _confirm({"items": [{"index": 0, "keep": True}]})
    assert response.status_code == 409
    # A dismissal's ground-truth row is never overwritten by a lost confirm.
    assert sb.of("episode_confirmations", "upsert") == []


def test_confirm_soft_deletes_new_meal_when_item_insert_fails(sb):
    _wire_confirm(sb, _episode())

    def boom(query):
        raise RuntimeError("meal_items insert failed")

    sb.on("meal_items", "insert", boom)
    with patch(REFRESH) as refresh:
        response = _confirm({"items": [{"index": 0, "keep": True}]}, client_=error_client)

    assert response.status_code == 500
    assert response.json() == {"error": "Internal server error"}
    deletes = [q for q in sb.of("meals", "update") if "deleted_at" in q.payload]
    assert [q.eq("id") for q in deletes] == [MEAL_ID]
    assert sb.of("eating_episodes", "update") == []
    assert sb.of("episode_confirmations", "upsert") == []
    refresh.assert_not_called()


def test_confirm_edit_keeps_old_items_when_new_insert_fails(sb):
    _wire_confirm(sb, _episode(meal_id=MEAL_ID))
    inserted = []

    def second_fails(query):
        if inserted:
            raise RuntimeError("meal_items insert failed")
        inserted.append(1)
        return Result(data=[{"id": "new-1"}])

    sb.on("meal_items", "insert", second_fails)
    response = _confirm({"items": [{"index": 0, "keep": True}, {"index": 1, "keep": True}]}, client_=error_client)

    assert response.status_code == 500
    # Only the row this call added is removed; the old items stay.
    assert [q.filter("in_") for q in sb.of("meal_items", "delete")] == [("id", ["new-1"])]
    assert [q for q in sb.of("meals", "update") if "deleted_at" in q.payload] == []


# --- dismiss ----------------------------------------------------------------------

def _wire_dismiss(sb: FakeSupabase, episode: dict):
    sb.on("eating_episodes", "select", _owned_episode_responder(episode))
    sb.on("episode_analyses", "select", Result(data=[_analysis()]))
    sb.on("eating_episodes", "update", lambda q: Result(data=[{**episode, **q.payload}]))


def test_dismiss_writes_reason_and_transitions(sb):
    _wire_dismiss(sb, _episode())

    response = client.post(f"/api/v1/episodes/{EPISODE_ID}/dismiss", json={"reason": "false_positive"}, headers=_auth())

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "dismissed"}
    confirmation = dict(sb.one("episode_confirmations", "upsert").payload)
    assert confirmation.pop("confirmed_at")
    assert confirmation == {
        "episode_id": EPISODE_ID,
        "user_id": USER_ID,
        "analysis_id": ANALYSIS_ID,
        "final_items": [],
        "removed_item_indexes": [0, 1],
        "adjusted": True,
        "dismiss_reason": "false_positive",
    }
    transition = sb.one("eating_episodes", "update")
    assert transition.payload == {"state": "dismissed"}
    assert transition.eq("id") == EPISODE_ID
    assert sorted(transition.filter("in_")[1]) == ["analyzed", "closed", "confirmed"]
    assert sb.of("meals", "insert") == []
    assert sb.of("meals", "update") == []


def test_dismiss_soft_deletes_auto_logged_meal_and_refreshes_its_day(sb):
    _wire_dismiss(sb, _episode(meal_id=MEAL_ID))

    with patch(REFRESH) as refresh:
        response = client.post(f"/api/v1/episodes/{EPISODE_ID}/dismiss", json={"reason": "not_eating"}, headers=_auth())

    assert response.status_code == 200, response.text
    delete = sb.one("meals", "update")
    assert delete.eq("id") == MEAL_ID
    assert "deleted_at" in delete.payload
    refresh.assert_called_once_with(USER_ID, date(2026, 9, 19))


def test_dismiss_of_confirmed_episode_removes_its_meal(sb):
    _wire_dismiss(sb, _episode(state="confirmed", meal_id=MEAL_ID))
    with patch(REFRESH):
        response = client.post(f"/api/v1/episodes/{EPISODE_ID}/dismiss", json={}, headers=_auth())
    assert response.status_code == 200, response.text
    assert sb.one("meals", "update").eq("id") == MEAL_ID
    assert sb.one("episode_confirmations", "upsert").payload["dismiss_reason"] == "not_eating"


def test_dismiss_defaults_reason_and_allows_closed_without_analysis(sb):
    episode = _episode(state="closed", primary_analysis_id=None)
    sb.on("eating_episodes", "select", _owned_episode_responder(episode))
    sb.on("eating_episodes", "update", lambda q: Result(data=[{**episode, **q.payload}]))

    response = client.post(f"/api/v1/episodes/{EPISODE_ID}/dismiss", json={}, headers=_auth())

    assert response.status_code == 200, response.text
    confirmation = sb.one("episode_confirmations", "upsert").payload
    assert confirmation["dismiss_reason"] == "not_eating"
    assert confirmation["analysis_id"] is None
    assert confirmation["removed_item_indexes"] == []
    assert sb.of("episode_analyses", "select") == []


def test_dismiss_409_from_open_or_dismissed(sb):
    for state in ("open", "dismissed"):
        sb.queries.clear()
        sb.on("eating_episodes", "select", _owned_episode_responder(_episode(state=state)))
        response = client.post(f"/api/v1/episodes/{EPISODE_ID}/dismiss", json={"reason": "other"}, headers=_auth())
        assert response.status_code == 409, state
        assert response.json() == {"error": "Episode is not in a dismissable state"}
        assert sb.of("episode_confirmations", "upsert") == []


def test_dismiss_writes_no_confirmation_when_transition_raises(sb):
    _wire_dismiss(sb, _episode(meal_id=MEAL_ID))

    def boom(query):
        raise RuntimeError("update failed")

    sb.on("eating_episodes", "update", boom)
    response = error_client.post(f"/api/v1/episodes/{EPISODE_ID}/dismiss", json={"reason": "other"}, headers=_auth())

    assert response.status_code == 500
    assert sb.of("episode_confirmations", "upsert") == []
    assert sb.of("meals", "update") == []


def test_dismiss_422_on_unknown_reason(sb):
    response = client.post(f"/api/v1/episodes/{EPISODE_ID}/dismiss", json={"reason": "bored"}, headers=_auth())
    assert response.status_code == 422


# --- auto-log (finalize) ------------------------------------------------------------
# finalize_episode -> log_episode_meal against the same recording fake.

def _wire_finalize(sb: FakeSupabase, episode_state: dict, analysis):
    """closed episode with 4 sampled frames; analyzed update echoes the row."""
    from app.services import episodes as svc
    sb.on("eating_episodes", "select", lambda q: Result(data=[episode_state["row"]]))

    def update(q):
        row = episode_state["row"]
        if "state" in q.payload or "analysis_attempts" in q.payload or "sampled_photo_ids" in q.payload:
            if q.eq("state") not in (None, row["state"]):
                return Result(data=[])
            if q.eq("analysis_attempts") not in (None, row["analysis_attempts"]):
                return Result(data=[])
        if "meal_id" in q.payload and row.get("meal_id") is not None:
            return Result(data=[])  # link is conditional on meal_id is null
        episode_state["row"] = {**row, **q.payload}
        return Result(data=[episode_state["row"]])

    sb.on("eating_episodes", "update", update)
    sb.on("photos", "select", lambda q: Result(data=[
        {"id": pid, "sharpness": 1.0, "storage_path": f"{USER_ID}/{pid}.webp", "created_at": "2026-09-19T12:00:00+00:00"}
        for pid in ("p1", "p2", "p3", "p4")
    ]))
    sb.on("episode_analyses", "insert", Result(data=[{"id": ANALYSIS_ID}]))
    sb.on("meals", "insert", Result(data=[{"id": MEAL_ID}]))
    sb.on("meal_items", "select", _meal_items_select)
    return svc


def _verdict(**overrides):
    from app.services.episode_analysis import EpisodeAnalysis
    fields = dict(PARSED, provider="openai", model="gpt-4o", raw_text="{}", latency_ms=1)
    fields.update(overrides)
    return EpisodeAnalysis(**fields)


def _finalize(svc, verdict):
    with patch.object(settings, "analysis_providers", "openai"), patch(REFRESH) as refresh:
        result = svc.finalize_episode(EPISODE_ID, run_analysis=lambda frames, providers, total, brand_hint=None: {"openai": verdict})
    return result, refresh


def test_finalize_auto_logs_exactly_one_meal_without_confirmation(sb):
    state = {"row": _episode(state="closed", primary_analysis_id=None, frame_count=4, analysis_attempts=0)}
    svc = _wire_finalize(sb, state, None)

    result, refresh = _finalize(svc, _verdict())

    assert result["state"] == "analyzed"
    assert result["meal_id"] == MEAL_ID
    assert len(sb.of("meals", "insert")) == 1
    items = [q.payload for q in sb.of("meal_items", "insert")]
    assert [i["dish_name"] for i in items] == ["Chicken burrito", "Coca-Cola"]
    assert items[0]["calories"] == derive_consumed(FULL_A, 0.75)["calories"]
    assert items[0]["portion_eaten_percent"] == 75
    assert state["row"]["meal_id"] == MEAL_ID
    assert sb.one("photos", "update").payload == {"meal_id": MEAL_ID}
    # Auto-log is not ground truth: no confirmation row, state stays analyzed.
    assert [q for q in sb.queries if q.table == "episode_confirmations"] == []
    assert state["row"]["state"] == "analyzed"
    refresh.assert_called_once_with(USER_ID, date(2026, 9, 19))


USDA_BURRITO = {"id": "ref-1", "source": "usda_fndds", "name": "Burrito, chicken", "similarity": 0.9,
                "calories": 200, "protein_g": 10, "carbs_g": 20, "fat_g": 8, "portions": []}


def test_finalize_grounds_items_in_food_reference_before_auto_log(sb, monkeypatch):
    from app.services import nutrition_lookup
    monkeypatch.setattr(nutrition_lookup, "match_food",
                        lambda v, brand=None, k=5: [] if brand else [USDA_BURRITO])
    state = {"row": _episode(state="closed", primary_analysis_id=None, frame_count=4, analysis_attempts=0,
                             brand_hint=None)}
    svc = _wire_finalize(sb, state, None)
    items = [dict(PARSED["items"][0], portion_grams_start=300, consumed_fraction=0.5)]

    _finalize(svc, _verdict(items=items))

    [row] = [q.payload for q in sb.of("meal_items", "insert")]
    assert row["nutrition_source"] == "usda_fndds" and row["food_ref_id"] == "ref-1"
    assert row["calories"] == 300  # 200/100 g x 300 g x 0.5 eaten
    assert row["grams"] == 150
    stored = sb.one("episode_analyses", "insert").payload["parsed"]["items"][0]
    assert stored["nutrition_full_portion"]["calories"] == 600 and stored["nutrition_source"] == "usda_fndds"


def test_refinalize_does_not_duplicate_the_meal(sb):
    state = {"row": _episode(state="closed", primary_analysis_id=None, frame_count=4, analysis_attempts=0)}
    svc = _wire_finalize(sb, state, None)
    _finalize(svc, _verdict())

    second, _ = _finalize(svc, _verdict())

    assert second is None  # no longer closed: finalize is a no-op
    assert len(sb.of("meals", "insert")) == 1


def test_finalize_does_not_auto_log_when_wearer_not_eating_or_no_items(sb):
    for verdict in (_verdict(wearer_eating=False), _verdict(items=[])):
        sb.queries.clear()
        state = {"row": _episode(state="closed", primary_analysis_id=None, frame_count=4, analysis_attempts=0)}
        svc = _wire_finalize(sb, state, None)
        result, _ = _finalize(svc, verdict)
        assert result["state"] == "analyzed"
        assert sb.of("meals", "insert") == []


def test_finalize_stays_analyzed_without_meal_when_auto_log_fails(sb):
    state = {"row": _episode(state="closed", primary_analysis_id=None, frame_count=4, analysis_attempts=0)}
    svc = _wire_finalize(sb, state, None)

    def boom(query):
        raise RuntimeError("meal_items insert failed")

    sb.on("meal_items", "insert", boom)
    result, _ = _finalize(svc, _verdict())

    assert result["state"] == "analyzed"
    assert result.get("meal_id") is None
    # two attempts, each cleaning up its partial meal
    assert [q.eq("id") for q in sb.of("meals", "update") if "deleted_at" in q.payload] == [MEAL_ID, MEAL_ID]


# --- meals: date filter + manual edit -------------------------------------------------

def test_meals_by_local_day_embeds_episode(sb):
    sb.on("meals", "select", Result(data=[
        {"id": MEAL_ID, "started_at": "2026-09-20T02:00:00+00:00", "meal_items": [], "eating_episodes": [{"id": EPISODE_ID, "state": "analyzed"}], "photos": [{"storage_path": "u/p1.jpg"}]},
        {"id": "manual-1", "started_at": "2026-09-19T20:00:00+00:00", "meal_items": [], "eating_episodes": []},
    ]))
    sb.storage.from_.return_value.create_signed_urls.side_effect = lambda paths, ttl: _signed(paths)
    response = client.get("/api/v1/meals?date=2026-09-19&tz=America/Los_Angeles", headers=_auth())

    assert response.status_code == 200, response.text
    meals = response.json()["meals"]
    assert [m["episode"] for m in meals] == [{"id": EPISODE_ID, "state": "analyzed"}, None]
    assert all("eating_episodes" not in m and "photos" not in m for m in meals)
    assert [m["thumbnail_url"] is None for m in meals] == [False, True]
    query = sb.one("meals", "select")
    assert "eating_episodes(id, state)" in query.payload[0]
    # PDT is UTC-7: the local day is [07:00Z, next day 07:00Z).
    assert query.filter("gte") == ("started_at", "2026-09-19T07:00:00+00:00")
    assert query.filter("lt") == ("started_at", "2026-09-20T07:00:00+00:00")


def test_meals_unknown_tz_is_422(sb):
    response = client.get("/api/v1/meals?date=2026-09-19&tz=Mars/Base", headers=_auth())
    assert response.status_code == 422


# --- meals/today: the user's local day, water and liquids -------------------------------

NOW = datetime(2026, 9, 20, 6, 45, tzinfo=timezone.utc)  # 23:45 on 19 Sep in Los Angeles (PDT, UTC-7)
GOALS = {"calorie_goal": 2000, "protein_goal_g": 150, "carb_goal_g": 200, "fat_goal_g": 65}


class _Now(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


def _today_meal(meal_id: str, started_at: str, *items: dict) -> dict:
    return {"id": meal_id, "started_at": started_at, "meal_items": list(items)}


def _wire_today(sb, *meals: dict):
    """The profile's goals, and the meals inside the started_at window the router asks for."""
    sb.on("profiles", "select", Result(data=GOALS))
    sb.on("meals", "select", lambda q: Result(data=[m for m in meals if q.filter("gte")[1] <= m["started_at"] < q.filter("lt")[1]]))


def _get_today(query: str = ""):
    with patch("app.routers.meals.datetime", _Now):
        return client.get(f"/api/v1/meals/today{query}", headers=_auth())


# One evening seen from two zones: in Los Angeles "now" is still the 19th, in UTC it is the 20th.
BEFORE = _today_meal("before", "2026-09-19T06:59:00+00:00", {"calories": 900})  # 23:59 on the 18th in LA
MORNING = _today_meal("morning", "2026-09-19T15:00:00+00:00", {"calories": 300, "protein_g": 20, "carbs_g": 30, "fat_g": 10})  # 08:00 on the 19th in LA
LATE = _today_meal("late", "2026-09-20T06:30:00+00:00", {"calories": 200, "protein_g": 5, "carbs_g": 40, "fat_g": 2})  # 23:30 on the 19th in LA, already the 20th in UTC
AFTER = _today_meal("after", "2026-09-20T07:01:00+00:00", {"calories": 100, "protein_g": 1, "carbs_g": 20, "fat_g": 0})  # 00:01 on the 20th in LA


def test_meals_today_is_the_users_local_day(sb):
    _wire_today(sb, BEFORE, MORNING, LATE, AFTER)

    response = _get_today("?tz=America/Los_Angeles")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["date"] == "2026-09-19"
    # 23:30 local is already the 20th in UTC, but it still belongs to the local 19th.
    assert [m["id"] for m in body["meals"]] == ["morning", "late"]
    assert body["total_calories"] == 500
    query = sb.one("meals", "select")
    assert query.filter("gte") == ("started_at", "2026-09-19T07:00:00+00:00")
    assert query.filter("lt") == ("started_at", "2026-09-20T07:00:00+00:00")


def test_meals_today_without_tz_is_still_the_utc_day(sb):
    _wire_today(sb, BEFORE, MORNING, LATE, AFTER)

    response = _get_today()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["date"] == "2026-09-20"
    assert [m["id"] for m in body["meals"]] == ["late", "after"]
    assert (body["total_calories"], body["total_protein_g"], body["total_carbs_g"], body["total_fat_g"]) == (300, 6, 60, 2)
    assert GOALS.items() <= body["goals"].items()
    query = sb.one("meals", "select")
    window = [datetime.fromisoformat(query.filter(op)[1]) for op in ("gte", "lt")]
    assert window == [datetime(2026, 9, 20, tzinfo=timezone.utc), datetime(2026, 9, 21, tzinfo=timezone.utc)]
    assert _get_today("?tz=UTC").json() == body


def test_meals_today_unknown_tz_is_422(sb):
    response = _get_today("?tz=Mars/Base")

    assert response.status_code == 422
    assert response.json() == {"error": "Unknown time zone"}
    assert sb.data_queries == []


def test_meals_today_water_counts_only_liquid_items(sb):
    _wire_today(sb, _today_meal(
        "drinks", "2026-09-20T01:00:00+00:00",
        {"dish_name": "Coca-Cola", "calories": 150, "water_ml": 330, "is_liquid": True},
        {"dish_name": "Banana", "calories": 105, "water_ml": 90, "is_liquid": False},  # a solid's moisture is not drinking water
        {"dish_name": "Coffee", "calories": 5, "water_ml": 240, "is_liquid": True},
    ))

    body = _get_today().json()

    assert body["total_water_ml"] == 570
    assert body["total_liquids"] == [
        {"name": "Coca-Cola", "water_ml": 330, "calories": 150},
        {"name": "Coffee", "water_ml": 240, "calories": 5},
    ]


def test_meals_today_on_an_empty_day_has_the_water_goal_and_no_water(sb):
    _wire_today(sb)

    body = _get_today().json()

    assert body["goals"] == {**GOALS, "water_goal_ml": 2000}
    assert (body["total_water_ml"], body["total_liquids"]) == (0, [])


def _wire_manual_meal(sb, linked: bool = False):
    sb.on("meals", "select", lambda q: Result(data=[{"id": MEAL_ID, "started_at": "2026-09-18T19:00:00+00:00"}] if q.eq("user_id") == USER_ID else []))
    sb.on("eating_episodes", "select", Result(data=[{"id": EPISODE_ID}] if linked else []))
    sb.on("meal_items", "select", _meal_items_select)


def test_put_meal_items_replaces_manual_meal_items_and_refreshes_its_day(sb):
    _wire_manual_meal(sb)
    body = {"items": [{"dish_name": "Oatmeal", "calories": 300, "protein_g": 10}, {"dish_name": "Coffee", "calories": 5, "is_liquid": True}]}

    with patch(REFRESH) as refresh:
        response = client.put(f"/api/v1/meals/{MEAL_ID}/items", json=body, headers=_auth())

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "updated", "meal_id": MEAL_ID, "items": 2}
    items = [q.payload for q in sb.of("meal_items", "insert")]
    assert [(i["dish_name"], i["calories"], i["detection_method"]) for i in items] == [("Oatmeal", 300, "manual"), ("Coffee", 5, "manual")]
    assert items[0]["confidence"] == pytest.approx(1.0)
    assert sb.one("meal_items", "delete").filter("in_") == ("id", OLD_ITEM_IDS)
    assert sb.of("meals", "insert") == []
    refresh.assert_called_once_with(USER_ID, date(2026, 9, 18))


def test_put_meal_items_404_for_another_users_meal(sb):
    _wire_manual_meal(sb)
    response = client.put(f"/api/v1/meals/{MEAL_ID}/items", json={"items": [{"dish_name": "x"}]}, headers=_auth(OTHER_USER_ID))
    assert response.status_code == 404
    assert sb.of("meal_items", "insert") == []


def test_put_meal_items_409_for_episode_meal(sb):
    _wire_manual_meal(sb, linked=True)
    response = client.put(f"/api/v1/meals/{MEAL_ID}/items", json={"items": [{"dish_name": "x"}]}, headers=_auth())
    assert response.status_code == 409
    assert sb.of("meal_items", "insert") == []


def test_put_meal_items_422_on_empty_or_negative(sb):
    _wire_manual_meal(sb)
    for body in ({"items": []}, {"items": [{"dish_name": "x", "calories": -1}]}):
        response = client.put(f"/api/v1/meals/{MEAL_ID}/items", json=body, headers=_auth())
        assert response.status_code == 422


# --- close ------------------------------------------------------------------------

def test_close_from_open_closes_and_schedules_finalize(sb):
    episode = _episode(state="open", closed_at=None, sampled_photo_ids=[], primary_analysis_id=None, frame_count=4)
    sb.on("eating_episodes", "select", _owned_episode_responder(episode))
    sb.on("eating_episodes", "update", lambda q: Result(data=[{**episode, **q.payload}]))
    sb.on("photos", "select", Result(data=[{"id": PHOTO_A}, {"id": PHOTO_B}, {"id": PHOTO_C}]))

    with patch("app.routers.episodes.finalize_episode") as finalize:
        response = client.post(f"/api/v1/episodes/{EPISODE_ID}/close", headers=_auth())

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "closed", "frame_count": 3}
    updates = sb.of("eating_episodes", "update")
    assert updates[0].payload["state"] == "closed"
    assert "closed_at" in updates[0].payload
    assert updates[0].eq("id") == EPISODE_ID
    assert updates[0].eq("state") == "open"
    assert updates[1].payload == {"frame_count": 3}
    finalize.assert_called_once_with(EPISODE_ID)


def test_close_409_from_closed(sb):
    sb.on("eating_episodes", "select", _owned_episode_responder(_episode(state="closed")))
    with patch("app.routers.episodes.finalize_episode") as finalize:
        response = client.post(f"/api/v1/episodes/{EPISODE_ID}/close", headers=_auth())
    assert response.status_code == 409
    assert response.json() == {"error": "Episode is not in a closable state"}
    assert sb.of("eating_episodes", "update") == []
    finalize.assert_not_called()


def test_close_409_when_another_worker_closed_it_first(sb):
    sb.on("eating_episodes", "select", _owned_episode_responder(_episode(state="open")))
    sb.on("eating_episodes", "update", Result(data=[]))
    with patch("app.routers.episodes.finalize_episode") as finalize:
        response = client.post(f"/api/v1/episodes/{EPISODE_ID}/close", headers=_auth())
    assert response.status_code == 409
    finalize.assert_not_called()


# --- close-stale ----------------------------------------------------------------

def test_close_stale_403_with_wrong_secret(sb):
    with patch.object(settings, "cron_secret", "right-secret"), patch("app.routers.episodes.finalize_episode") as finalize:
        response = client.post("/api/v1/episodes/close-stale", headers={"X-Cron-Secret": "wrong"})
    assert response.status_code == 403
    assert response.json() == {"error": "Forbidden"}
    assert sb.queries == []
    finalize.assert_not_called()


def test_close_stale_403_without_header(sb):
    with patch.object(settings, "cron_secret", "right-secret"):
        response = client.post("/api/v1/episodes/close-stale")
    assert response.status_code == 403


def test_close_stale_503_when_secret_unset(sb):
    with patch.object(settings, "cron_secret", None), patch("app.routers.episodes.finalize_episode") as finalize:
        response = client.post("/api/v1/episodes/close-stale", headers={"X-Cron-Secret": "anything"})
    assert response.status_code == 503
    assert response.json() == {"error": "Cron secret not configured"}
    finalize.assert_not_called()


def test_close_stale_closes_idle_and_schedules_finalize_for_closed_and_retry(sb):
    stale_id = EPISODE_ID
    retry_id = EPISODE_ID_2

    def episodes_select(query):
        if query.eq("state") == "open":
            return Result(data=[{"id": stale_id, "last_food_at": "2026-09-19T11:00:00+00:00"}])
        if query.eq("state") == "closed":
            return Result(data=[{"id": retry_id, "analysis_attempts": 1}])
        return Result(data=[])

    sb.on("eating_episodes", "select", episodes_select)
    sb.on("eating_episodes", "update", lambda q: Result(data=[{"id": q.eq("id"), **q.payload}]))
    sb.on("photos", "select", Result(data=[{"id": PHOTO_A}, {"id": PHOTO_B}]))

    with patch.object(settings, "cron_secret", "right-secret"), patch("app.routers.episodes.finalize_episode") as finalize:
        response = client.post("/api/v1/episodes/close-stale", headers={"X-Cron-Secret": "right-secret"})

    assert response.status_code == 200, response.text
    assert response.json() == {"closed": [stale_id], "retry": [retry_id]}
    # Machine-to-machine cron traffic is not audited.
    assert sb.of("audit_log", "insert") == []
    close_update = sb.of("eating_episodes", "update")[0]
    assert close_update.payload["state"] == "closed"
    assert close_update.eq("id") == stale_id
    assert close_update.eq("state") == "open"
    assert sorted(c.args[0] for c in finalize.call_args_list) == sorted([stale_id, retry_id])


# --- openapi ------------------------------------------------------------------------

def test_openapi_lists_all_six_episode_routes():
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths["/api/v1/episodes/close-stale"]) == {"post"}
    assert set(paths["/api/v1/episodes"]) == {"get"}
    assert set(paths["/api/v1/episodes/{episode_id}"]) == {"get"}
    assert set(paths["/api/v1/episodes/{episode_id}/confirm"]) == {"post"}
    assert set(paths["/api/v1/episodes/{episode_id}/dismiss"]) == {"post"}
    assert set(paths["/api/v1/episodes/{episode_id}/close"]) == {"post"}
    assert sum(len(v) for p, v in paths.items() if p.startswith("/api/v1/episodes")) == 6
    for path in ("/api/v1/episodes", "/api/v1/episodes/{episode_id}"):
        assert paths[path]["get"]["tags"] == ["episodes"]


# --- cross-user (p2s) ---------------------------------------------------------------

def test_dismiss_and_close_404_for_another_users_episode(sb):
    sb.on("eating_episodes", "select", _owned_episode_responder(_episode(user_id=OTHER_USER_ID)))
    dismiss = client.post(f"/api/v1/episodes/{EPISODE_ID}/dismiss", json={"reason": "false_positive"}, headers=_auth())
    close = client.post(f"/api/v1/episodes/{EPISODE_ID}/close", headers=_auth())
    assert (dismiss.status_code, close.status_code) == (404, 404)
    assert [q for q in sb.data_queries if q.op != "select"] == []


def test_delete_meal_is_scoped_to_the_caller(sb):
    sb.on("meals", "update", Result(data=[]))
    response = client.delete(f"/api/v1/meals/{MEAL_ID}", headers=_auth(OTHER_USER_ID))
    assert response.status_code == 200
    update = sb.one("meals", "update")
    assert update.eq("id") == MEAL_ID
    assert update.eq("user_id") == OTHER_USER_ID


def test_finalize_retries_auto_log_once(sb):
    state = {"row": _episode(state="closed", primary_analysis_id=None, frame_count=4, analysis_attempts=0)}
    svc = _wire_finalize(sb, state, None)
    calls = []
    real = svc.log_episode_meal

    def flaky(episode, items):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("transient")
        return real(episode, items)

    with patch.object(svc, "log_episode_meal", flaky):
        result, _ = _finalize(svc, _verdict())

    assert len(calls) == 2
    assert result["state"] == "analyzed"
    assert result.get("meal_id")


def test_photo_link_failure_after_meal_link_does_not_trigger_a_retry(sb):
    state = {"row": _episode(state="closed", primary_analysis_id=None, frame_count=4, analysis_attempts=0)}
    svc = _wire_finalize(sb, state, None)

    def boom(query):
        raise RuntimeError("photos update failed")

    sb.on("photos", "update", boom)
    result, _ = _finalize(svc, _verdict())

    assert result.get("meal_id")
    assert len(sb.of("meals", "insert")) == 1

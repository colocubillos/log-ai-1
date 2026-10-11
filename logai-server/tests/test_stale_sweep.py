from datetime import datetime, timezone

from app.services import episodes


def test_sweep_finalizes_closed_and_retry_and_survives_a_failure(monkeypatch):
    monkeypatch.setattr(
        episodes, "close_stale_episodes", lambda now: {"closed": ["a", "b"], "retry": ["c"]}
    )
    finalized = []

    def fake_finalize(episode_id):
        finalized.append(episode_id)
        if episode_id == "a":
            raise RuntimeError("provider down")

    monkeypatch.setattr(episodes, "finalize_episode", fake_finalize)

    episodes.sweep_stale_episodes(datetime.now(timezone.utc))

    assert finalized == ["a", "b", "c"]

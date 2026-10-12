import httpx
import pytest

from app.core.supabase import _RetryOnceClient, _http_client


def _client(handler):
    return _RetryOnceClient(transport=httpx.MockTransport(handler))


def test_retries_once_on_stale_connection():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadError("stale")
        return httpx.Response(200)

    assert _client(handler).get("http://x/").status_code == 200
    assert len(calls) == 2


def test_gives_up_after_one_retry():
    def handler(req):
        raise httpx.ReadError("dead")

    with pytest.raises(httpx.ReadError):
        _client(handler).get("http://x/")


def test_post_is_not_retried():
    calls = []

    def handler(req):
        calls.append(1)
        raise httpx.ReadError("maybe applied")

    with pytest.raises(httpx.ReadError):
        _client(handler).post("http://x/", json={})
    assert len(calls) == 1


def test_patch_is_retried():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.RemoteProtocolError("server disconnected")
        return httpx.Response(200)

    assert _client(handler).patch("http://x/", json={}).status_code == 200


def test_idle_sockets_are_dropped_before_they_go_stale():
    pool = _http_client()._transport._pool
    assert pool._keepalive_expiry == 5

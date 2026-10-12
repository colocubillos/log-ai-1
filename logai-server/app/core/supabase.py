import httpx
from supabase import create_client, Client
from supabase.lib.client_options import SyncClientOptions
from app.core.config import settings


class _RetryOnceClient(httpx.Client):
    """Keep-alive sockets go stale on Supabase's side; the first request on one
    fails with ReadError/RemoteProtocolError. Retry once on a fresh socket."""

    def send(self, request, **kwargs):
        try:
            return super().send(request, **kwargs)
        except (httpx.ReadError, httpx.RemoteProtocolError):
            return super().send(request, **kwargs)


def _client(key: str) -> Client:
    opts = SyncClientOptions(httpx_client=_RetryOnceClient(timeout=120, follow_redirects=True))
    return create_client(settings.supabase_url, key, options=opts)


_service_client: Client | None = None
_anon_client: Client | None = None


def get_supabase_client() -> Client:
    """Service role client — full access, used only server-side."""
    global _service_client
    if _service_client is None:
        _service_client = _client(settings.supabase_service_role_key)
    return _service_client


def get_supabase_anon() -> Client:
    """Anon client — respects RLS, used for user-scoped queries."""
    global _anon_client
    if _anon_client is None:
        _anon_client = _client(settings.supabase_anon_key)
    return _anon_client

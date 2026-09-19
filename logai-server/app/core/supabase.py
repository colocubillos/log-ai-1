from supabase import create_client, Client
from app.core.config import settings

_service_client: Client | None = None
_anon_client: Client | None = None


def get_supabase_client() -> Client:
    """Service role client — full access, used only server-side."""
    global _service_client
    if _service_client is None:
        _service_client = create_client(settings.supabase_url, settings.supabase_service_role_key)
    return _service_client


def get_supabase_anon() -> Client:
    """Anon client — respects RLS, used for user-scoped queries."""
    global _anon_client
    if _anon_client is None:
        _anon_client = create_client(settings.supabase_url, settings.supabase_anon_key)
    return _anon_client

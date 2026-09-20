-- Pin search_path on trigger functions (Supabase advisor 0011) and make the
-- SECURITY DEFINER signup trigger non-callable over the REST RPC surface
-- (advisors 0028/0029). Both functions are only ever invoked by triggers.
alter function public.handle_new_user() set search_path = '';
alter function public.set_updated_at() set search_path = '';

revoke execute on function public.handle_new_user() from public, anon, authenticated;
revoke execute on function public.set_updated_at() from public, anon, authenticated;

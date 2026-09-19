create table public.device_keys (
  id uuid primary key default gen_random_uuid(),
  key_hash text not null unique,
  user_id uuid not null references public.profiles(id) on delete cascade,
  device_name text,
  is_active boolean default true,
  last_seen_at timestamptz,
  created_at timestamptz default now()
);

create index idx_device_keys_hash on public.device_keys(key_hash) where is_active = true;

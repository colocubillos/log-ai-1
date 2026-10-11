-- Eating episodes: one row per continuous eating session detected from the
-- necklace camera. Replaces per-photo food logging with per-episode reasoning.
-- State machine: open -> closed -> analyzed -> confirmed | dismissed.
create table public.eating_episodes (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  state text not null default 'open' check (state in ('open','closed','analyzed','confirmed','dismissed')),
  source text not null default 'necklace' check (source in ('necklace','phone','manual','web')),
  opened_at timestamptz not null default now(),
  last_food_at timestamptz not null default now(),
  closed_at timestamptz,
  frame_count int not null default 0 check (frame_count >= 0),
  sampled_photo_ids uuid[] not null default '{}',
  wearer_eating boolean,
  wearer_confidence numeric check (wearer_confidence between 0 and 1),
  primary_analysis_id uuid,            -- FK added in 0011
  meal_id uuid references public.meals(id) on delete set null,
  analysis_attempts int not null default 0 check (analysis_attempts between 0 and 10),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (closed_at is null or closed_at >= opened_at),
  check (last_food_at >= opened_at)
);

-- At most one open episode per user; concurrent openers hit 23505 and re-fetch.
create unique index uq_eating_episodes_one_open_per_user on public.eating_episodes(user_id) where state = 'open';
create index idx_eating_episodes_user_state_opened on public.eating_episodes(user_id, state, opened_at desc);
create index idx_eating_episodes_open_last_food on public.eating_episodes(last_food_at) where state = 'open';
create index idx_eating_episodes_closed_pending on public.eating_episodes(closed_at) where state = 'closed';

create trigger eating_episodes_updated_at
  before update on public.eating_episodes
  for each row execute function public.set_updated_at();

alter table public.eating_episodes enable row level security;
create policy "Users can view own episodes" on public.eating_episodes
  for select using (auth.uid() = user_id);

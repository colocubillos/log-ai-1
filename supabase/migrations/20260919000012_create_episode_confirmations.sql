-- The wearer's confirmation (or dismissal) of an analyzed episode. At most
-- one confirmation per episode.
create table public.episode_confirmations (
  id uuid primary key default gen_random_uuid(),
  episode_id uuid not null references public.eating_episodes(id) on delete cascade,
  user_id uuid not null references public.profiles(id) on delete cascade,
  analysis_id uuid references public.episode_analyses(id) on delete set null,
  final_items jsonb not null default '[]' check (jsonb_typeof(final_items) = 'array'),
  removed_item_indexes int[] not null default '{}',
  adjusted boolean not null default false,
  dismiss_reason text check (dismiss_reason is null or dismiss_reason in ('not_eating','false_positive','duplicate','other')),
  confirmed_at timestamptz not null default now(),
  unique (episode_id)
);

create index idx_episode_confirmations_user_confirmed on public.episode_confirmations(user_id, confirmed_at desc);

alter table public.episode_confirmations enable row level security;
create policy "Users can view own episode confirmations" on public.episode_confirmations
  for select using (auth.uid() = user_id);

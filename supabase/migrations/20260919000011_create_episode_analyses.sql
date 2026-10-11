-- One row per VLM provider call made while finalizing an episode, including
-- failed calls (error holds the exception class name only, never a message).
create table public.episode_analyses (
  id uuid primary key default gen_random_uuid(),
  episode_id uuid not null references public.eating_episodes(id) on delete cascade,
  provider text not null check (provider in ('openai','gemini')),
  model text not null,
  prompt_version text not null,
  raw_response jsonb not null,                 -- {"text": ..., "usage": ...}
  parsed jsonb,
  latency_ms int check (latency_ms is null or latency_ms >= 0),
  cost_usd numeric(10,6) check (cost_usd is null or cost_usd >= 0),
  error text,                                  -- exception class name only
  created_at timestamptz not null default now()
);

create index idx_episode_analyses_episode_created on public.episode_analyses(episode_id, created_at desc);
create index idx_episode_analyses_provider_prompt_created on public.episode_analyses(provider, prompt_version, created_at desc);

alter table public.eating_episodes
  add constraint fk_eating_episodes_primary_analysis
  foreign key (primary_analysis_id) references public.episode_analyses(id) on delete set null;

alter table public.episode_analyses enable row level security;
create policy "Users can view own episode analyses" on public.episode_analyses
  for select using (
    exists (
      select 1 from public.eating_episodes
      where eating_episodes.id = episode_analyses.episode_id
        and eating_episodes.user_id = auth.uid()
    )
  );

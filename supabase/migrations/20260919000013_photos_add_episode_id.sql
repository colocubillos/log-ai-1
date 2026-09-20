-- Link necklace frames to their eating episode and store the per-frame
-- sharpness score (variance of Laplacian) used for frame sampling.
alter table public.photos
  add column episode_id uuid references public.eating_episodes(id) on delete set null,
  add column sharpness numeric check (sharpness >= 0);

create index idx_photos_episode_created on public.photos(episode_id, created_at) where episode_id is not null;

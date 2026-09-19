create table public.photos (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  meal_id uuid references public.meals(id) on delete set null,
  storage_path text not null,
  status text not null check (status in ('pending', 'analyzing', 'complete', 'failed')) default 'pending',
  original_size_bytes int,
  compressed_size_bytes int,
  exif_stripped boolean default true,
  width int,
  height int,
  created_at timestamptz default now()
);

create index idx_photos_user_id on public.photos(user_id);
create index idx_photos_meal_id on public.photos(meal_id);
create index idx_photos_status on public.photos(status) where status = 'pending';

-- Create the private storage bucket
insert into storage.buckets (id, name, public)
values ('meal-photos', 'meal-photos', false)
on conflict (id) do nothing;

create table public.meals (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  state text not null check (state in ('active', 'closed')) default 'active',
  source text not null check (source in ('necklace', 'phone', 'manual', 'web')) default 'necklace',
  started_at timestamptz default now(),
  closed_at timestamptz,
  total_calories numeric default 0,
  total_protein_g numeric default 0,
  total_carbs_g numeric default 0,
  total_fat_g numeric default 0,
  created_at timestamptz default now(),
  updated_at timestamptz default now(),
  deleted_at timestamptz
);

create index idx_meals_user_id on public.meals(user_id);
create index idx_meals_user_date on public.meals(user_id, started_at);
create index idx_meals_active on public.meals(user_id, state) where state = 'active' and deleted_at is null;

create trigger meals_updated_at
  before update on public.meals
  for each row execute function public.set_updated_at();

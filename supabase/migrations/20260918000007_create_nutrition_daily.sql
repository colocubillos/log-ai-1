create table public.nutrition_daily (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  date date not null,
  total_calories numeric default 0,
  total_protein_g numeric default 0,
  total_carbs_g numeric default 0,
  total_fat_g numeric default 0,
  total_fiber_g numeric default 0,
  total_sugar_g numeric default 0,
  total_sodium_mg numeric default 0,
  score int check (score between 0 and 100),
  meal_count int default 0,
  created_at timestamptz default now(),
  updated_at timestamptz default now(),
  unique (user_id, date)
);

create index idx_nutrition_daily_user_date on public.nutrition_daily(user_id, date);

create trigger nutrition_daily_updated_at
  before update on public.nutrition_daily
  for each row execute function public.set_updated_at();

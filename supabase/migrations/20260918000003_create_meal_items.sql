create table public.meal_items (
  id uuid primary key default gen_random_uuid(),
  meal_id uuid not null references public.meals(id) on delete cascade,
  dish_name text not null,
  brand text,
  portion_eaten_percent int default 100 check (portion_eaten_percent between 0 and 100),
  calories numeric default 0,
  protein_g numeric default 0,
  carbs_g numeric default 0,
  fat_g numeric default 0,
  fiber_g numeric default 0,
  sugar_g numeric default 0,
  sodium_mg numeric default 0,
  water_ml numeric default 0,
  portion_size text,
  is_liquid boolean default false,
  confidence numeric check (confidence between 0 and 1),
  detection_method text check (detection_method in ('packaged_brand', 'visual_estimate', 'manual')),
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

create index idx_meal_items_meal_id on public.meal_items(meal_id);

create trigger meal_items_updated_at
  before update on public.meal_items
  for each row execute function public.set_updated_at();

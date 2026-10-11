-- Enable RLS on all tables
alter table public.profiles enable row level security;
alter table public.meals enable row level security;
alter table public.meal_items enable row level security;
alter table public.photos enable row level security;
alter table public.device_keys enable row level security;
alter table public.coach_messages enable row level security;
alter table public.nutrition_daily enable row level security;
alter table public.audit_log enable row level security;

-- profiles: users see/edit only their own
create policy "Users can view own profile" on public.profiles
  for select using (auth.uid() = id);
create policy "Users can update own profile" on public.profiles
  for update using (auth.uid() = id);

-- meals: users see/manage only their own
create policy "Users can view own meals" on public.meals
  for select using (auth.uid() = user_id);
create policy "Users can insert own meals" on public.meals
  for insert with check (auth.uid() = user_id);
create policy "Users can update own meals" on public.meals
  for update using (auth.uid() = user_id);
create policy "Users can delete own meals" on public.meals
  for delete using (auth.uid() = user_id);

-- meal_items: access through meal ownership
create policy "Users can view own meal items" on public.meal_items
  for select using (
    exists (select 1 from public.meals where meals.id = meal_items.meal_id and meals.user_id = auth.uid())
  );
create policy "Users can insert own meal items" on public.meal_items
  for insert with check (
    exists (select 1 from public.meals where meals.id = meal_items.meal_id and meals.user_id = auth.uid())
  );
create policy "Users can update own meal items" on public.meal_items
  for update using (
    exists (select 1 from public.meals where meals.id = meal_items.meal_id and meals.user_id = auth.uid())
  );
create policy "Users can delete own meal items" on public.meal_items
  for delete using (
    exists (select 1 from public.meals where meals.id = meal_items.meal_id and meals.user_id = auth.uid())
  );

-- photos: users see only their own
create policy "Users can view own photos" on public.photos
  for select using (auth.uid() = user_id);
create policy "Users can insert own photos" on public.photos
  for insert with check (auth.uid() = user_id);

-- device_keys: service role only (no user policies)
-- The backend uses service_role key to query this table

-- coach_messages: users see only their own
create policy "Users can view own coach messages" on public.coach_messages
  for select using (auth.uid() = user_id);
create policy "Users can insert own coach messages" on public.coach_messages
  for insert with check (auth.uid() = user_id);

-- nutrition_daily: users see only their own
create policy "Users can view own nutrition" on public.nutrition_daily
  for select using (auth.uid() = user_id);

-- audit_log: no user access (service role only, append only)
-- No policies = no user can read/write

-- Storage: meal-photos bucket owner-only access
create policy "Users can upload own photos" on storage.objects
  for insert with check (
    bucket_id = 'meal-photos' and
    (storage.foldername(name))[1] = auth.uid()::text
  );
create policy "Users can view own photos" on storage.objects
  for select using (
    bucket_id = 'meal-photos' and
    (storage.foldername(name))[1] = auth.uid()::text
  );

-- audit_log: append-only for every role, including service_role
revoke update, delete, truncate on public.audit_log from anon, authenticated, service_role;

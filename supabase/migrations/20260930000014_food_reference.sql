-- Nutrition lookup DB: reference foods (USDA FNDDS / SR Legacy, Open Food Facts,
-- crawled brand menus) with per-100 g nutrients and a 512-d embedding of the
-- name (OpenAI text-embedding-3-small, dimensions=512) for nearest-neighbour
-- grounding of VLM-detected items. Read-only for signed-in users; only the
-- service role (seed scripts, backend) writes.
create extension if not exists vector with schema extensions;

create table public.food_reference (
  id uuid primary key default gen_random_uuid(),
  source text not null check (source in ('usda_fndds', 'usda_sr', 'off', 'brand_crawl')),
  source_id text not null,
  name text not null,
  brand text,
  -- All nutrient columns are per 100 g; names mirror meal_items.
  calories numeric,
  protein_g numeric,
  carbs_g numeric,
  fat_g numeric,
  fiber_g numeric,
  sugar_g numeric,
  sodium_mg numeric,
  water_ml numeric,
  portions jsonb not null default '[]',   -- [{"desc": "1 cup", "grams": 246}]
  embedding extensions.vector(512),
  url text,
  fetched_at timestamptz not null default now(),
  unique (source, source_id)
);

create index idx_food_reference_embedding on public.food_reference
  using hnsw (embedding extensions.vector_cosine_ops);
create index idx_food_reference_brand on public.food_reference(lower(brand)) where brand is not null;

create table public.brand_sources (
  brand_key text primary key,
  display_name text not null,
  wikidata_qid text,
  nutrition_url text
);

alter table public.food_reference enable row level security;
alter table public.brand_sources enable row level security;

-- Signed-in users read; no write policies, so only service_role (bypasses RLS) writes.
create policy "Authenticated can read food reference" on public.food_reference
  for select to authenticated using (true);
create policy "Authenticated can read brand sources" on public.brand_sources
  for select to authenticated using (true);

-- Top-k foods by cosine similarity. brand null = any row; brand given = rows
-- whose brand matches it case-insensitively (ILIKE, so callers may pass '%x%').
-- SECURITY INVOKER: callers see only what RLS lets them read.
-- ponytail: HNSW + brand filter post-filters the ANN candidates; if brand
-- matches get starved, switch the brand branch to an exact scan.
create function public.match_food(query_embedding extensions.vector(512), brand text default null, k int default 5)
returns table (
  id uuid,
  source text,
  source_id text,
  name text,
  brand text,
  calories numeric,
  protein_g numeric,
  carbs_g numeric,
  fat_g numeric,
  fiber_g numeric,
  sugar_g numeric,
  sodium_mg numeric,
  water_ml numeric,
  portions jsonb,
  url text,
  similarity double precision
)
language sql
stable
set search_path = ''
as $$
  select f.id, f.source, f.source_id, f.name, f.brand,
         f.calories, f.protein_g, f.carbs_g, f.fat_g, f.fiber_g, f.sugar_g, f.sodium_mg, f.water_ml,
         f.portions, f.url,
         1 - (f.embedding operator(extensions.<=>) query_embedding) as similarity
  from public.food_reference f
  where f.embedding is not null
    and (match_food.brand is null or f.brand ilike match_food.brand)
  order by f.embedding operator(extensions.<=>) query_embedding
  limit least(greatest(k, 1), 50);
$$;

revoke execute on function public.match_food(extensions.vector, text, int) from public, anon;
grant execute on function public.match_food(extensions.vector, text, int) to authenticated, service_role;

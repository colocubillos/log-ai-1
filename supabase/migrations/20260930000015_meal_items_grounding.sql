-- Grounding metadata: where an item's nutrition came from (e.g. usda /
-- brand / vlm_estimate), which reference row it matched, and the grams the
-- per-100 g values were scaled by. Brand hint for the whole episode ("the
-- wearer is eating at X"). All nullable; existing rows stay as they are.
alter table public.meal_items
  add column nutrition_source text,
  add column food_ref_id uuid references public.food_reference(id) on delete set null,
  add column grams numeric check (grams >= 0);

create index idx_meal_items_food_ref_id on public.meal_items(food_ref_id) where food_ref_id is not null;

alter table public.eating_episodes
  add column brand_hint text;

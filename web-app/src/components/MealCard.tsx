"use client";

import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { getAccessToken } from "@/lib/supabase/token";
import CartEditor, {
  cartIsValid,
  lookupGrams,
  snapFraction,
  SourceBadge,
  userRowNutrition,
  type CartRow,
} from "@/components/CartEditor";
import type { Meal, MealItem } from "@/lib/types/meals";

function editRows(items: MealItem[]): CartRow[] {
  return items.map((item) => ({
    key: item.id,
    index: null,
    keep: true,
    dish_name: item.dish_name,
    consumed_fraction: snapFraction(item.portion_eaten_percent / 100),
    calories: String(Math.round(item.calories)),
    fullCalories: 0,
    hint: "",
    grams: item.grams ? String(Math.round(item.grams)) : "",
    brand: item.brand ?? "",
    baseGrams: item.grams ?? 0,
    source: item.nutrition_source ?? item.detection_method,
    refName: item.food_reference?.name ?? null,
    saved: item,
  }));
}

function ReviewBadge({ meal }: { meal: Meal }) {
  if (!meal.episode) {
    return <span className="rounded-full bg-gray-800 px-2 py-0.5 text-xs text-gray-300">Manual</span>;
  }
  const reviewed = meal.episode.state === "confirmed";
  return (
    <Link
      href={`/episodes/${meal.episode.id}`}
      className={`rounded-full px-2 py-0.5 text-xs ${
        reviewed ? "bg-green-950 text-green-300" : "bg-amber-950 text-amber-300"
      }`}
    >
      {reviewed ? "Reviewed" : "Auto-logged · Review"}
    </Link>
  );
}

// One logged meal: photo, items with their nutrition source, the review
// badge, and Edit. An episode's meal is edited on its episode page (the
// wearer's review there is the eval ground truth); a manual meal inline.
export default function MealCard({ meal, onChanged }: { meal: Meal; onChanged: () => void }) {
  const [rows, setRows] = useState<CartRow[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: (token: string) => Promise<unknown>) {
    setSaving(true);
    setError(null);
    try {
      await action(await getAccessToken());
      setRows(null);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed");
    } finally {
      setSaving(false);
    }
  }

  function save() {
    if (!rows) return;
    const initial = new Map(editRows(meal.meal_items).map((r) => [r.key, r]));
    const items = rows
      .filter((r) => r.dish_name.trim())
      .map((r) => ({
        dish_name: r.dish_name.trim(),
        brand: r.brand.trim() || null,
        portion_eaten_percent: Math.round(r.consumed_fraction * 100),
        ...lookupGrams(r, initial.get(r.key)),
        ...userRowNutrition(r),
      }));
    run((token) => api.replaceMealItems(token, meal.id, items));
  }

  const time = new Date(meal.started_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  return (
    <div className="rounded-lg border border-gray-800 p-3">
      <div className="flex gap-3">
        {meal.thumbnail_url && (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={meal.thumbnail_url} alt="" className="h-16 w-16 flex-shrink-0 rounded object-cover" />
        )}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-gray-400">{time}</span>
            <span className="text-sm font-medium">{Math.round(meal.total_calories)} cal</span>
            <ReviewBadge meal={meal} />
            <span className="ml-auto flex gap-3 text-xs">
              {meal.episode ? (
                <Link href={`/episodes/${meal.episode.id}`} className="text-gray-400 hover:text-white">
                  Edit
                </Link>
              ) : (
                rows === null && (
                  <>
                    <button onClick={() => setRows(editRows(meal.meal_items))} className="text-gray-400 hover:text-white">
                      Edit
                    </button>
                    <button
                      onClick={() => confirm("Delete this meal?") && run((token) => api.deleteMeal(token, meal.id))}
                      className="text-gray-500 hover:text-red-400"
                    >
                      Delete
                    </button>
                  </>
                )
              )}
            </span>
          </div>
          {rows === null && (
            <ul className="mt-1 space-y-0.5">
              {meal.meal_items.map((item) => (
                <li key={item.id} className="flex items-center gap-2 text-sm text-gray-300">
                  <span className="truncate">{item.dish_name}</span>
                  {item.portion_eaten_percent < 100 && (
                    <span className="text-xs text-gray-500">{item.portion_eaten_percent}%</span>
                  )}
                  {item.grams ? <span className="text-xs text-gray-500">{Math.round(item.grams)} g</span> : null}
                  <SourceBadge source={item.nutrition_source ?? item.detection_method} />
                  <span className="ml-auto text-xs text-gray-500">{Math.round(item.calories)} cal</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
      {rows !== null && (
        <div className="mt-3 space-y-2">
          <CartEditor rows={rows} onChange={setRows} />
          <div className="flex gap-2">
            <button
              onClick={save}
              disabled={saving || !cartIsValid(rows)}
              className="flex-1 rounded bg-white py-1.5 text-sm font-medium text-black disabled:opacity-50"
            >
              Save
            </button>
            <button
              onClick={() => setRows(null)}
              disabled={saving}
              className="flex-1 rounded border border-gray-700 py-1.5 text-sm text-gray-300"
            >
              Cancel
            </button>
          </div>
        </div>
      )}
      {error && <p className="mt-2 text-sm text-red-400">{error}</p>}
    </div>
  );
}

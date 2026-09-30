"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { getAccessToken } from "@/lib/supabase/token";
import MealCard from "@/components/MealCard";
import type { Meal, NutritionDay } from "@/lib/types/meals";

// ponytail: nutrition_daily rows are UTC days (refresh_daily), so a day's
// meals are fetched with tz=UTC to match its totals. Switch both to the
// profile's time zone if late-evening meals landing on "tomorrow" matters.
const DAY_TZ = "UTC";

function dayLabel(date: string): string {
  return new Date(`${date}T00:00:00Z`).toLocaleDateString([], {
    weekday: "short",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

function DayRow({ day, onChanged }: { day: NutritionDay; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [meals, setMeals] = useState<Meal[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadMeals = useCallback(async () => {
    try {
      const res = await api.getMeals(await getAccessToken(), day.date, DAY_TZ);
      setMeals(res.meals);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load meals");
    }
  }, [day.date]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on expand
    if (open) loadMeals();
  }, [open, loadMeals]);

  return (
    <div className="rounded-lg border border-gray-800">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 text-left hover:bg-gray-900"
      >
        <span className="w-28 text-sm font-medium">{dayLabel(day.date)}</span>
        <span className="text-sm">{Math.round(day.total_calories)} cal</span>
        <span className="text-xs text-gray-500">
          P {Math.round(day.total_protein_g)} · C {Math.round(day.total_carbs_g)} · F {Math.round(day.total_fat_g)} g
        </span>
        <span className="ml-auto text-xs text-gray-400">
          {day.meal_count} meal{day.meal_count === 1 ? "" : "s"}
          {day.score != null && ` · score ${day.score}`}
        </span>
      </button>
      {open && (
        <div className="space-y-2 border-t border-gray-800 p-3">
          {error && <p className="text-sm text-red-400">{error}</p>}
          {meals === null && !error && <p className="text-sm text-gray-500">Loading…</p>}
          {meals?.length === 0 && <p className="text-sm text-gray-500">No meals.</p>}
          {meals?.map((meal) => (
            <MealCard
              key={meal.id}
              meal={meal}
              onChanged={() => {
                loadMeals();
                onChanged();
              }}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export default function HistoryPage() {
  const [days, setDays] = useState<NutritionDay[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await api.getNutritionDaily(await getAccessToken(), 30);
      setDays(res.days);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load history");
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount
    load();
  }, [load]);

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-xl font-semibold">History</h2>
        <p className="text-xs text-gray-500">Last 30 days · days in UTC</p>
      </div>
      {error && <p className="text-sm text-red-400">{error}</p>}
      {days === null && !error && <p className="text-gray-400">Loading…</p>}
      {days?.length === 0 && <p className="text-gray-400">Nothing logged yet.</p>}
      {days?.map((day) => (
        <DayRow key={day.date} day={day} onChanged={load} />
      ))}
    </div>
  );
}

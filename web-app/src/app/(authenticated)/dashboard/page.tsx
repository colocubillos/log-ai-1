"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { getAccessToken } from "@/lib/supabase/token";
import MealCard from "@/components/MealCard";
import type { EpisodeSummary } from "@/lib/types/episodes";
import type { Meal, Profile } from "@/lib/types/meals";

// ponytail: polling, not Supabase Realtime; switch if 15 s latency matters.
const POLL_MS = 15_000;

function localDate(): string {
  // en-CA formats as YYYY-MM-DD.
  return new Date().toLocaleDateString("en-CA");
}

function CalorieRing({ eaten, goal }: { eaten: number; goal: number | null }) {
  const r = 52;
  const circumference = 2 * Math.PI * r;
  const pct = goal ? Math.min(1, eaten / goal) : 0;
  const over = goal != null && eaten > goal;
  return (
    <svg viewBox="0 0 120 120" className="h-36 w-36" role="img" aria-label={`${eaten} of ${goal ?? "?"} calories`}>
      <circle cx="60" cy="60" r={r} fill="none" stroke="currentColor" strokeWidth="10" className="text-gray-800" />
      <circle
        cx="60"
        cy="60"
        r={r}
        fill="none"
        stroke="currentColor"
        strokeWidth="10"
        strokeLinecap="round"
        strokeDasharray={circumference}
        strokeDashoffset={circumference * (1 - pct)}
        transform="rotate(-90 60 60)"
        className={over ? "text-amber-400" : "text-green-400"}
      />
      <text x="60" y="58" textAnchor="middle" className="fill-white text-[22px] font-semibold">
        {eaten}
      </text>
      <text x="60" y="76" textAnchor="middle" className="fill-gray-400 text-[10px]">
        {goal ? `of ${goal} cal` : "cal"}
      </text>
    </svg>
  );
}

function MacroBar({ label, value, goal }: { label: string; value: number; goal: number | null }) {
  const pct = goal ? Math.min(100, (value / goal) * 100) : 0;
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-xs">
        <span className="text-gray-300">{label}</span>
        <span className="text-gray-500">
          {value}
          {goal ? ` / ${goal}` : ""} g
        </span>
      </div>
      <div className="h-2 rounded bg-gray-800">
        <div className="h-2 rounded bg-blue-400" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

export default function DashboardPage() {
  const [meals, setMeals] = useState<Meal[] | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [score, setScore] = useState<number | null>(null);
  const [openEpisode, setOpenEpisode] = useState<EpisodeSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const token = await getAccessToken();
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      const [mealRes, scoreRes, episodeRes] = await Promise.all([
        api.getMeals(token, localDate(), tz),
        api.getNutritionScore(token).catch(() => null),
        api.getEpisodes(token, "open", 1).catch(() => null),
      ]);
      setMeals(mealRes.meals);
      setScore(scoreRes?.score ?? null);
      setOpenEpisode(episodeRes?.episodes[0] ?? null);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load today");
    }
  }, []);

  useEffect(() => {
    getAccessToken()
      .then((token) => api.getProfile(token))
      .then(setProfile)
      .catch(() => setProfile(null));
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount, then poll
    load();
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  // Totals are summed from today's (local) meals, so an edit shows up on the
  // next poll without waiting for nutrition_daily.
  const sum = (key: "total_calories" | "total_protein_g" | "total_carbs_g" | "total_fat_g") =>
    Math.round((meals ?? []).reduce((acc, m) => acc + Number(m[key] || 0), 0));

  return (
    <div className="space-y-6">
      <h2 className="text-xl font-semibold">Today</h2>

      {openEpisode && (
        <Link
          href={`/episodes/${openEpisode.id}`}
          className="block rounded-lg border border-amber-800 bg-amber-950/40 p-3 text-sm text-amber-200"
        >
          Eating now · {openEpisode.frame_count} photo{openEpisode.frame_count === 1 ? "" : "s"} so far →
        </Link>
      )}

      {error && <p className="text-sm text-red-400">{error}</p>}

      <div className="flex flex-col items-center gap-6 sm:flex-row">
        <CalorieRing eaten={sum("total_calories")} goal={profile?.calorie_goal ?? null} />
        <div className="w-full flex-1 space-y-3">
          <MacroBar label="Protein" value={sum("total_protein_g")} goal={profile?.protein_goal_g ?? null} />
          <MacroBar label="Carbs" value={sum("total_carbs_g")} goal={profile?.carb_goal_g ?? null} />
          <MacroBar label="Fat" value={sum("total_fat_g")} goal={profile?.fat_goal_g ?? null} />
          <p className="text-sm text-gray-400">
            Score <span className="text-lg font-semibold text-white">{score ?? "–"}</span>
            <span className="text-xs text-gray-500"> / 100</span>
          </p>
        </div>
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-medium text-gray-300">Meals</h3>
        {meals === null && !error && <p className="text-sm text-gray-500">Loading…</p>}
        {meals?.length === 0 && <p className="text-sm text-gray-500">Nothing logged today.</p>}
        {meals?.map((meal) => (
          <MealCard key={meal.id} meal={meal} onChanged={load} />
        ))}
      </div>
    </div>
  );
}

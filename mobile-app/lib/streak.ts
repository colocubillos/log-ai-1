import { Meal } from './api';

function toDateKey(iso: string): string {
  return iso.slice(0, 10); // YYYY-MM-DD, UTC-based timestamps from the backend
}

function addDays(dateKey: string, delta: number): string {
  const d = new Date(`${dateKey}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
}

/**
 * Consecutive days with at least one logged meal, counting back from today.
 * If today has no meals yet, the streak still counts from yesterday so it
 * doesn't reset to 0 before the user has had a chance to log anything today.
 */
export function computeStreak(meals: Meal[]): number {
  const loggedDays = new Set(meals.map((m) => toDateKey(m.timestamp)));
  const todayKey = new Date().toISOString().slice(0, 10);

  let cursor = loggedDays.has(todayKey) ? todayKey : addDays(todayKey, -1);
  let streak = 0;
  while (loggedDays.has(cursor)) {
    streak += 1;
    cursor = addDays(cursor, -1);
  }
  return streak;
}

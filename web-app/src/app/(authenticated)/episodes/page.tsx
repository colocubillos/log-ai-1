"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { getAccessToken } from "@/lib/supabase/token";
import type { EpisodeSummary } from "@/lib/types/episodes";

const TABS = [
  { key: "analyzed", label: "To review" },
  { key: "confirmed", label: "Confirmed" },
  { key: "dismissed", label: "Dismissed" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

function formatTimeRange(openedAt: string, lastFoodAt: string): string {
  const opened = new Date(openedAt);
  const lastFood = new Date(lastFoodAt);
  const opts: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" };
  const isToday = opened.toDateString() === new Date().toDateString();
  const range = `${opened.toLocaleTimeString([], opts)}–${lastFood.toLocaleTimeString([], opts)}`;
  return isToday ? range : `${opened.toLocaleDateString()} ${range}`;
}

function EatingPill({
  wearerEating,
}: {
  wearerEating: boolean | null;
}) {
  if (wearerEating === true) {
    return (
      <span className="rounded-full bg-green-900 px-2 py-0.5 text-xs font-medium text-green-300">
        Eating
      </span>
    );
  }
  if (wearerEating === false) {
    return (
      <span className="rounded-full bg-amber-900 px-2 py-0.5 text-xs font-medium text-amber-300">
        Not eating?
      </span>
    );
  }
  return (
    <span className="rounded-full bg-gray-800 px-2 py-0.5 text-xs font-medium text-gray-400">
      Unknown
    </span>
  );
}

export default function EpisodesPage() {
  const [tab, setTab] = useState<TabKey>("analyzed");
  const [episodes, setEpisodes] = useState<EpisodeSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (state: TabKey) => {
    setLoading(true);
    setError(null);
    try {
      const token = await getAccessToken();
      const res = await api.getEpisodes(token, state);
      setEpisodes(res.episodes);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load episodes");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional fetch-on-mount/tab-change
    load(tab);
  }, [tab, load]);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h2 className="text-xl font-semibold">Episodes</h2>
        <button
          onClick={() => load(tab)}
          className="rounded border border-gray-700 px-3 py-1 text-sm text-gray-300 hover:bg-gray-900"
        >
          Refresh
        </button>
      </div>

      <div className="flex gap-2 border-b border-gray-800">
        {TABS.map((t) => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`px-3 py-2 text-sm ${
              tab === t.key
                ? "border-b-2 border-white text-white"
                : "text-gray-400 hover:text-white"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {loading && <p className="text-gray-400">Loading…</p>}
      {error && <p className="text-red-400">{error}</p>}

      {!loading && !error && episodes.length === 0 && (
        <p className="text-gray-400">No episodes waiting. Wear the necklace and eat something.</p>
      )}

      {!loading && !error && episodes.length > 0 && (
        <div className="space-y-3">
          {episodes.map((ep) => (
            <a
              key={ep.id}
              href={`/episodes/${ep.id}`}
              className="flex items-center gap-4 rounded-lg border border-gray-800 p-3 hover:bg-gray-900"
            >
              {ep.thumbnail_url ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={ep.thumbnail_url}
                  alt=""
                  className="h-16 w-16 flex-shrink-0 rounded object-cover"
                />
              ) : (
                <div className="h-16 w-16 flex-shrink-0 rounded bg-gray-800" />
              )}
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="truncate text-sm font-medium">
                    {formatTimeRange(ep.opened_at, ep.last_food_at)}
                  </span>
                  <EatingPill wearerEating={ep.wearer_eating} />
                </div>
                <p className="text-sm text-gray-400">
                  {ep.frame_count} photos · {ep.item_count} items
                </p>
              </div>
            </a>
          ))}
        </div>
      )}
    </div>
  );
}

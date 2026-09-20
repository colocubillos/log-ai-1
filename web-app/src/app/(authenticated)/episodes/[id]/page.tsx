"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { getAccessToken } from "@/lib/supabase/token";
import type {
  AddedItem,
  ConfirmItem,
  DismissReason,
  EpisodeDetail,
} from "@/lib/types/episodes";

const FRACTION_OPTIONS = [0, 0.25, 0.5, 0.75, 1] as const;

const DISMISS_REASONS: { value: DismissReason; label: string }[] = [
  { value: "not_eating", label: "Not eating" },
  { value: "false_positive", label: "False positive" },
  { value: "duplicate", label: "Duplicate" },
  { value: "other", label: "Other" },
];

// A dismissed episode with no confirmation row was dismissed by the server
// (finalize saw fewer than EPISODE_MIN_FRAMES frames), not by the wearer.
const AUTO_DISMISSED_LABEL = "Auto-dismissed (too few photos)";

function dismissReasonLabel(reason: string | null | undefined): string {
  if (reason == null) return AUTO_DISMISSED_LABEL;
  return DISMISS_REASONS.find((r) => r.value === reason)?.label ?? reason;
}

function snapFraction(value: number): number {
  return FRACTION_OPTIONS.reduce((closest, candidate) =>
    Math.abs(candidate - value) < Math.abs(closest - value) ? candidate : closest
  );
}

function formatTimeRange(openedAt: string, lastFoodAt: string): string {
  const opened = new Date(openedAt);
  const lastFood = new Date(lastFoodAt);
  const opts: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" };
  const isToday = opened.toDateString() === new Date().toDateString();
  const range = `${opened.toLocaleTimeString([], opts)}–${lastFood.toLocaleTimeString([], opts)}`;
  return isToday ? range : `${opened.toLocaleDateString()} ${range}`;
}

function formatDuration(openedAt: string, lastFoodAt: string): string {
  const ms = new Date(lastFoodAt).getTime() - new Date(openedAt).getTime();
  const minutes = Math.max(0, Math.round(ms / 60000));
  return `${minutes} min`;
}

function formatOffset(takenAt: string, firstTakenAt: string): string {
  const deltaSeconds = Math.max(
    0,
    Math.round((new Date(takenAt).getTime() - new Date(firstTakenAt).getTime()) / 1000)
  );
  const m = Math.floor(deltaSeconds / 60);
  const s = deltaSeconds % 60;
  return `t+${m}:${s.toString().padStart(2, "0")}`;
}

interface CartRowState {
  index: number;
  keep: boolean;
  dish_name: string;
  consumed_fraction: number;
}

interface AddedRowState {
  dish_name: string;
  consumed_fraction: number;
  calories: string;
}

export default function EpisodeDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const episodeId = params.id;

  const [episode, setEpisode] = useState<EpisodeDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [items, setItems] = useState<CartRowState[]>([]);
  const [added, setAdded] = useState<AddedRowState[]>([]);
  const [dismissReason, setDismissReason] = useState<DismissReason>("not_eating");

  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const token = await getAccessToken();
      const detail = await api.getEpisode(token, episodeId);
      setEpisode(detail);
      setItems(
        detail.cart.map((c) => ({
          index: c.index,
          keep: true,
          dish_name: c.dish_name,
          consumed_fraction: snapFraction(c.consumed_fraction),
        }))
      );
      setAdded([]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load episode");
    } finally {
      setLoading(false);
    }
  }, [episodeId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- intentional fetch-on-mount
    load();
  }, [load]);

  const cartByIndex = useMemo(() => {
    const map = new Map<number, EpisodeDetail["cart"][number]>();
    episode?.cart.forEach((c) => map.set(c.index, c));
    return map;
  }, [episode]);

  const keptCount = items.filter((i) => i.keep).length;
  const confirmCount = keptCount + added.length;
  const readOnly = episode ? episode.state !== "analyzed" : false;
  const canConfirm = episode?.state === "analyzed";
  const canDismiss = episode?.state === "analyzed" || episode?.state === "closed";
  const hasEmptyKeptName = items.some((i) => i.keep && i.dish_name.trim().length === 0);

  function updateItem(index: number, patch: Partial<CartRowState>) {
    setItems((prev) => prev.map((i) => (i.index === index ? { ...i, ...patch } : i)));
  }

  function addBlankItem() {
    setAdded((prev) => [...prev, { dish_name: "", consumed_fraction: 1, calories: "" }]);
  }

  function updateAdded(idx: number, patch: Partial<AddedRowState>) {
    setAdded((prev) => prev.map((a, i) => (i === idx ? { ...a, ...patch } : a)));
  }

  function removeAdded(idx: number) {
    setAdded((prev) => prev.filter((_, i) => i !== idx));
  }

  async function handleConfirm() {
    if (!episode) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const token = await getAccessToken();
      const confirmItems: ConfirmItem[] = items.map((i) => {
        const modelDishName = cartByIndex.get(i.index)?.dish_name;
        const trimmedName = i.dish_name.trim();
        // Omit dish_name when blank (server keeps the model's name) or
        // unchanged from the model's value — only send real overrides.
        const includeName = trimmedName.length > 0 && trimmedName !== modelDishName;
        return {
          index: i.index,
          keep: i.keep,
          consumed_fraction: i.consumed_fraction,
          ...(includeName ? { dish_name: trimmedName } : {}),
        };
      });
      const addedItems: AddedItem[] = added
        .filter((a) => a.dish_name.trim().length > 0)
        .map((a) => ({
          dish_name: a.dish_name.trim(),
          consumed_fraction: a.consumed_fraction,
          calories: a.calories.trim() === "" ? 0 : Math.max(0, Math.round(Number(a.calories))),
        }));
      await api.confirmEpisode(token, episode.id, {
        items: confirmItems,
        added_items: addedItems,
      });
      router.push("/episodes");
    } catch (e) {
      setSubmitError(e instanceof Error ? e.message : "Failed to confirm episode");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDismiss() {
    if (!episode) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const token = await getAccessToken();
      await api.dismissEpisode(token, episode.id, dismissReason);
      router.push("/episodes");
    } catch (e) {
      setSubmitError(e instanceof Error ? e.message : "Failed to dismiss episode");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleFinishNow() {
    if (!episode) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const token = await getAccessToken();
      await api.closeEpisode(token, episode.id);
      await load();
    } catch (e) {
      setSubmitError(e instanceof Error ? e.message : "Failed to close episode");
    } finally {
      setSubmitting(false);
    }
  }

  if (loading) {
    return <p className="text-gray-400">Loading…</p>;
  }
  if (error) {
    return <p className="text-red-400">{error}</p>;
  }
  if (!episode) {
    return null;
  }

  const firstFrameTakenAt = episode.frames[0]?.taken_at;
  const eatingLabel =
    episode.wearer_eating === true ? "Eating" : episode.wearer_eating === false ? "Not eating" : "Unknown";
  const confidencePct =
    episode.wearer_confidence != null ? ` (${Math.round(episode.wearer_confidence * 100)}%)` : "";

  return (
    <div className="mx-auto max-w-md space-y-6 pb-28">
      <div>
        <h2 className="text-lg font-semibold">
          {formatTimeRange(episode.opened_at, episode.last_food_at)}
          <span className="ml-2 text-sm font-normal text-gray-400">
            {formatDuration(episode.opened_at, episode.last_food_at)}
          </span>
        </h2>
        <p className="text-sm text-gray-300">
          Model thinks: <strong>{eatingLabel}</strong>
          {confidencePct}
        </p>
        {episode.wearer_evidence && (
          <p className="text-xs text-gray-500">{episode.wearer_evidence}</p>
        )}
        {readOnly && (
          <p className="mt-2 text-sm text-amber-400">Already {episode.state}</p>
        )}
      </div>

      {episode.frames.length > 0 && (
        <div className="flex snap-x gap-2 overflow-x-auto pb-2">
          {episode.frames.map((frame, i) => {
            const caption = firstFrameTakenAt
              ? formatOffset(frame.taken_at, firstFrameTakenAt)
              : "";
            const content = frame.url ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={frame.url}
                alt={`Frame ${i + 1} at ${caption}`}
                className="h-28 w-auto snap-start rounded"
              />
            ) : (
              <div className="h-28 w-20 flex-shrink-0 snap-start rounded bg-gray-800" />
            );
            return (
              <a
                key={frame.photo_id}
                href={frame.url ?? undefined}
                target={frame.url ? "_blank" : undefined}
                rel={frame.url ? "noreferrer" : undefined}
                className="flex flex-shrink-0 flex-col items-center gap-1"
              >
                {content}
                <span className="text-[10px] text-gray-500">{caption}</span>
              </a>
            );
          })}
        </div>
      )}

      {episode.state === "dismissed" ? (
        <div className="rounded-lg border border-gray-800 p-3 text-sm text-gray-300">
          Dismissed — {dismissReasonLabel(episode.confirmation?.dismiss_reason)}
        </div>
      ) : episode.state === "confirmed" && episode.confirmation ? (
        <div className="space-y-3">
          {episode.confirmation.final_items.map((fi, i) => (
            <div key={i} className="rounded-lg border border-gray-800 p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-medium">{fi.dish_name}</span>
                {fi.source === "user" && (
                  <span className="rounded-full bg-blue-900 px-2 py-0.5 text-xs text-blue-300">
                    you added
                  </span>
                )}
              </div>
              <p className="text-xs text-gray-400">
                {Math.round(fi.consumed_fraction * 100)}% ·{" "}
                {Math.round(fi.nutrition_consumed.calories)} cal
              </p>
            </div>
          ))}
          {episode.confirmation.removed_item_indexes.length > 0 && (
            <div className="space-y-1">
              <p className="text-xs text-gray-500">Removed</p>
              {episode.confirmation.removed_item_indexes.map((idx) => {
                const cartItem = cartByIndex.get(idx);
                if (!cartItem) return null;
                return (
                  <p key={idx} className="text-sm text-gray-500 line-through">
                    {cartItem.dish_name}
                  </p>
                );
              })}
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((item) => {
            const cartItem = cartByIndex.get(item.index);
            if (!cartItem) return null;
            const modelHint = `model: ${Math.round(cartItem.consumed_fraction * 100)}%`;
            const consumedCalories = Math.round(
              cartItem.nutrition_full_portion.calories * item.consumed_fraction
            );
            const displayName = item.dish_name || cartItem.dish_name;
            const nameIsEmpty = item.keep && item.dish_name.trim().length === 0;
            return (
              <div
                key={item.index}
                className={`rounded-lg border border-gray-800 p-3 ${
                  !item.keep ? "opacity-50" : ""
                }`}
              >
                <div className="flex items-start gap-3">
                  <input
                    type="checkbox"
                    checked={item.keep}
                    disabled={readOnly}
                    onChange={(e) => updateItem(item.index, { keep: e.target.checked })}
                    aria-label={`Keep ${displayName}`}
                    className="mt-1.5"
                  />
                  <div className="flex-1 space-y-1">
                    <input
                      type="text"
                      value={item.dish_name}
                      disabled={readOnly}
                      onChange={(e) => updateItem(item.index, { dish_name: e.target.value })}
                      aria-label={`Dish name for item ${item.index + 1}`}
                      className={`w-full rounded border border-gray-800 bg-gray-900 px-2 py-1 text-sm ${
                        !item.keep ? "line-through" : ""
                      }`}
                    />
                    {nameIsEmpty && (
                      <p className="text-xs text-red-400">Dish name can&apos;t be empty</p>
                    )}
                    <p className="text-xs text-gray-500">
                      {[cartItem.brand, cartItem.portion_size_start].filter(Boolean).join(" · ")}
                    </p>
                    <div className="flex items-center gap-2">
                      <select
                        value={item.consumed_fraction}
                        disabled={readOnly}
                        onChange={(e) =>
                          updateItem(item.index, { consumed_fraction: Number(e.target.value) })
                        }
                        aria-label={`Amount eaten of ${displayName}`}
                        className="rounded border border-gray-800 bg-gray-900 px-2 py-1 text-sm"
                      >
                        {FRACTION_OPTIONS.map((f) => (
                          <option key={f} value={f}>
                            {Math.round(f * 100)}%
                          </option>
                        ))}
                      </select>
                      <span className="text-xs text-gray-500">{modelHint}</span>
                    </div>
                    <p className="text-xs text-gray-400">{consumedCalories} cal</p>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {!readOnly && (
        <div className="space-y-3">
          {added.map((row, idx) => (
            <div key={idx} className="rounded-lg border border-gray-800 p-3">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    placeholder="Dish name"
                    value={row.dish_name}
                    onChange={(e) => updateAdded(idx, { dish_name: e.target.value })}
                    aria-label="Added item name"
                    className="w-full rounded border border-gray-800 bg-gray-900 px-2 py-1 text-sm"
                  />
                  <button
                    onClick={() => removeAdded(idx)}
                    className="text-xs text-gray-500 hover:text-red-400"
                  >
                    Remove
                  </button>
                </div>
                <div className="flex items-center gap-2">
                  <select
                    value={row.consumed_fraction}
                    onChange={(e) =>
                      updateAdded(idx, { consumed_fraction: Number(e.target.value) })
                    }
                    aria-label="Amount eaten of added item"
                    className="rounded border border-gray-800 bg-gray-900 px-2 py-1 text-sm"
                  >
                    {FRACTION_OPTIONS.map((f) => (
                      <option key={f} value={f}>
                        {Math.round(f * 100)}%
                      </option>
                    ))}
                  </select>
                  <input
                    type="number"
                    placeholder="calories (optional)"
                    value={row.calories}
                    onChange={(e) => updateAdded(idx, { calories: e.target.value })}
                    aria-label="Calories of added item"
                    className="w-36 rounded border border-gray-800 bg-gray-900 px-2 py-1 text-sm"
                  />
                </div>
              </div>
            </div>
          ))}
          <button
            onClick={addBlankItem}
            className="w-full rounded border border-dashed border-gray-700 py-2 text-sm text-gray-300 hover:bg-gray-900"
          >
            + Add item I ate
          </button>
        </div>
      )}

      {episode.state === "open" && (
        <button
          onClick={handleFinishNow}
          disabled={submitting}
          className="w-full rounded bg-white py-2 text-sm font-medium text-black disabled:opacity-50"
        >
          Finish now
        </button>
      )}

      <details className="rounded border border-gray-800 p-3 text-sm">
        <summary className="cursor-pointer text-gray-300">Model outputs</summary>
        <div className="mt-2 space-y-2">
          {episode.analyses.map((a) => (
            <div key={a.id} className="text-xs text-gray-400">
              {a.provider} · {a.model} · {a.latency_ms ?? "?"}ms · $
              {a.cost_usd != null ? a.cost_usd.toFixed(4) : "?"} · eating:{" "}
              {a.wearer_eating === null ? "?" : String(a.wearer_eating)} · {a.item_count} items
              {a.error ? ` · error: ${a.error}` : ""}
            </div>
          ))}
        </div>
      </details>

      {submitError && <p className="text-sm text-red-400">{submitError}</p>}

      {(canConfirm || canDismiss) && (
        <div className="fixed inset-x-0 bottom-0 border-t border-gray-800 bg-gray-950 p-4">
          <div className="mx-auto max-w-md space-y-2">
            {episode.state === "closed" && (
              <p className="text-xs text-amber-400">
                Analysis pending — you can dismiss if you weren&apos;t eating.
              </p>
            )}
            {canConfirm && (
              <button
                onClick={handleConfirm}
                disabled={submitting || confirmCount === 0 || hasEmptyKeptName}
                className="w-full rounded bg-white py-2 text-sm font-medium text-black disabled:opacity-50"
              >
                Confirm {confirmCount} items
              </button>
            )}
            <div className="flex items-center gap-2">
              <button
                onClick={handleDismiss}
                disabled={submitting}
                className="flex-1 rounded border border-gray-700 py-2 text-sm text-gray-300 disabled:opacity-50"
              >
                Dismiss — I wasn&apos;t eating
              </button>
              <select
                value={dismissReason}
                onChange={(e) => setDismissReason(e.target.value as DismissReason)}
                aria-label="Dismiss reason"
                className="rounded border border-gray-700 bg-gray-900 px-2 py-2 text-sm"
              >
                {DISMISS_REASONS.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

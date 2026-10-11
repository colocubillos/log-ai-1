"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { getAccessToken } from "@/lib/supabase/token";
import CartEditor, {
  cartIsValid,
  lookupGrams,
  parseGrams,
  snapFraction,
  userRowNutrition,
  type CartRow,
} from "@/components/CartEditor";
import type {
  AddedItem,
  ConfirmItem,
  DismissReason,
  EpisodeDetail,
} from "@/lib/types/episodes";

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

// Cart rows for an episode: the model's items, overlaid with the wearer's
// last review when the episode was already confirmed, plus the items they
// added then.
function rowsOf(detail: EpisodeDetail): CartRow[] {
  const finals = detail.state === "confirmed" ? detail.confirmation?.final_items ?? [] : [];
  const finalByIndex = new Map(finals.filter((f) => f.source === "model").map((f) => [f.index, f]));
  const reviewed = finals.length > 0;
  const modelRows: CartRow[] = detail.cart.map((c) => {
    const final = finalByIndex.get(c.index);
    // A reviewed row's numbers are the review's: its full portion is
    // consumed / fraction, at the review's grams.
    const fraction = final?.consumed_fraction ?? c.consumed_fraction;
    const reviewedFull = final && fraction > 0 ? final.nutrition_consumed.calories / fraction : null;
    const baseGrams = final?.grams ?? c.portion_grams_start;
    return {
      key: `model-${c.index}`,
      index: c.index,
      keep: reviewed ? final !== undefined : true,
      dish_name: final?.dish_name ?? c.dish_name,
      consumed_fraction: snapFraction(fraction),
      calories: "",
      fullCalories: reviewedFull ?? c.nutrition_full_portion.calories,
      hint: c.portion_size_start,
      grams: baseGrams ? String(Math.round(baseGrams)) : "",
      brand: (final ? final.brand : c.brand) ?? "",
      baseGrams: baseGrams || 0,
      source: final?.nutrition_source ?? c.nutrition_source,
      refName: final ? null : c.food_ref_name,
      modelFraction: c.consumed_fraction,
    };
  });
  const userRows: CartRow[] = finals
    .filter((f) => f.source === "user")
    .map((f, i) => ({
      key: `user-${i}`,
      index: null,
      keep: true,
      dish_name: f.dish_name,
      consumed_fraction: snapFraction(f.consumed_fraction),
      calories: String(Math.round(f.nutrition_consumed.calories)),
      fullCalories: 0,
      hint: "you added",
      grams: f.grams ? String(Math.round(f.grams)) : "",
      brand: f.brand ?? "",
      baseGrams: f.grams ?? 0,
      source: f.nutrition_source,
      saved: f.nutrition_consumed,
    }));
  return [...modelRows, ...userRows];
}

export default function EpisodeDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const episodeId = params.id;

  const [episode, setEpisode] = useState<EpisodeDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [rows, setRows] = useState<CartRow[]>([]);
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
      setRows(rowsOf(detail));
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

  const confirmCount = rows.filter((r) => r.keep && (r.index !== null || r.dish_name.trim())).length;
  // A confirmed episode stays editable: re-confirming replaces its meal's items.
  const editable = episode?.state === "analyzed" || episode?.state === "confirmed";
  const canDismiss = editable || episode?.state === "closed";

  function goBack() {
    if (window.history.length > 1) router.back();
    else router.push("/episodes");
  }

  async function handleConfirm() {
    if (!episode) return;
    setSubmitting(true);
    setSubmitError(null);
    try {
      const token = await getAccessToken();
      const modelName = new Map(episode.cart.map((c) => [c.index, c.dish_name]));
      const initial = new Map(rowsOf(episode).map((r) => [r.key, r]));
      const confirmItems: ConfirmItem[] = rows
        .filter((r) => r.index !== null)
        .map((r) => {
          const trimmedName = r.dish_name.trim();
          // Omit dish_name when blank (server keeps the model's name) or
          // unchanged from the model's value — only send real overrides.
          const includeName = trimmedName.length > 0 && trimmedName !== modelName.get(r.index as number);
          // Grams and brand only when edited: either one re-grounds the item.
          const before = initial.get(r.key);
          const grams = parseGrams(r.grams);
          return {
            index: r.index as number,
            keep: r.keep,
            consumed_fraction: r.consumed_fraction,
            ...(includeName ? { dish_name: trimmedName } : {}),
            ...(grams > 0 && r.grams !== before?.grams ? { grams } : {}),
            ...(r.brand.trim() !== (before?.brand ?? "").trim() ? { brand: r.brand.trim() } : {}),
          };
        });
      const addedItems: AddedItem[] = rows
        .filter((r) => r.index === null && r.dish_name.trim().length > 0)
        .map((r) => ({
          dish_name: r.dish_name.trim(),
          consumed_fraction: r.consumed_fraction,
          brand: r.brand.trim() || null,
          ...lookupGrams(r, initial.get(r.key)),
          ...userRowNutrition(r),
        }));
      await api.confirmEpisode(token, episode.id, {
        items: confirmItems,
        added_items: addedItems,
      });
      goBack();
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
      goBack();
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
        {episode.state === "confirmed" && (
          <p className="mt-2 text-sm text-green-400">Reviewed · edits replace the logged meal</p>
        )}
        {episode.state === "analyzed" && episode.meal_id && (
          <p className="mt-2 text-sm text-amber-400">Auto-logged · review it below</p>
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
      ) : (
        <CartEditor rows={rows} onChange={setRows} readOnly={!editable} />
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

      {canDismiss && (
        <div className="fixed inset-x-0 bottom-0 border-t border-gray-800 bg-gray-950 p-4">
          <div className="mx-auto max-w-md space-y-2">
            {episode.state === "closed" && (
              <p className="text-xs text-amber-400">
                Analysis pending — you can dismiss if you weren&apos;t eating.
              </p>
            )}
            {editable && (
              <button
                onClick={handleConfirm}
                disabled={submitting || !cartIsValid(rows)}
                className="w-full rounded bg-white py-2 text-sm font-medium text-black disabled:opacity-50"
              >
                {episode.state === "confirmed" ? "Save" : "Confirm"} {confirmCount} items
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

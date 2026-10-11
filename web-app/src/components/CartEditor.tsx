"use client";

// Item-list editor shared by the episode cart (/episodes/[id]) and the
// History inline editor for manual meals.
//
// Two kinds of row:
// - model rows (`index` set): an item the vision model found. The wearer can
//   drop it, rename it and pick how much was eaten; calories follow from the
//   model's full-portion estimate.
// - user rows (`index` null): typed in by the wearer, with calories eaten.
//
// Every row has editable grams and brand and a badge for where its numbers
// came from. The server re-grounds a row whose name, brand or grams changed
// (USDA / brand lookup) on save; until then the preview scales the row's
// numbers by grams (its per-100 g values), and a new name with no calories
// shows "looked up on save".

export const FRACTION_OPTIONS = [0, 0.25, 0.5, 0.75, 1] as const;

export function snapFraction(value: number): number {
  return FRACTION_OPTIONS.reduce((closest, candidate) =>
    Math.abs(candidate - value) < Math.abs(closest - value) ? candidate : closest
  );
}

interface Macros {
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
}

export interface CartRow {
  key: string;
  index: number | null;
  keep: boolean;
  dish_name: string;
  consumed_fraction: number;
  // User rows: calories eaten, as typed.
  calories: string;
  // Model rows: the model's full-portion calories.
  fullCalories: number;
  // Portion line under the name.
  hint: string;
  // Full-portion grams (model rows) or grams eaten (user rows); "" = unknown.
  grams: string;
  brand: string;
  // The grams that fullCalories / saved belong to; 0 = unknown.
  baseGrams: number;
  // nutrition_source (usda_fndds, brand_crawl, vlm_estimate, manual, ...) and
  // the matched reference food's name.
  source?: string | null;
  refName?: string | null;
  // Model rows: the model's fraction. User rows: the saved nutrition, so an
  // edit that only renames keeps the macros and a calorie change scales them.
  modelFraction?: number;
  saved?: Macros;
}

export function blankRow(): CartRow {
  return {
    key: crypto.randomUUID(),
    index: null,
    keep: true,
    dish_name: "",
    consumed_fraction: 1,
    calories: "",
    fullCalories: 0,
    hint: "",
    grams: "",
    brand: "",
    baseGrams: 0,
  };
}

export function sourceLabel(source: string | null | undefined): string | null {
  if (!source) return null;
  if (source.startsWith("usda")) return "USDA";
  if (source === "off" || source === "brand_crawl" || source === "packaged_brand") return "Brand";
  if (source === "vlm_estimate" || source === "visual_estimate") return "AI estimate";
  if (source === "manual") return "Manual";
  return source;
}

export function SourceBadge({ source }: { source: string | null | undefined }) {
  const label = sourceLabel(source);
  if (!label) return null;
  return <span className="rounded bg-gray-900 px-1.5 text-[10px] text-gray-400">{label}</span>;
}

export function parseGrams(value: string): number {
  const n = Number(value);
  return value.trim() !== "" && Number.isFinite(n) && n > 0 ? Math.min(n, 5000) : 0;
}

// grams / baseGrams, or 1 when either is unknown.
function gramsRatio(row: CartRow): number {
  const grams = parseGrams(row.grams);
  return grams > 0 && row.baseGrams > 0 ? grams / row.baseGrams : 1;
}

// Calories and macros of a user row: the typed calories, with the saved
// macros scaled by the same ratio. A grams edit rescales the calories field
// itself (see CartEditor), so this stays the single source for user rows.
export function userRowNutrition(row: CartRow): Macros {
  const calories = row.calories.trim() === "" ? 0 : Math.max(0, Math.round(Number(row.calories)) || 0);
  const saved = row.saved;
  if (!saved) return { calories, protein_g: 0, carbs_g: 0, fat_g: 0 };
  const ratio = saved.calories > 0 ? calories / saved.calories : 1;
  return {
    calories,
    protein_g: Math.round(saved.protein_g * ratio),
    carbs_g: Math.round(saved.carbs_g * ratio),
    fat_g: Math.round(saved.fat_g * ratio),
  };
}

export function rowCalories(row: CartRow): number {
  if (!row.keep) return 0;
  return row.index === null
    ? userRowNutrition(row).calories
    : Math.round(row.fullCalories * gramsRatio(row) * row.consumed_fraction);
}

// A user row whose name will be looked up on save (no calories typed).
function awaitsLookup(row: CartRow): boolean {
  return row.index === null && row.dish_name.trim() !== "" && row.calories.trim() === "";
}

export function cartIsValid(rows: CartRow[]): boolean {
  const kept = rows.filter((r) => r.keep && (r.index !== null || r.dish_name.trim()));
  return kept.length > 0 && !rows.some((r) => r.keep && r.index !== null && !r.dish_name.trim());
}

const inputClass = "rounded border border-gray-800 bg-gray-900 px-2 py-1 text-sm";

function FractionSelect({
  value,
  disabled,
  label,
  onChange,
}: {
  value: number;
  disabled: boolean;
  label: string;
  onChange: (value: number) => void;
}) {
  return (
    <select
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(Number(e.target.value))}
      aria-label={label}
      className={inputClass}
    >
      {FRACTION_OPTIONS.map((f) => (
        <option key={f} value={f}>
          {Math.round(f * 100)}%
        </option>
      ))}
    </select>
  );
}

export default function CartEditor({
  rows,
  onChange,
  readOnly = false,
}: {
  rows: CartRow[];
  onChange: (rows: CartRow[]) => void;
  readOnly?: boolean;
}) {
  function update(key: string, patch: Partial<CartRow>) {
    onChange(rows.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  }

  // User rows: calories follow grams (per-100 g preview) once both are known.
  function setUserGrams(row: CartRow, grams: string) {
    const from = parseGrams(row.grams) || row.baseGrams;
    const to = parseGrams(grams);
    const kcal = Number(row.calories);
    const patch: Partial<CartRow> = { grams };
    if (from > 0 && to > 0 && row.calories.trim() !== "" && Number.isFinite(kcal)) {
      patch.calories = String(Math.round((kcal * to) / from));
    }
    update(row.key, patch);
  }

  function detailInputs(row: CartRow, name: string, onGrams: (value: string) => void) {
    return (
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="number"
          min={0}
          max={5000}
          placeholder="grams"
          value={row.grams}
          disabled={readOnly}
          onChange={(e) => onGrams(e.target.value)}
          aria-label={`Grams of ${name}`}
          className={`w-24 ${inputClass}`}
        />
        <input
          type="text"
          placeholder="brand"
          value={row.brand}
          disabled={readOnly}
          onChange={(e) => update(row.key, { brand: e.target.value })}
          aria-label={`Brand of ${name}`}
          className={`w-36 ${inputClass}`}
        />
        <SourceBadge source={row.source} />
      </div>
    );
  }

  function refLine(row: CartRow) {
    return row.refName ? <p className="text-xs text-gray-500">matched: {row.refName}</p> : null;
  }

  return (
    <div className="space-y-3">
      {rows.map((row) => {
        const name = row.dish_name || "item";
        if (row.index !== null) {
          return (
            <div
              key={row.key}
              className={`rounded-lg border border-gray-800 p-3 ${!row.keep ? "opacity-50" : ""}`}
            >
              <div className="flex items-start gap-3">
                <input
                  type="checkbox"
                  checked={row.keep}
                  disabled={readOnly}
                  onChange={(e) => update(row.key, { keep: e.target.checked })}
                  aria-label={`Keep ${name}`}
                  className="mt-1.5"
                />
                <div className="flex-1 space-y-1">
                  <input
                    type="text"
                    value={row.dish_name}
                    disabled={readOnly}
                    onChange={(e) => update(row.key, { dish_name: e.target.value })}
                    aria-label={`Dish name for item ${row.index + 1}`}
                    className={`w-full ${inputClass} ${!row.keep ? "line-through" : ""}`}
                  />
                  {row.keep && !row.dish_name.trim() && (
                    <p className="text-xs text-red-400">Dish name can&apos;t be empty</p>
                  )}
                  {row.hint && <p className="text-xs text-gray-500">{row.hint}</p>}
                  {refLine(row)}
                  {detailInputs(row, name, (grams) => update(row.key, { grams }))}
                  <div className="flex items-center gap-2">
                    <FractionSelect
                      value={row.consumed_fraction}
                      disabled={readOnly}
                      label={`Amount eaten of ${name}`}
                      onChange={(v) => update(row.key, { consumed_fraction: v })}
                    />
                    {row.modelFraction !== undefined && (
                      <span className="text-xs text-gray-500">
                        model: {Math.round(row.modelFraction * 100)}%
                      </span>
                    )}
                  </div>
                  <p className="text-xs text-gray-400">{rowCalories(row)} cal</p>
                </div>
              </div>
            </div>
          );
        }
        return (
          <div key={row.key} className="rounded-lg border border-gray-800 p-3">
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  placeholder="Dish name"
                  value={row.dish_name}
                  disabled={readOnly}
                  onChange={(e) => update(row.key, { dish_name: e.target.value })}
                  aria-label="Item name"
                  className={`w-full ${inputClass}`}
                />
                {!readOnly && (
                  <button
                    onClick={() => onChange(rows.filter((r) => r.key !== row.key))}
                    className="text-xs text-gray-500 hover:text-red-400"
                  >
                    Remove
                  </button>
                )}
              </div>
              {row.hint && <p className="text-xs text-gray-500">{row.hint}</p>}
              {refLine(row)}
              {detailInputs(row, name, (grams) => setUserGrams(row, grams))}
              <div className="flex items-center gap-2">
                <FractionSelect
                  value={row.consumed_fraction}
                  disabled={readOnly}
                  label={`Amount eaten of ${name}`}
                  onChange={(v) => update(row.key, { consumed_fraction: v })}
                />
                <input
                  type="number"
                  min={0}
                  placeholder="calories eaten"
                  value={row.calories}
                  disabled={readOnly}
                  onChange={(e) => update(row.key, { calories: e.target.value })}
                  aria-label={`Calories of ${name}`}
                  className={`w-36 ${inputClass}`}
                />
              </div>
              {awaitsLookup(row) && (
                <p className="text-xs text-gray-500">Calories are looked up (USDA) on save</p>
              )}
            </div>
          </div>
        );
      })}
      {!readOnly && (
        <button
          onClick={() => onChange([...rows, blankRow()])}
          className="w-full rounded border border-dashed border-gray-700 py-2 text-sm text-gray-300 hover:bg-gray-900"
        >
          + Add item I ate
        </button>
      )}
    </div>
  );
}

// Grams to send with a user row. Sent (so the server looks the item up) when
// the grams were edited or the calories weren't; left out when only the
// calories were typed over, so the typed calories stand.
export function lookupGrams(row: CartRow, before?: CartRow): { grams?: number } {
  const grams = parseGrams(row.grams);
  if (!grams) return {};
  const gramsEdited = !before || row.grams !== before.grams;
  const caloriesEdited = before !== undefined && row.calories !== before.calories;
  return gramsEdited || !caloriesEdited ? { grams } : {};
}

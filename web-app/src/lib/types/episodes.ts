// Mirrors logai-server/app/models/schemas.py (Episode* models) and
// app/models/enums.py (EpisodeState, DismissReason) field-for-field.

export type EpisodeState = "open" | "closed" | "analyzed" | "confirmed" | "dismissed";

export type DismissReason = "not_eating" | "false_positive" | "duplicate" | "other";

export interface NutritionBlockResponse {
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  fiber_g: number;
  sugar_g: number;
  sodium_mg: number;
  water_ml: number;
}

export interface EpisodeCartItem {
  index: number;
  dish_name: string;
  brand: string | null;
  is_liquid: boolean;
  detection_method: string;
  portion_size_start: string;
  consumed_fraction: number;
  consumed_confidence: number;
  consumed_evidence: string;
  nutrition_full_portion: NutritionBlockResponse;
  nutrition_consumed: NutritionBlockResponse;
}

export interface EpisodeFrame {
  photo_id: string;
  taken_at: string;
  url: string | null;
}

export interface EpisodeAnalysisSummary {
  id: string;
  provider: string;
  model: string;
  prompt_version: string;
  latency_ms: number | null;
  cost_usd: number | null;
  wearer_eating: boolean | null;
  item_count: number;
  error: string | null;
}

export interface EpisodeSummary {
  id: string;
  state: string;
  opened_at: string;
  last_food_at: string;
  closed_at: string | null;
  frame_count: number;
  wearer_eating: boolean | null;
  wearer_confidence: number | null;
  item_count: number;
  thumbnail_url: string | null;
  meal_id: string | null;
}

export interface EpisodeDetail extends EpisodeSummary {
  frames: EpisodeFrame[];
  cart: EpisodeCartItem[];
  wearer_evidence: string;
  episode_notes: string;
  provider: string | null;
  model: string | null;
  prompt_version: string | null;
  analyses: EpisodeAnalysisSummary[];
}

export interface EpisodeListResponse {
  episodes: EpisodeSummary[];
}

export interface ConfirmItem {
  index: number;
  keep: boolean;
  consumed_fraction?: number;
  dish_name?: string;
}

export interface AddedItem {
  dish_name: string;
  consumed_fraction?: number;
  calories?: number;
  protein_g?: number;
  carbs_g?: number;
  fat_g?: number;
}

export interface EpisodeConfirmRequest {
  items: ConfirmItem[];
  added_items: AddedItem[];
}

export interface EpisodeDismissRequest {
  reason: DismissReason;
}

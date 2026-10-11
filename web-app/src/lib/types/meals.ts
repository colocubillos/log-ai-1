// Mirrors logai-server app/routers/meals.py, nutrition.py and profiles.py
// responses (rows come straight from the Supabase tables).

export interface MealItem {
  id: string;
  meal_id: string;
  dish_name: string;
  brand: string | null;
  portion_eaten_percent: number;
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
  fiber_g: number;
  sugar_g: number;
  sodium_mg: number;
  water_ml: number;
  portion_size: string | null;
  is_liquid: boolean;
  confidence: number | null;
  detection_method: "packaged_brand" | "visual_estimate" | "manual" | null;
  // Grounding (S3); null on older rows. grams = grams eaten.
  nutrition_source: string | null;
  food_ref_id: string | null;
  grams: number | null;
  food_reference: { name: string } | null;
}

export interface Meal {
  id: string;
  state: "active" | "closed";
  source: "necklace" | "phone" | "manual" | "web";
  started_at: string;
  total_calories: number;
  total_protein_g: number;
  total_carbs_g: number;
  total_fat_g: number;
  meal_items: MealItem[];
  // The eating episode that logged this meal; null for manual meals.
  episode: { id: string; state: string } | null;
  thumbnail_url: string | null;
}

export interface MealListResponse {
  meals: Meal[];
}

// Body item of PUT /api/v1/meals/{id}/items (MealItemInput).
export interface MealItemInput {
  dish_name: string;
  brand?: string | null;
  calories?: number;
  protein_g?: number;
  carbs_g?: number;
  fat_g?: number;
  portion_eaten_percent?: number;
  is_liquid?: boolean;
  // Grams eaten: with grams (or no calories) the server looks the item up.
  grams?: number;
}

export interface ManualMealRequest {
  dish_name: string;
  brand?: string | null;
  grams?: number;
  calories?: number;
  protein_g?: number;
  carbs_g?: number;
  fat_g?: number;
}

export interface NutritionDay {
  date: string;
  total_calories: number;
  total_protein_g: number;
  total_carbs_g: number;
  total_fat_g: number;
  total_fiber_g: number;
  total_sugar_g: number;
  total_sodium_mg: number;
  score: number | null;
  meal_count: number;
}

export interface NutritionDailyResponse {
  days: NutritionDay[];
}

export interface NutritionScoreResponse {
  date: string;
  score: number;
  total_calories: number;
  total_protein_g: number;
  total_carbs_g: number;
  total_fat_g: number;
  meal_count: number;
}

export interface Profile {
  id: string;
  display_name: string | null;
  calorie_goal: number | null;
  protein_goal_g: number | null;
  carb_goal_g: number | null;
  fat_goal_g: number | null;
  timezone: string | null;
}

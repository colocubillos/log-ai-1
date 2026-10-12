export const API_BASE_URL = process.env.EXPO_PUBLIC_API_URL ?? 'https://log-ai-1-staging.up.railway.app';

export interface ApiUser {
  username: string;
  name: string;
  age: number;
  weight_kg: number;
  height_cm: number;
  sex: 'male' | 'female';
  activity_level: string;
  goal: string;
  bmr: number;
  tdee: number;
  calorie_goal: number;
  protein_goal_g: number;
  carbs_goal_g: number;
  fats_goal_g: number;
  onboarded: boolean;
  created_at: string;
}

export interface StagingProfile {
  id: string;
  display_name: string | null;
  height_cm: number | null;
  weight_kg: number | null;
  age: number | null;
  sex: 'male' | 'female' | null;
  activity_level: string | null;
  goal: string | null;
  calorie_goal: number | null;
  protein_goal_g: number | null;
  carb_goal_g: number | null;
  fat_goal_g: number | null;
  onboarded: boolean;
}

export interface ProfilePayload {
  display_name: string;
  age: number;
  weight_kg: number;
  height_cm: number;
  sex: 'male' | 'female';
  activity_level: string;
  goal: string;
}

export interface MealData {
  food_detected: boolean;
  dish_name: string;
  brand: string | null;
  calories: number;
  protein_g: number;
  carbs_g: number;
  fats_g: number;
  fiber_g: number;
  sugar_g: number;
  sodium_mg: number;
  water_ml: number;
  portion_size: string;
  portion_eaten_percent: number;
  is_liquid: boolean;
  confidence_percent: number;
}

export interface Meal {
  timestamp: string;
  photo_filename: string | null;
  data: MealData;
}

export interface TodayResponse {
  date: string;
  total_calories: number;
  total_protein_g: number;
  total_carbs_g: number;
  total_fats_g: number;
  total_water_ml: number;
  total_liquids: { name: string; water_ml: number; calories: number }[];
  meals: Meal[];
  user?: { name: string };
  goals?: {
    calorie_goal: number;
    protein_goal_g: number;
    carbs_goal_g: number;
    fats_goal_g: number;
    water_goal_ml: number;
  };
}

export interface StagingMealItem {
  id?: string;
  dish_name: string;
  brand?: string | null;
  calories: number | null;
  protein_g?: number | null;
  carbs_g?: number | null;
  fat_g?: number | null;
  fiber_g?: number | null;
  sugar_g?: number | null;
  sodium_mg?: number | null;
  water_ml?: number | null;
  portion_size?: string | null;
  portion_eaten_percent?: number | null;
  is_liquid?: boolean;
  grams?: number | null;
  nutrition_source?: string | null;
  confidence?: number | null;
}

export interface StagingMeal {
  id: string;
  started_at: string;
  total_calories: number | null;
  meal_items: StagingMealItem[];
}

export interface ListMeal extends StagingMeal {
  source: string;
  thumbnail_url: string | null;
  episode: { id: string; state: string } | null;
}

export interface Nutrition {
  calories: number;
  protein_g: number;
  carbs_g: number;
  fat_g: number;
}

export interface CartItem {
  index: number;
  dish_name: string;
  brand: string | null;
  portion_grams_start: number;
  nutrition_source: string | null;
  consumed_fraction: number;
  nutrition_consumed: Nutrition;
}

export interface FinalItem {
  index: number | null;
  dish_name: string;
  brand: string | null;
  grams: number | null;
  consumed_fraction: number;
  nutrition_source: string | null;
  nutrition_consumed: Nutrition;
}

export interface EpisodeDetail {
  id: string;
  state: string;
  meal_id: string | null;
  frames: { photo_id: string; taken_at: string; url: string | null }[];
  cart: CartItem[];
  confirmation: { final_items: FinalItem[]; removed_item_indexes: number[] } | null;
}

export interface ConfirmBody {
  items: { index: number; keep: boolean; consumed_fraction?: number; grams?: number; dish_name?: string; brand?: string }[];
  added_items: { dish_name: string; grams?: number; consumed_fraction: number; calories: number; protein_g: number; carbs_g: number; fat_g: number; brand?: string }[];
}

export interface StagingToday {
  date: string;
  total_calories: number;
  total_protein_g: number;
  total_carbs_g: number;
  total_fat_g: number;
  total_water_ml: number;
  total_liquids: { name: string; water_ml: number; calories: number }[];
  meals: StagingMeal[];
  goals: {
    calorie_goal: number | null;
    protein_goal_g: number | null;
    carb_goal_g: number | null;
    fat_goal_g: number | null;
    water_goal_ml: number;
  } | null;
}

class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, options: RequestInit = {}, token?: string | null): Promise<T> {
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string> | undefined),
  };
  if (!(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
  }
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_BASE_URL}${path}`, { ...options, headers });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new ApiError(res.status, json?.error || `Request failed (${res.status})`);
  }
  return json as T;
}

export const api = {
  getProfile(token: string) {
    return request<StagingProfile>('/api/v1/profiles/me', { method: 'GET' }, token);
  },
  updateProfile(token: string, payload: Partial<ProfilePayload>) {
    return request<StagingProfile>('/api/v1/profiles/me', { method: 'PATCH', body: JSON.stringify(payload) }, token);
  },
  getMealsToday(token: string) {
    const tz = encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone);
    return request<StagingToday>(`/api/v1/meals/today?tz=${tz}`, { method: 'GET' }, token);
  },
  getListMeals(token: string, date?: string) {
    const tz = encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone);
    const q = date ? `?date=${date}&tz=${tz}` : '';
    return request<{ meals: ListMeal[] }>(`/api/v1/meals${q}`, { method: 'GET' }, token).then((r) => r.meals);
  },
  getLastUpload(token: string) {
    return request<{ last_upload_at: string | null }>('/api/v1/uploads/latest', { method: 'GET' }, token);
  },
  getEpisode(token: string, id: string) {
    return request<EpisodeDetail>(`/api/v1/episodes/${id}`, { method: 'GET' }, token);
  },
  confirmEpisode(token: string, id: string, body: ConfirmBody) {
    return request<{ status: string; meal_id: string }>(`/api/v1/episodes/${id}/confirm`, { method: 'POST', body: JSON.stringify(body) }, token);
  },
  dismissEpisode(token: string, id: string) {
    return request<{ status: string }>(`/api/v1/episodes/${id}/dismiss`, { method: 'POST', body: JSON.stringify({}) }, token);
  },
  replaceMealItems(token: string, mealId: string, items: object[]) {
    return request<{ status: string }>(`/api/v1/meals/${mealId}/items`, { method: 'PUT', body: JSON.stringify({ items }) }, token);
  },
  getToday(token: string) {
    return request<TodayResponse>('/today', { method: 'GET' }, token);
  },
  getMeals(token: string) {
    return request<Meal[]>('/meals', { method: 'GET' }, token);
  },
  addMeal(token: string, payload: Partial<MealData> & { dish_name: string }) {
    return request<{ status: string; meal: Meal }>('/meals/add', { method: 'POST', body: JSON.stringify(payload) }, token);
  },
  deleteMeal(token: string, timestamp: string) {
    return request<{ status: string }>('/meals/delete', { method: 'POST', body: JSON.stringify({ timestamp }) }, token);
  },
  getBattery(token: string) {
    return request<{ level: number | null }>('/battery', { method: 'GET' }, token);
  },
  uploadPhoto(token: string, fileUri: string) {
    const form = new FormData();
    form.append('photo', {
      uri: fileUri,
      name: 'photo.jpg',
      type: 'image/jpeg',
    } as unknown as Blob);
    return request<{ status: string; meal?: Meal }>('/upload', { method: 'POST', body: form }, token);
  },
};

export { ApiError };

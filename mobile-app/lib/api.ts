const baseUrl = process.env.EXPO_PUBLIC_API_URL;
if (!baseUrl) {
  throw new Error('EXPO_PUBLIC_API_URL is not set. Copy .env.example to .env.local and restart Expo.');
}
export const API_BASE_URL = baseUrl.replace(/\/+$/, '');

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
  /** 'active' = live meal: the wearer is still eating, numbers are a plate estimate that updates. */
  state?: string;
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
  createClaimCode(token: string, device_name: string) {
    return request<{ code: string; expires_in: number }>(
      '/api/v1/devices/claim-code',
      { method: 'POST', body: JSON.stringify({ device_name }) },
      token
    );
  },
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
  /** A necklace frame relayed by the phone: same eating-episode pipeline as the WiFi necklace. */
  uploadNecklacePhoto(token: string, photo: Blob) {
    const fd = new FormData();
    fd.append('photo', photo, 'necklace.jpg');
    fd.append('pipeline', 'episode');
    return request<{ status: string; photo_id: string; pipeline: string; eating: boolean | null }>(
      '/api/v1/uploads',
      { method: 'POST', body: fd },
      token
    );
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
};

export { ApiError };

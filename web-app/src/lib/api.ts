import type {
  EpisodeConfirmRequest,
  EpisodeDetail,
  EpisodeListResponse,
} from "@/lib/types/episodes";
import type {
  ManualMealRequest,
  MealItemInput,
  MealListResponse,
  NutritionDailyResponse,
  NutritionScoreResponse,
  Profile,
} from "@/lib/types/meals";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

// Mirrors the `pipeline` form field of POST /api/v1/uploads (logai-server
// app/routers/uploads.py): `legacy` is the one-photo-one-meal path, `episode`
// pushes the frame through the eating-episode state machine like a necklace.
export type UploadPipeline = "legacy" | "episode";

export interface UploadResponse {
  status: string;
  photo_id: string;
  pipeline: UploadPipeline;
}

async function parseResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const body: { error?: string } = await res.json().catch(() => ({}));
    throw new Error(body.error || `Request failed (${res.status})`);
  }
  return res.json();
}

async function request<T>(path: string, token: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      ...options.headers,
    },
  });
  return parseResponse<T>(res);
}

export const api = {
  // Meals of one local day (YYYY-MM-DD in the browser's time zone), or the
  // newest 100 when `date` is omitted.
  getMeals: (token: string, date?: string, tz?: string) =>
    request<MealListResponse>(
      date ? `/api/v1/meals?date=${date}&tz=${encodeURIComponent(tz || "UTC")}` : "/api/v1/meals",
      token
    ),
  addMeal: (token: string, data: ManualMealRequest) =>
    request<{ status: string; meal_id: string }>("/api/v1/meals", token, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  replaceMealItems: (token: string, mealId: string, items: MealItemInput[]) =>
    request<{ status: string; meal_id: string; items: number }>(`/api/v1/meals/${mealId}/items`, token, {
      method: "PUT",
      body: JSON.stringify({ items }),
    }),
  deleteMeal: (token: string, mealId: string) =>
    request<{ status: string }>(`/api/v1/meals/${mealId}`, token, { method: "DELETE" }),
  getProfile: (token: string) => request<Profile>("/api/v1/profiles/me", token),
  getNutritionScore: (token: string) => request<NutritionScoreResponse>("/api/v1/nutrition/score", token),
  getNutritionDaily: (token: string, days?: number) =>
    request<NutritionDailyResponse>(`/api/v1/nutrition/daily?days=${days || 7}`, token),
  getEpisodes: (token: string, state: string = "analyzed", limit: number = 20) =>
    request<EpisodeListResponse>(`/api/v1/episodes?state=${state}&limit=${limit}`, token),
  getEpisode: (token: string, id: string) =>
    request<EpisodeDetail>(`/api/v1/episodes/${id}`, token),
  confirmEpisode: (token: string, id: string, body: EpisodeConfirmRequest) =>
    request<{ status: string; meal_id: string | null; kept: number }>(
      `/api/v1/episodes/${id}/confirm`,
      token,
      { method: "POST", body: JSON.stringify(body) }
    ),
  dismissEpisode: (token: string, id: string, reason: string = "not_eating") =>
    request<{ status: string }>(`/api/v1/episodes/${id}/dismiss`, token, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  closeEpisode: (token: string, id: string) =>
    request<{ status: string; frame_count: number }>(`/api/v1/episodes/${id}/close`, token, {
      method: "POST",
    }),
  // Multipart upload of one camera frame. Content-Type is left to fetch so the
  // multipart boundary is set correctly; `photo` and `pipeline` are the exact
  // field names the backend reads.
  uploadFrame: async (token: string, blob: Blob, pipeline: UploadPipeline): Promise<UploadResponse> => {
    const form = new FormData();
    form.append("photo", blob, "frame.jpg");
    form.append("pipeline", pipeline);
    const res = await fetch(`${API_URL}/api/v1/uploads`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
      body: form,
    });
    return parseResponse<UploadResponse>(res);
  },
};

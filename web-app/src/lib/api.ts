import type {
  EpisodeConfirmRequest,
  EpisodeDetail,
  EpisodeListResponse,
} from "@/lib/types/episodes";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

async function request<T>(path: string, token: string, options: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      ...options.headers,
    },
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || `Request failed (${res.status})`);
  }
  return res.json();
}

export const api = {
  getToday: (token: string) => request<unknown>("/api/v1/meals/today", token),
  getMeals: (token: string) => request<unknown>("/api/v1/meals", token),
  addMeal: (token: string, data: Record<string, unknown>) =>
    request<unknown>("/api/v1/meals", token, { method: "POST", body: JSON.stringify(data) }),
  deleteMeal: (token: string, mealId: string) =>
    request<unknown>(`/api/v1/meals/${mealId}`, token, { method: "DELETE" }),
  getProfile: (token: string) => request<unknown>("/api/v1/profiles/me", token),
  updateProfile: (token: string, data: Record<string, unknown>) =>
    request<unknown>("/api/v1/profiles/me", token, { method: "PATCH", body: JSON.stringify(data) }),
  getNutritionScore: (token: string) => request<unknown>("/api/v1/nutrition/score", token),
  getNutritionDaily: (token: string, days?: number) =>
    request<unknown>(`/api/v1/nutrition/daily?days=${days || 7}`, token),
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
};

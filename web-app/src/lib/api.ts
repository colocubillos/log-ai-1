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
};

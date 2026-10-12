# log.ai mobile app

React Native (Expo Router) client for the log.ai wearable nutrition tracker. Talks to the
Flask backend at `https://log-ai-1-production.up.railway.app`.

## Setup

```bash
cd mobile-app
npm install --legacy-peer-deps
```

> **Why `--legacy-peer-deps`:** this project is on Expo SDK 54. Expo Router
> bundles an experimental web-preview UI (`@expo/ui` → Radix) that depends on a newer
> `react-dom` than the `react` version Expo currently pins, which makes plain `npm install`
> fail with an ERESOLVE error. `--legacy-peer-deps` skips that peer-dependency check; it
> doesn't affect the native app at runtime since none of that web-preview code path is used.

## Run it

```bash
npx expo start
```

Scan the QR code with the **Expo Go** app on your iPhone (or press `i` for the iOS Simulator).
Everything in this app — login, onboarding, dashboard, gallery, profile — runs fully in Expo Go.

## Auth flow

This is a closed system for exactly two people — there is no open registration. The backend
seeds two fixed accounts on startup (`FIXED_USERS` in `server.py`):

| Username | Password |
|----------|----------|
| `colo`   | `1234`   |
| `rishi`  | `1234`   |

1. **Login** with one of the two usernames above.
2. If that account hasn't completed onboarding yet (`user.onboarded === false`), the app shows
   the multi-step **onboarding** flow (name, age, weight, height, sex, activity level, goal).
   BMR/TDEE/macros get an instant on-device preview via the Mifflin-St Jeor formula
   (`lib/nutrition.ts`), then on submit the profile is POSTed to `/profile`, which asks GPT-4o-mini
   to personalize the calorie/macro targets (`estimate_goals_with_ai()` in `server.py`, with an
   automatic fallback to the plain formula if the AI call fails) and marks the account onboarded.
3. The auth token is persisted in `AsyncStorage`, so you stay logged in across app restarts.
4. Logging out (Profile tab) returns to the Login screen — onboarding state lives server-side
   per-username, so it's never repeated once completed, even after logout/reinstall.

## Device status

No Bluetooth. The necklace uploads over WiFi; the badge (`components/DeviceStatus.tsx`, on Home and
Meals) shows the age of the newest photo from `GET /api/v1/uploads/latest` ("Last upload 5 min ago",
green under 15 min), "No uploads yet", or "Status unknown" if the request fails.

## Project structure

```
app/
  _layout.tsx          root layout — auth-gated redirects (login/onboarding/tabs)
  login.tsx             username + password (colo / rishi)
  onboarding.tsx         multi-step profile + goal calculation, shown post-login if not onboarded
  edit-profile.tsx
  (tabs)/
    _layout.tsx         bottom tab bar
    index.tsx           Dashboard — calorie/macro rings, water, battery, today's meals
    gallery.tsx          Gallery — photo grid + fullscreen nutrition detail
    profile.tsx          Profile — stats, streak, edit, logout
components/             ProgressRing, PrimaryButton, OptionPicker, ExpandableMealCard, etc.
context/
  AuthContext.tsx        token/user persistence (AsyncStorage), login/logout/updateProfile
lib/
  api.ts                  fetch wrapper for the backend
  nutrition.ts            BMR/TDEE/macro calc (mirrors server.py, used for the onboarding preview)
  streak.ts                consecutive-day streak calc
  usePolling.ts            10s auto-refresh hook used by Dashboard & Gallery
constants/theme.ts        colors (white/black/#00c46a accent)
```

## Backend changes that ship with this app

`logai-server/server.py` gained:
- `seed_fixed_users()` — seeds exactly the `colo`/`rishi` accounts on startup (no open
  registration endpoint exists).
- `POST /login`, `POST /logout`, `POST /profile` — bcrypt-hashed passwords, opaque tokens
  stored per-user in `users.json`. `/profile` both completes onboarding (sets `onboarded: true`)
  and handles later edits.
- `estimate_goals_with_ai()` — asks GPT-4o-mini to personalize the Mifflin-St Jeor calorie/macro
  calc per goal and activity level, falling back to the plain formula if the AI call fails.
- Every data endpoint (`/today`, `/upload`, `/meals`, `/meals/add`, `/meals/delete`, `/photos`,
  `/photos/<filename>`, `/battery`) now accepts an optional `Authorization: Bearer <token>`
  header. With a valid token you get that user's own meals/photos; with no token (or an
  invalid one) it falls back to the original global store, so the necklace keeps working
  standalone without the app.
- `GET/POST /battery` — new, since the dashboard needs a battery reading and the original
  spec didn't include one.
- `bcrypt` added to `requirements.txt`.

**Railway storage note:** users and meals are written to local JSON files (`USERS_FILE`,
`DATA_FILE` env vars, default `/tmp/...`). Railway's default filesystem is ephemeral and gets
wiped on every redeploy unless you attach a persistent volume and point those env vars at it.

## Known follow-ups

- A leaked OpenAI key was found committed to this repo (as a literal filename under
  `logai-server/`). Revoke it in the OpenAI dashboard — this is unrelated to the mobile app
  but needs separate cleanup.

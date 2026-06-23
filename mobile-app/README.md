# log.ai mobile app

React Native (Expo Router) client for the log.ai wearable nutrition tracker. Talks to the
Flask backend at `https://log-ai-1-production.up.railway.app`.

## Setup

```bash
cd mobile-app
npm install --legacy-peer-deps
```

> **Why `--legacy-peer-deps`:** this project is on Expo SDK 56 (bleeding edge). Expo Router
> bundles an experimental web-preview UI (`@expo/ui` → Radix) that depends on a newer
> `react-dom` than the `react` version Expo currently pins, which makes plain `npm install`
> fail with an ERESOLVE error. `--legacy-peer-deps` skips that peer-dependency check; it
> doesn't affect the native app at runtime since none of that web-preview code path is used.

## Run it

```bash
npx expo start
```

Scan the QR code with the **Expo Go** app on your iPhone (or press `i` for the iOS Simulator).
Everything in this app — onboarding, signup/login, dashboard, gallery, profile — runs fully
in Expo Go.

## Auth flow

1. First launch → multi-step **onboarding** (name, age, weight, height, sex, activity level,
   goal). BMR/TDEE/macros are calculated on-device with the Mifflin-St Jeor formula
   (`lib/nutrition.ts`) for an instant preview, then recalculated and stored server-side at
   signup (`calculate_goals()` in `logai-server/server.py`) so both sides agree.
2. **Signup** (email + password) creates the account and logs you in.
3. The auth token is persisted in `AsyncStorage`, so you stay logged in across app restarts.
4. If you log out (Profile tab), you'll see a **Login** screen on next launch instead of
   onboarding again.

## BLE — important limitation

The spec called for BLE scanning for a device named `log.ai` plus running in **Expo Go**.
Those two requirements conflict: there is no real `expo-bluetooth` package, and the actual
BLE library for React Native (`react-native-ble-plx`) requires native code that Expo Go
cannot load.

**Current behavior:** the app always shows the grey "WiFi mode" indicator
(`context/BleContext.tsx`). The necklace talks to the backend directly over WiFi via
`POST /upload`; the phone does not relay photos. This keeps the app 100% Expo Go compatible.

**To add real BLE later:**
1. `npx expo install react-native-ble-plx`
2. Build a custom dev client: `npx expo run:ios` (or an EAS dev-client build) — Expo Go alone
   won't work once a native BLE module is added.
3. Replace the body of `BleProvider` in `context/BleContext.tsx` with a scanner that looks
   for a device named `log.ai`, connects, reassembles incoming 512-byte JPEG chunks, and
   calls `api.uploadPhoto()` with the result. Flip `mode` to `'ble'` once connected, and
   add reconnect-on-disconnect logic.

## Project structure

```
app/
  _layout.tsx          root layout — auth-gated redirects (onboarding/login/signup/tabs)
  onboarding.tsx        multi-step profile + goal calculation
  signup.tsx / login.tsx
  edit-profile.tsx
  (tabs)/
    _layout.tsx         bottom tab bar
    index.tsx           Dashboard — calorie/macro rings, water, battery, today's meals
    gallery.tsx          Gallery — photo grid + fullscreen nutrition detail
    profile.tsx          Profile — stats, streak, edit, logout
components/             ProgressRing, PrimaryButton, OptionPicker, etc.
context/
  AuthContext.tsx        token/user persistence (AsyncStorage), register/login/logout
  BleContext.tsx          BLE status (stubbed — see above)
lib/
  api.ts                  fetch wrapper for the backend
  nutrition.ts            BMR/TDEE/macro calc (mirrors server.py)
  streak.ts                consecutive-day streak calc
  usePolling.ts            10s auto-refresh hook used by Dashboard & Gallery
constants/theme.ts        colors (white/black/#00c46a accent)
```

## Backend changes that ship with this app

`logai-server/server.py` gained:
- `POST /register`, `POST /login`, `POST /logout`, `POST /profile` — bcrypt-hashed passwords,
  opaque tokens stored per-user in `users.json`.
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

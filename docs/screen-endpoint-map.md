# Screen to endpoint map: main's Expo app vs staging API

Phase 1a of the build checklist. Source: `mobile-app/lib/api.ts` and the screens that call it (read-only; no code changed).

- Old API (Flask, `main`, live): `https://log-ai-1-production.up.railway.app` (hard-coded as `API_BASE_URL`). Never touched before Phase 6.
- New API (FastAPI, `staging`): `log-ai-1-staging.up.railway.app`, routes under `/api/v1`.
- Auth changes everywhere: old = `POST /login` returning a custom token; new = Supabase Auth, then `Authorization: Bearer <Supabase access token>`.

**Demo** column: **YES** = needed Thursday 15 Oct. Gap column: what has to change in the app or the backend.

## Screens

| Screen (file) | Old Flask call | Staging equivalent | Demo | Gap / work |
|---|---|---|---|---|
| Login (`app/login.tsx`, `AuthContext.login`) | `POST /login` {username, password} -> {token, user} | **Supabase Auth** `signInWithPassword` (client side), then `GET /api/v1/profiles/me` | YES | **Decided: email + password** (label "Email", email keyboard, no auto-capitalize). Add the Supabase client + env. Rebuild the `user` object from the profile. |
| Log out (`profile.tsx`, `AuthContext.logout`) | `POST /logout` | Supabase `signOut()` (no server route) | YES | Drop the server call. |
| Onboarding (`app/onboarding.tsx`) | `POST /profile` via `updateProfile` | `PATCH /api/v1/profiles/me` | YES | Renames: `name`->`display_name`. Staging recalculates goals and sets `onboarded` itself. Response is the profile, not `{user}`. |
| Edit profile (`app/edit-profile.tsx`) | `POST /profile` | `PATCH /api/v1/profiles/me` | no | Same renames as onboarding. |
| Home (`(tabs)/index.tsx`) | `GET /today` (polled), `GET /battery` (polled) | `GET /api/v1/meals/today` | YES | Renames: `total_fats_g`->`total_fat_g`, `carbs_goal_g`->`carb_goal_g`, `fats_goal_g`->`fat_goal_g`. **Backend work first (see "Backend work" below):** staging has no `total_water_ml`, `total_liquids`, `water_goal_ml`, and its "today" is the UTC day. `user.name` comes from the profile. For meal cards with photos use `GET /api/v1/meals?date=&tz=` (has `thumbnail_url` and the episode badge); `/meals/today` returns raw meals without them. Meal object shape differs (see below). |
| Home battery badge | `GET /battery` | **missing** | no | No battery route on staging. Hide the badge. |
| Gallery / meal list (`(tabs)/gallery.tsx`) | `GET /photos` (filenames) + `GET /today` | `GET /api/v1/meals` (has `thumbnail_url`, items, `episode` badge) or `GET /api/v1/episodes` (sessions, `thumbnail_url`, `item_count`) | YES | No `/photos` list route. Photos are **signed URLs that expire**, so `api.photoUrl()` and filename-based images go away. Gallery should list sessions, not single photos. |
| Photo detail (`components/PhotoDetailModal.tsx`) | image `GET /photos/<filename>`, meal fields from `/today` | `GET /api/v1/episodes/{id}` (`frames`, `cart` items, per-item source) | YES | Needs the new cart fields: items, grams, source badge. Frames come as signed URLs. |
| Review / confirm / edit cart | none (did not exist) | `POST /api/v1/episodes/{id}/confirm`, `/dismiss`, `/close` | YES | **New UI** needed. This is the main new screen of Phase 1d. |
| Profile (`(tabs)/profile.tsx`) | `GET /meals` (streak, stats) | `GET /api/v1/meals` | no | Done in 1f. Streak uses `getListMeals` and `started_at` (UTC day keys, up to 100 newest meals). |
| Connection badge (`ConnectionBadge`, `BleContext`) | none (no network; stub) | `GET /api/v1/uploads/latest` (`components/DeviceStatus.tsx`) | no | Done in 1e. Status comes from last upload time, not BLE. |
| Add meal manually (`api.addMeal`) | `POST /meals/add` | `POST /api/v1/meals` | no | **Unused by any screen today.** Field `fats_g`->`fat_g`. |
| Delete meal (`api.deleteMeal`) | `POST /meals/delete` {timestamp} | `DELETE /api/v1/meals/{meal_id}` | no | **Unused by any screen today.** Delete is by `id`, not timestamp. |
| Phone photo upload (`api.uploadPhoto`) | `POST /upload` | `POST /api/v1/uploads` (auth via `resolve_upload_auth`) | no | **Unused by any screen today.** Useful as the demo-room fallback (Phase 3d). |

## Shape differences that touch every screen

| Old `Meal` (Flask) | New meal (staging) |
|---|---|
| `timestamp` is the identity | `id` (uuid) is the identity |
| `data.{dish_name, calories, protein_g, carbs_g, fats_g, ...}` on one object | meal -> `meal_items[]` (each: `dish_name`, `calories`, `protein_g`, `carbs_g`, `fat_g`, `portion_size`, ...) plus grounding fields |
| `photo_filename` | `thumbnail_url` (signed, expiring) |
| `confidence_percent` 0-100 | `confidence` 0-1 |
| no review state | `episode: {id, state}` drives "Auto-logged · Review" |

## Staging routes with no screen yet

`GET /api/v1/episodes`, `GET /api/v1/episodes/{id}`, `POST .../confirm|dismiss|close`, `GET /api/v1/nutrition/daily`, `GET /api/v1/nutrition/score`, `PUT /api/v1/meals/{id}/items`.

## Demo-critical set (do these first)

1. Login + log out (Supabase)
2. Onboarding / profile (goals so the ring has a target)
3. Home (ring + today's total, from `/meals/today`)
4. Meal list (sessions from `/episodes` or meals)
5. Photo detail + review cart (new)

Everything else (edit profile, battery, manual add, delete, phone upload) can wait or is already unused.

## Decisions (11 Oct 2026)

1. **Log in with email + password** (Supabase Auth). The demo uses a seeded account; there is no in-app sign-up (the old app had none either).
2. **"Today" follows the user's own time zone.**
3. **Keep water and liquids** on Home.

## Backend work these create (own checkpoint, before Home / Phase 1c)

All in `logai-server`, no migration, tests first. Staging only gets it after the Phase 2d redeploy; until then test against a local `uvicorn`.

**A. Time zone**
- `GET /api/v1/meals/today` takes an optional `tz` (IANA name, e.g. `Asia/Kolkata`); "today" is that zone's local midnight to midnight. No `tz` = UTC as now, so the web app and existing tests are unaffected. Unknown name = 422, same as `GET /meals`.
- `_local_day_bounds()` already exists (in `routers/meals.py`, used by `GET /meals?date=&tz=`). Move it next to `aggregate_day` in `services/nutrition.py` and give `aggregate_day(user_id, day, tz="UTC")` a `tz`.
- The app sends the device zone (`Intl.DateTimeFormat().resolvedOptions().timeZone`, or `expo-localization`). Times shown in the app already render in the device zone.
- Left alone on purpose: `nutrition_daily` and `/nutrition/score` stay keyed by the UTC day (only the web dashboard uses them; Home does not show them). `profiles.timezone` exists but nothing reads or writes it; revisit after the demo.

**B. Water and liquids**
- Add to `GET /meals/today`: `total_water_ml`, `total_liquids` (`[{name, water_ml, calories}]`) and `goals.water_goal_ml` (constant 2000, as Flask had).
- **Count only items with `is_liquid = true`.** `meal_items.water_ml` is also filled for solid foods: the new episode prompt asks for `water_ml` without "only for drinks" (Flask's prompt said "ml if a drink else 0"), and USDA grounding scales each row's moisture (`food_reference.water_ml`, seeded from USDA "Water"). A plain sum would show a banana as about 90 ml of drinking water.
- Known limit: items typed in the cart editor are saved with `is_liquid = false`, so a typed "coffee" does not count. Later fix: a toggle in the editor, or infer from the matched row. For the demo, use photographed drinks.
- `aggregate_day` also feeds `refresh_daily`; extra keys are harmless because the `nutrition_daily` upsert lists its columns.

**Tests first:** (1) an item at 23:30 local that is already the next UTC day lands in the right local day; (2) no `tz` gives today's result unchanged; (3) unknown `tz` gives 422; (4) water sums only liquid items and ignores a solid with `water_ml > 0`; (5) `water_goal_ml` is present.

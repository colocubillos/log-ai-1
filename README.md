# log.ai

Passive AI nutrition tracking, worn as a necklace. A camera collar takes a photo every
10 seconds, a Flask backend runs it through GPT-4o Vision, and detected meals show up with
full macros in a web dashboard and a React Native app.

- **Production backend + dashboard:** https://log-ai-1-production.up.railway.app
- **Full technical write-up:** [`TECHNICAL_STACK.md`](TECHNICAL_STACK.md)

```
Necklace (ESP32-S3 + camera) ──HTTPS POST /upload──► Flask on Railway ──► OpenAI (gpt-4o-mini gate → gpt-4o analysis)
                                                          │
                                   ┌──────────────────────┴──────────────────────┐
                              Web dashboard (/)                          Mobile app (Expo)
```

## Repo layout

| Path | What it is |
|---|---|
| `logai-server/server.py` | **The backend.** Flask app: upload, AI pipeline, auth, meals, photos, history. |
| `logai-server/dashboard.html` | Web dashboard served at `/` (vanilla JS). |
| `logai-server/gallery.html` | Photo grid served at `/gallery`. |
| `logai-server/ble.html` | Web Bluetooth relay page served at `/ble` (only used with the BLE firmware). |
| `Procfile`, `requirements.txt` (repo root) | What Railway actually uses to build and run the server. |
| `necklace_logai/` | **Current necklace firmware** (WiFi). Arduino sketch. |
| `necklace_logai_ble/` | Experimental alternate firmware that streams photos over Bluetooth LE. Not in use. |
| `mobile-app/` | React Native / Expo Router app. See [`mobile-app/README.md`](mobile-app/README.md). |

> `logai-server/Procfile` and `logai-server/requirements.txt` are leftovers — Railway builds
> from the repo root. Keep root `requirements.txt` up to date when adding Python dependencies.

## Backend

### Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export OPENAI_API_KEY=sk-...
python logai-server/server.py        # http://localhost:8080
```

### Environment variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `OPENAI_API_KEY` | yes | — | OpenAI API key for food detection and goal estimation. |
| `PORT` | no | `8080` | Set automatically by Railway. |
| `DATA_FILE` | no | `/tmp/logai_meals.json` | Meals for the "global" (no-owner) store. |
| `USERS_FILE` | no | `/tmp/logai_users.json` | Users, profiles and their meals. |

### Deploy

Railway auto-deploys every push to `main`. Secrets live in the Railway project's
environment variables, never in the repo.

### Things to know

- **Storage is ephemeral.** Meals/users are JSON files in `/tmp` and photos are kept in
  memory (48 h). A Railway redeploy or restart wipes them. Moving to Postgres is on the roadmap.
- **Accounts are fixed.** There is no sign-up. `FIXED_USERS` in `server.py` seeds `colo` and
  `rishi` (password `1234`, demo only).
- **Device keys.** A necklace sends `Authorization: Bearer <device key>` to post into one
  account (`DEVICE_KEYS` in `server.py`). With no key, its photos are broadcast to every
  account in `BROADCAST_USERS`.
- **AI pipeline.** Step 1: `gpt-4o-mini` YES/NO "is there food?" on a low-detail image.
  Step 2 (only on YES): `gpt-4o` returns structured JSON macros. Images are sharpened and
  contrast-boosted with Pillow first. Meals under `CONFIDENCE_MIN` (55%) are dropped.
- **Duplicates.** The same dish within `DUPLICATE_WINDOW_MINUTES` (20) is ignored unless the
  eaten portion grew by `PORTION_INCREASE_THRESHOLD` (15%), in which case the entry is updated.

## Necklace firmware

**Hardware:** Seeed Studio XIAO ESP32-S3 Sense (OV2640 camera, 8 MB PSRAM), 1100 mAh LiPo.

### Flashing

1. Arduino IDE 2.x → install the **esp32** board package by Espressif.
2. Board: **XIAO_ESP32S3**. Tools → **PSRAM: "OPI PSRAM"** (required for the camera buffers).
3. Copy `necklace_logai/secrets.example.h` to `necklace_logai/secrets.h` and set the WiFi
   SSID/password (2.4 GHz only; an iPhone Personal Hotspot works).
4. Open `necklace_logai/necklace_logai.ino`, upload, and watch the Serial Monitor at 115200 baud.

### Camera configuration (in `initCamera()`)

| Setting | Value | Why |
|---|---|---|
| Resolution | `FRAMESIZE_SVGA` (800×600) | Enough detail for GPT-4o to read packaging labels. |
| JPEG quality | `8` (0–63, lower = better) | High quality, still small enough to upload quickly. |
| Frame buffers | 2, in PSRAM | Falls back to 1 buffer in DRAM if PSRAM isn't found. |
| Grab mode | `CAMERA_GRAB_LATEST` | Always use the newest frame. |
| Warm-up | 4 frames discarded before each photo | The first frames come out dark/badly exposed. |
| Interval | `PHOTO_INTERVAL_MS` = 10 000 | Time between photos. |

HTTPS uses `client.setInsecure()` (no certificate check) so the ESP32 can reach Railway
without bundling a root CA.

## Mobile app

```bash
cd mobile-app
npm install --legacy-peer-deps
npx expo start            # or: npx expo start --tunnel
```

Runs in Expo Go. The API base URL is in `mobile-app/lib/api.ts`. More details in
[`mobile-app/README.md`](mobile-app/README.md).

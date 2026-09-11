# log.ai — Technical Stack

**Passive AI nutrition tracking, worn as a necklace.**

log.ai is a wearable device that automatically detects and logs food using an onboard camera and a two-stage AI vision pipeline. There is no manual input: the user wears the pendant, eats, and the meal appears in the app with full macro breakdown.

| | |
|---|---|
| **Form factor** | Pendant necklace, custom 3D-printed enclosure |
| **Core loop** | Camera → cloud AI → structured nutrition log |
| **Production backend** | https://log-ai-1-production.up.railway.app |
| **Repository** | GitHub `log-ai-1` (private) |
| **Document status** | Current as of the latest deployed build |

---

## 1. System Architecture

```
┌──────────────────┐     WiFi (HTTP)    ┌──────────────────┐
│  Necklace        │  multipart/form-   │  Flask Backend   │
│  XIAO ESP32-S3   │  data POST         │  Railway         │
│  + OV2640 camera │ ─────────────────► │  Python 3.13     │
│  + 1100mAh LiPo  │                    └────────┬─────────┘
└──────────────────┘                             │
                                                 │ OpenAI API
                                     ┌───────────▼───────────┐
                                     │  2-Stage AI Pipeline  │
                                     │  GPT-4o-mini → GPT-4o │
                                     └───────────┬───────────┘
                                                 │
                             ┌───────────────────┴──────────────────┐
                             │                                      │
                    ┌────────▼────────┐                   ┌─────────▼────────┐
                    │  Web Dashboard  │                   │   Mobile App     │
                    │  Vanilla JS     │                   │  React Native    │
                    │  (Railway)      │                   │  (Expo)          │
                    └─────────────────┘                   └──────────────────┘
```

---

## 2. Hardware

### 2.1 Bill of Materials

| Component | Part | Notes |
|---|---|---|
| Microcontroller | Seeed Studio XIAO ESP32-S3 Sense | Dual-core ESP32-S3 |
| Camera | OV2640 (built-in) | SVGA 800×600 |
| Memory | 8 MB PSRAM / 8 MB Flash | On-module |
| Wireless | WiFi 802.11 b/g/n + Bluetooth 5.0 BLE | 2.4 GHz |
| Audio | Digital PDM microphone | Reserved for swallow detection |
| Battery | MakerFocus 1100 mAh 3.7 V LiPo, JST 1.25 mm | Soldered directly |
| Enclosure | Custom 3D-printed pendant case | PLA |

### 2.2 Power & Connectivity

| Metric | Current | Target |
|---|---|---|
| Battery life | ~3 hours | 12+ hours |
| Connectivity | iPhone Personal Hotspot (2.4 GHz WiFi) | BLE direct-to-phone |

Reaching the 12-hour target is a power-management problem, addressed on the roadmap through duty-cycled capture (swallow detection), BLE instead of WiFi, and a custom PCB that removes dev-board overhead.

---

## 3. Firmware

| Aspect | Implementation |
|---|---|
| Language | C++ (Arduino IDE 2.3.8) |
| Board package | ESP32 Arduino Core |
| Capture interval | Every 10 seconds (`PHOTO_INTERVAL_MS`) |
| On-device processing | Hardware JPEG from the sensor (SVGA 800×600, quality 8); 4 warm-up frames discarded for exposure |
| Transport | HTTP client, `multipart/form-data` POST to Railway backend |
| BLE | Experimental alternate sketch in `necklace_logai_ble/` (not in use) |

Every frame is uploaded; cost control happens server-side in the Stage 1 detection gate below. On-device change detection (skipping static scenes) is not implemented yet.

---

## 4. AI Pipeline

A two-stage cascade keeps per-frame cost near zero while preserving full analytical depth on frames that actually contain food.

### 4.1 Stage 1 — Detection (cheap)

- **Model:** GPT-4o-mini
- **Task:** binary YES/NO food detection
- **Configuration:** low detail, ~5-token response
- **Purpose:** reject the overwhelming majority of frames at minimal cost

### 4.2 Stage 2 — Analysis (deep)

- **Model:** GPT-4o
- **Trigger:** only when Stage 1 confirms food
- **Task:** full nutritional analysis, including brand recognition via visual signatures (colors, logos, packaging shape)

### 4.3 Image Enhancement

Applied server-side with PIL (Pillow) before the API call:

| Adjustment | Factor |
|---|---|
| Sharpness | 3.0× |
| Contrast | 1.8× |
| Brightness | 1.1× |

### 4.4 Structured Output

Every confirmed meal returns:

| Field | Field | Field |
|---|---|---|
| `dish_name` | `protein_g` | `water_ml` |
| `brand` | `carbs_g` | `portion_size` |
| `calories` | `fats_g` | `portion_eaten_percent` |
| `fiber_g` | `sugar_g` | `is_liquid` |
| `sodium_mg` | | `confidence_percent` |

### 4.5 Deduplication & Smart Update

Because the camera fires every 10 seconds, a single meal generates many valid food frames. Two rules collapse them into one entry:

- **Skip:** same dish within 20 minutes **and** portion not increased by ≥15% → discard.
- **Update:** same dish, portion increased → update the existing entry proportionally rather than creating a duplicate.

The result is one log entry per meal that tracks how much was actually eaten over time.

---

## 5. Backend

| Aspect | Implementation |
|---|---|
| Language | Python 3.13 |
| Framework | Flask |
| Deployment | Railway — auto-deploy from GitHub `main` |
| Production URL | https://log-ai-1-production.up.railway.app |
| Database | JSON file persistence (`/tmp/logai_meals.json`, `/tmp/logai_users.json`) |
| Photo storage | In-memory, 48-hour retention, automatic cleanup |
| Authentication | Two fixed accounts (`FIXED_USERS`), bcrypt-hashed; Bearer token sessions; per-necklace device keys (`DEVICE_KEYS`) |

> **Known limitation:** JSON-file persistence is a prototype-stage choice and is scheduled for migration to PostgreSQL.

### 5.1 API Surface

| Method | Route | Purpose |
|---|---|---|
| `POST` | `/upload` | Receive photo, run AI pipeline, save meal |
| `GET` | `/today` | Daily totals + meals (includes user goals when authenticated) |
| `GET` | `/meals` | All meals |
| `POST` | `/meals/add` | Manual meal entry |
| `POST` | `/meals/delete` | Delete meal by timestamp |
| `GET` | `/history` | Per-day totals |
| `GET` | `/photos` | List photos (last 48 h) |
| `GET` | `/photos/<filename>` | Serve photo |
| `POST` | `/photos/<filename>/log` | Manually log a gallery photo the AI missed |
| `GET` / `POST` | `/battery` | Read / report necklace battery level |
| `POST` | `/login` | Authenticate, return Bearer token |
| `POST` | `/logout` | Invalidate token |
| `POST` | `/profile` | Update user profile |
| `GET` | `/` | Serve web dashboard |
| `GET` | `/gallery` | Photo grid page |
| `GET` | `/ble` | Web Bluetooth relay page (for the BLE firmware) |
| `GET` | `/debug_photo` | Last raw photo received |

---

## 6. Web Dashboard

| Aspect | Implementation |
|---|---|
| Stack | HTML / CSS / vanilla JavaScript |
| Hosting | Railway, served directly by Flask |
| Refresh | Auto-refresh every 10 seconds |
| Roadmap | Migration to React / Next.js |

**Features:** Whoop-style circular macro rings, meal history with photos, water tracker, live battery indicator.

---

## 7. Mobile App

| Aspect | Implementation |
|---|---|
| Framework | React Native (Expo SDK 54) |
| Navigation | `expo-router` |
| Charts | `react-native-svg` (circular macro rings) |
| Local storage | AsyncStorage (auth token persistence) |
| Auth | Username/password login (fixed accounts), full onboarding flow, BMR/TDEE calculation |
| BLE | Stubbed — WiFi mode only; `react-native-ble-plx` planned |
| Distribution | Expo Go (development) → EAS Build (production) |

### 7.1 Tab Structure

| Tab | Contents |
|---|---|
| **Dashboard** | Macro rings, meals, water tracker, battery |
| **Gallery** | Food photo grid |
| **Profile** | Stats, streak, profile editing |

---

## 8. User Profile & Goal Engine

**Onboarding inputs:** name, age, weight, height, sex, activity level, goal.

| Step | Formula |
|---|---|
| BMR | Mifflin-St Jeor |
| TDEE | BMR × activity multiplier |
| Goal adjustment | −500 kcal (lose) · maintenance · +300 kcal (gain) |

**Macro split:**

| Macro | Allocation |
|---|---|
| Protein | 1.6–2.2 g per kg bodyweight |
| Fats | 25% of total calories |
| Carbohydrates | Remainder |

---

## 9. Development & Tooling

| Purpose | Tool |
|---|---|
| AI-assisted development | Claude Code (Anthropic) — primary development tool |
| Version control | GitHub (`log-ai-1`, private) |
| CI/CD | Railway auto-deploy on push to `main` |
| PCB design (future) | Flux.ai |

---

## 10. Roadmap

| Priority | Item | Impact |
|---|---|---|
| Hardware | **BLE implementation** | Removes WiFi/hotspot dependency; major power savings |
| Hardware | **Swallow detection** (IMU + microphone) | Camera fires only when eating — the single largest battery win |
| Hardware | **Custom PCB** | Replaces XIAO dev board; smaller, lower idle draw |
| Hardware | **Larger battery / improved power management** | Path to the 12+ hour target |
| Backend | **PostgreSQL** | Replaces JSON-file persistence; production-grade durability |
| AI | **Video frame extraction** | Replaces single-photo capture for better portion estimation |
| AI | **GPT-4o → GPT-4.1** | Cost and performance improvement |
| Distribution | **TestFlight / EAS Build** | Production app distribution |

---

## 11. Technical Summary

| Layer | Technology |
|---|---|
| Device | XIAO ESP32-S3 Sense · OV2640 · 1100 mAh LiPo · 3D-printed PLA pendant |
| Firmware | C++ / Arduino, 10 s capture, on-device JPEG |
| Transport | WiFi HTTP multipart POST (BLE in development) |
| Intelligence | GPT-4o-mini gate → GPT-4o analysis, PIL preprocessing |
| Backend | Python 3.13 · Flask · Railway · bcrypt + Bearer tokens |
| Clients | Vanilla JS web dashboard · React Native (Expo) iOS/Android app |

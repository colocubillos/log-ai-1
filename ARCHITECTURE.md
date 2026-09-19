# Log-AI Architecture

## System Overview

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────┐
│  Necklace   │────▶│   FastAPI     │────▶│    Supabase      │
│  (ESP32)    │     │  (Railway)    │     │  Auth/PG/Storage │
└─────────────┘     │  api.log-ai   │     └────────┬────────┘
                    └──────▲───────┘              │
┌─────────────┐           │          ┌────────────▼────────┐
│  Web App    │───────────┘          │  Supabase Realtime   │
│  (Vercel)   │◀─────────────────────│  (live meal updates) │
└─────────────┘                      └─────────────────────┘
┌─────────────┐           │
│  Mobile App │───────────┘
│  (Expo)     │
└─────────────┘
```

## Auth Flow
- **Web/Mobile:** Supabase Auth (email/password + Google) → JWT → FastAPI
- **Necklace:** Device key in firmware → FastAPI looks up `device_keys` table → resolves user

## Data Flow (meal capture)
1. Photo arrives at `POST /api/v1/uploads` (necklace via device key, phone/web via JWT)
2. EXIF stripped, compressed to WebP ≤1024px, uploaded to Supabase Storage
3. `photos` row inserted with `status=pending`
4. Background task sends compressed image to OpenAI Vision
5. Result creates/updates `meals` + `meal_items` rows
6. `photos.status` set to `complete`
7. Supabase Realtime pushes update to connected clients

## Key Decisions
| Decision | Why |
|----------|-----|
| Structured monolith | 1 engineer, 4-week deadline, gateway-ready URLs |
| Supabase Auth | No password storage, Google/Apple OAuth built-in |
| Soft deletes | HIPAA-ready, undo capability |
| EXIF always stripped | No GPS/PII in stored photos |
| One migration per table | Easy review, easy rollback |

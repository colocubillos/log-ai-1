# Security

## What We Store vs What Supabase Owns
- **Supabase Auth** owns: email, password hash, OAuth tokens, sessions
- **Our schema** stores: display_name, health metrics, meal data, photos
- **We never store:** passwords, OAuth secrets, raw session tokens

## Image Handling
- All EXIF metadata (GPS, camera, timestamps) stripped before storage
- Images compressed to ≤1024px WebP before upload
- Original bytes never persisted
- Photos stored in private Supabase Storage bucket with owner-only RLS

## PII in Code
- `utils/pii.py` redacts restricted fields before logging
- Error responses use generic messages — no PII leaks
- OpenAI API calls receive only compressed food images, no user metadata

## Secrets Management
- All secrets in environment variables
- `.env` files in `.gitignore`
- `.env.example` files contain keys but no values
- Service role key never leaves the server

## RLS
- Every table has RLS enabled
- Users can only access their own rows (`user_id = auth.uid()`)
- `device_keys` and `audit_log` are service-role-only
- `audit_log` is append-only (no UPDATE/DELETE policies)

# Eating-episode pipeline — runbook

One page for whoever is on call for the necklace pipeline. Code lives in
`logai-server/app/services/episodes.py` (state machine),
`app/services/episode_analysis.py` (multi-frame VLM call) and
`app/routers/episodes.py` (cart API + cron endpoint). Scoring is documented in
[`docs/evals/README.md`](evals/README.md).

## How it works

1. **Frame arrives** (`POST /api/v1/uploads`, device-key auth). The frame is
   EXIF-stripped, compressed, stored in the private `meal-photos` bucket and
   gets a `photos` row. A background task then runs the **food gate**
   (`check_food_present`, gpt-4o-mini, one YES/NO question: is the person
   eating / about to eat what is right in front of them; an unattended mug on
   the desk is a NO).
2. **State machine** (`handle_frame`). Each user has at most one `open`
   episode (DB partial unique index). A food-positive frame attaches to it or
   opens one; a non-food frame is ignored. The open episode is **closed** when
   either
   - no food frame has arrived for `EPISODE_IDLE_MINUTES`, or
   - it has been open for `EPISODE_MAX_MINUTES` (food that never leaves the
     frame must not keep an episode open all day; a food frame arriving at
     that point closes the old episode and opens a fresh one).
   Closing happens on the next frame for that user, on the wearer's
   **Finish now** button (`POST /episodes/{id}/close`), or by the cron below.
3. **Finalize** (`finalize_episode`, `closed -> analyzed | dismissed`). Claims
   the episode with a conditional `analysis_attempts` bump (so two workers can
   never both analyze it), dismisses it when it has fewer than
   `EPISODE_MIN_FRAMES` frames, otherwise drops the blurriest 30 % of frames,
   samples `EPISODE_MAX_FRAMES` evenly (always first and last), downloads them
   and calls every provider in `ANALYSIS_PROVIDERS` concurrently. One
   `episode_analyses` row is written per provider — success or failure (error
   rows keep the exception type and, for parse/truncation failures, the raw
   model text). The first configured provider that succeeded becomes
   `primary_analysis_id`. If every provider fails the episode stays `closed`
   and the cron retries it, up to 3 attempts.
4. **Review** (web `/episodes`). *In progress* lists `open` (Recording) and
   `closed` (Analyzing…) episodes; *To review* lists `analyzed` ones. Confirm
   writes an `episode_confirmations` row (the eval's ground truth), creates a
   `meals` row with one `meal_items` entry per kept/added item and links the
   episode's photos to it. Dismiss records a reason. A confirm with nothing
   kept and nothing added is rejected (422) — that is a dismissal.

States: `open -> closed -> analyzed -> confirmed | dismissed`
(`closed -> dismissed` when too few frames or the wearer dismisses early).

## Environment variables (`logai-server/.env`, see `.env.example`)

| Variable | Default | Meaning |
|---|---|---|
| `EPISODE_IDLE_MINUTES` | 7 | Close after this long without a food frame |
| `EPISODE_MAX_MINUTES` | 75 | Hard cap on how long one episode may stay open |
| `EPISODE_MIN_FRAMES` | 4 | Fewer food frames than this -> auto-dismissed, never analyzed |
| `EPISODE_MAX_FRAMES` | 7 | Frames sampled for the VLM |
| `ANALYSIS_PROVIDERS` | `openai,gemini` | Comma-separated; first = primary, rest = shadows |
| `OPENAI_EPISODE_MODEL` | `gpt-4o` | |
| `GEMINI_EPISODE_MODEL` | `gemini-2.5-pro` | Needs `GEMINI_API_KEY`; without it the shadow row is a `ProviderUnavailable` error row |
| `ANALYSIS_TIMEOUT_SECONDS` | 120 | Per-provider HTTP timeout (also used by the food gate client) |
| `CRON_SECRET` | unset | Shared secret for `POST /api/v1/episodes/close-stale`; the route answers 503 while unset |

Changing `EPISODE_*` needs a server restart (pydantic settings are read once).

## Cron: close-stale

`POST /api/v1/episodes/close-stale` (header `X-Cron-Secret`) closes idle and
over-cap open episodes and re-finalizes `closed` ones that still have attempts
left. `closed` rows whose `updated_at` is within
`ANALYSIS_TIMEOUT_SECONDS + 5 s grace + 60 s` of now are skipped as "being
worked on right now", so two overlapping ticks cannot double-finalize.

The scheduled workflow is `.github/workflows/close-stale-episodes.yml`
(every 10 min). Setup:

1. Repository secrets `API_URL` (deployed API base URL, no trailing slash) and
   `CRON_SECRET` (equal to the server's). The workflow fails fast with a clear
   error when either is empty.
2. **The file must be on the repository's default branch (`main`).** GitHub
   only runs `schedule:` triggers from the default branch; on a feature branch
   it will never fire. Use *Run workflow* (workflow_dispatch) to test it.

Manual fallback (from any shell with the two values exported):

```bash
curl -X POST "$API_URL/api/v1/episodes/close-stale" -H "X-Cron-Secret: $CRON_SECRET"
# -> {"closed": [...ids...], "retry": [...ids...]}
```

## Seeding a device key (a new necklace)

```bash
cd logai-server
.venv/bin/python -m scripts.seed_device_key --user-id <profile uuid> --device-name necklace-2
```

Prints `DEVICE_KEY="lg_..."` exactly once; paste it into the firmware's
`secrets.h`. Only the bcrypt hash is stored (`device_keys.key_hash`).

## Running the scorecard

```bash
cd logai-server
.venv/bin/python -m scripts.eval_episodes --from-logged --provider openai --limit 20   # free: stored rows
.venv/bin/python -m scripts.eval_episodes --from-logged --provider gemini              # shadow provider
.venv/bin/python -m scripts.eval_episodes --from-logged --provider openai --prompt-version ep-v1   # rows written before the ep-v1.1 bump
.venv/bin/python -m scripts.eval_episodes --provider openai --limit 10 --out /tmp/rerun.json   # spends money
```

Read [`docs/evals/README.md`](evals/README.md) first — in particular the
anchoring caveat (rows the wearer confirmed from flatter themselves), the
naming bias in item P/R, and that `kcalΔ` is agreement with the primary
model's portion estimate, not measured calories.

## Storage retention

Every necklace frame is stored before the gate runs; frames the gate rejects
stay behind as `photos` rows with `episode_id IS NULL AND meal_id IS NULL`.
Nothing reads them again and they show whatever was in front of the wearer, so
prune them:

```bash
cd logai-server
.venv/bin/python -m scripts.prune_unattached_photos --older-than-days 7 --dry-run   # counts only
.venv/bin/python -m scripts.prune_unattached_photos --older-than-days 7             # deletes
.venv/bin/python -m scripts.prune_unattached_photos --older-than-days 7 --limit 500 # bounded run
```

Storage objects are removed first (batches of 100), then the rows; output is
counts only, never paths. There is no scheduler for it yet — run it weekly by
hand or add a second workflow. Frames attached to an episode or meal are kept
(the cart, the detail page and the eval reruns need them).

## Known limits

- **"Today" is UTC.** `/api/v1/meals/today`, `/api/v1/nutrition/today` and
  the `nutrition_daily` refresh use `datetime.now(timezone.utc).date()`, and a
  confirmed episode is booked on the UTC date of its `opened_at`. A late
  dinner in the Americas lands on tomorrow's row; the fix is a per-profile
  timezone, not yet built.
- **Gate precision.** The gate is a single cheap question per frame; a bottle
  the wearer is actually drinking from and one merely sitting nearby look
  alike from a chest camera. Expect some short spurious episodes
  (auto-dismissed below `EPISODE_MIN_FRAMES`) and occasionally a missed sip.
- **Analysis is one call per provider, not streamed.** With ~7 frames at
  `detail: high` a gpt-4o call is 10–40 s; Gemini 2.5 Pro can be slower and
  spends thinking tokens out of the same output budget (pinned to 1024, cap
  8192). A `ResponseTruncated` error row means the cap was hit anyway.
- **Retries are bounded.** After 3 failed attempts an episode stays `closed`
  forever unless the wearer dismisses it (the detail page allows Dismiss on
  `closed`). Look for `analysis_attempts = 3` rows when triaging.
- **Sampled frames only** go to the model; the other frames are kept but
  never analyzed. `frame_count` is recounted from `photos` at close time.
- **One open episode per user** is enforced by the DB; frames processed out
  of order only ever move `last_food_at` forward.

## Data use by model providers

Sampled frames are sent as base64 images to OpenAI (primary) and, when
`GEMINI_API_KEY` is set, to Google Gemini (shadow) on every finalize. Both are
called through their paid APIs; per each vendor's current API terms, paid-API
inputs are not used to train their models, whereas Gemini's *free* tier may
be — make sure the Gemini key belongs to a billed project before enabling the
shadow, and re-check the terms when rotating keys. Photos show whatever was in
front of the wearer, including other people; see `DATA_CLASSIFICATION.md`.
Raw model text is stored in `episode_analyses.raw_response` (never logged),
and nothing in logs, the scorecard or the prune script prints storage paths.

# Episode scorecard (`scripts/eval_episodes.py`)

Turns the wearer's confirmed carts into numbers: did the model know they were
eating, did it find the right items, was the amount right. Runs from
`logai-server/` and reads the live Supabase project.

## Ground truth

Every `episode_confirmations` row whose episode is `confirmed` or `dismissed`.

| Episode                            | `truth.wearer_eating` | `truth.items`  |
|------------------------------------|-----------------------|----------------|
| confirmed, >= 1 `final_items`      | `True`                | `final_items`  |
| dismissed, reason `not_eating`     | `False`               | `[]`           |
| dismissed, any other reason        | undefined (excluded from the wearer metric; still listed) | `[]` |

`final_items` entries carry `source` (`model` or `user`), `dish_name`, `brand`,
`consumed_fraction` and `nutrition_consumed`.

## Modes

```bash
cd logai-server

# 1. Logged (zero model calls): score the analysis rows already stored at finalize time.
.venv/bin/python -m scripts.eval_episodes --from-logged --provider gemini
.venv/bin/python -m scripts.eval_episodes --from-logged --provider openai --limit 20

# 2. Rerun (spends money): download the sampled frames and call analyze_episode again.
.venv/bin/python -m scripts.eval_episodes --provider openai --limit 10 --out /tmp/openai-rerun.json
.venv/bin/python -m scripts.eval_episodes --provider openai --persist   # also stores an episode_analyses row per rerun

# 3. Legacy baseline (spends money): the old per-photo path over the same frames.
.venv/bin/python -m scripts.eval_episodes --baseline legacy --limit 10 --out /tmp/legacy.json
```

Filters: `--limit N` (newest N confirmations), `--since ISO`, `--user-id UUID`,
`--episode-ids a,b,c`. `--prompt-version` defaults to the current
`PROMPT_VERSION` and only matters for `--from-logged`.

`--baseline legacy` calls `analyze_food(frame, skip_food_check=True)` on each
sampled frame, then replays `meal_state`'s dedup rule in memory: the same dish
(case-insensitive) within `DUPLICATE_WINDOW_MINUTES` collapses to one item, a
later detection whose `portion_eaten_percent` grew by at least
`PORTION_INCREASE_THRESHOLD` points replaces the portion and macros, a different
dish adds an item. `consumed_fraction = portion_eaten_percent / 100`;
`wearer_eating = any item detected`. Nothing is written to `meals`.

## Metrics

Per episode (also in the JSON under `episodes[].metrics`):

- **wearer_correct** — predicted `wearer_eating` equals the truth. Undefined when
  the truth is undefined (see table above) or the prediction has no verdict.
- **precision** — matched items / predicted items.
- **recall** — matched items / truth items. Truth items the wearer added by hand
  (`source == "user"`) are never matched: the model did not predict them, so
  they count as misses.
- Both are `1.0` when prediction and truth are both empty. A 0/0 against a
  non-empty other side is undefined and excluded from the mean, so an empty
  prediction against a real cart shows up as recall 0, not a fake precision.
- **MAE-frac** — mean |pred − truth| `consumed_fraction` over matched pairs.
- **MAE-kcal** — mean |pred − truth| consumed calories over matched pairs.

Items are matched greedily, best pair first, one-to-one, on
`difflib.SequenceMatcher` ratio of normalized names (lowercase, punctuation
dropped, whitespace collapsed, a leading brand prefix removed when it equals the
item's `brand`). Pairs below `0.6` stay unmatched.

Aggregate row: wearer accuracy over episodes where the truth is defined; mean
precision and mean recall over episodes where each is defined; F1 from those two
means; MAEs pooled over every matched pair; item counts; `total_cost_usd`
(rerun mode only, from the provider's reported usage). Episodes with no
prediction (`no_logged_analysis`, `no_sampled_frames`, a provider error) are
listed as `skipped` and excluded from every aggregate.

## The anchoring caveat

The primary provider's logged predictions are exactly what the wearer saw in
the cart and edited from. Scoring them `--from-logged` therefore measures "how
much did the wearer change the cart", not "how right was the model" — a model
that is never corrected because the wearer stopped looking scores perfectly.
The harness prints a NOTE in that case. The fair comparisons are:

- the shadow provider `--from-logged` (it never touched the cart),
- a `--provider openai` rerun (independent sample of the same model),
- `--baseline legacy` (the old per-photo system).

## Output

A fixed-width table on stdout: one row per episode (8-char episode id, date,
truth eating, predicted eating, P, R, MAE-frac, MAE-kcal, predicted/truth item
counts) plus an `ALL` row, then a one-line summary. `--out FILE.json` writes
`{"config", "aggregate", "episodes": [{"episode_id", "truth", "pred",
"matches", "metrics"}]}`. Neither output contains raw model text, evidence
strings or storage paths.

Tests: `cd logai-server && .venv/bin/python -m pytest tests/test_eval_scoring.py -v`
(pure functions, no network).

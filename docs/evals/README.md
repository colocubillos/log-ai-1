# Episode scorecard (`scripts/eval_episodes.py`)

Turns the wearer's confirmed carts into numbers: did the model know they were
eating, did it find the right items, was the amount right. Runs from
`logai-server/` and reads the live Supabase project.

## Ground truth

Every `episode_confirmations` row whose episode is `confirmed` or `dismissed`.

| Episode                            | `truth.wearer_eating` | `truth.items` |
|------------------------------------|-----------------------|---------------|
| confirmed, >= 1 `final_items`      | `True`                | `final_items` — item metrics scored |
| dismissed, reason `not_eating`     | `False`               | `[]` — nothing was eaten, so predicting nothing is right; item metrics scored (see "both empty" below) |
| dismissed, `duplicate` / `false_positive` / `other` | undefined (excluded from wearer accuracy) | **unknown** (`null`) — the reason says nothing about what was on the table, so every item metric is undefined and the episode is left out of the item counts; listed with `truth_items_undefined` |

`final_items` entries carry `source` (`model` or `user`), `dish_name`, `brand`,
`consumed_fraction`, `model_consumed_fraction` (the primary model's unsnapped
fraction; `null` for user-added items) and `nutrition_consumed`.

## Modes

```bash
cd logai-server

# 1. Logged (zero model calls): score the analysis rows already stored at finalize time.
.venv/bin/python -m scripts.eval_episodes --from-logged --provider gemini
.venv/bin/python -m scripts.eval_episodes --from-logged --provider openai --limit 20

# 2. Rerun (spends money): download the sampled frames and call analyze_episode again.
.venv/bin/python -m scripts.eval_episodes --provider openai --limit 10 --out /tmp/openai-rerun.json
.venv/bin/python -m scripts.eval_episodes --provider openai --persist   # also stores an episode_analyses row per rerun
```

`--persist` rows are ordinary `episode_analyses` rows: they become the newest
row for the episode and appear in the product's "Model outputs" list next to
the production ones (same provider, same prompt version, later `created_at`).
`--from-logged` therefore does not blindly take the newest row — see
"Which logged row is scored" below.

```bash

# 3. Legacy baseline (spends money): the old per-photo path over the same frames.
.venv/bin/python -m scripts.eval_episodes --baseline legacy --limit 10 --out /tmp/legacy.json
```

Filters: `--limit N` (newest N confirmations), `--since ISO`, `--user-id UUID`,
`--episode-ids a,b,c`. `--prompt-version` defaults to the current
`PROMPT_VERSION` (`app/services/episode_analysis.py`) and only matters for
`--from-logged`, where it **must name the version that was live when the rows
were written** — rows carry the `prompt_version` they were produced with and a
mismatch is reported as `no_logged_analysis` (skipped), not as a bad score.
Every prompt wording change bumps the tag (the CHANGELOG comment above
`PROMPT_VERSION` says what changed); anything written before the `ep-v1.1`
bump is `ep-v1`, so score those rows with `--from-logged --prompt-version ep-v1`.
In rerun mode `analyze_episode` always uses the current prompt and the harness
warns on stderr if you passed something else. `--baseline legacy` always uses the
OpenAI single-frame path and rejects any other `--provider`.

### Which logged row is scored

For each episode, `--from-logged` looks at every `episode_analyses` row with
the requested provider and prompt version and a non-null `parsed`, then picks:

1. the row `episode_confirmations.analysis_id` points at (the one the wearer
   confirmed from), if it is among them;
2. else the row `eating_episodes.primary_analysis_id` points at;
3. else the newest.

Rule 1 marks the episode **anchored** (`pred.anchored = true` in the JSON, an
`A` in the table) — see the caveat below.

`--baseline legacy` calls `analyze_food(frame, skip_food_check=True)` on each
sampled frame, then replays `meal_state`'s dedup rule in memory: the same dish
(case-insensitive) within `DUPLICATE_WINDOW_MINUTES` collapses to one item, a
later detection whose `portion_eaten_percent` grew by at least
`PORTION_INCREASE_THRESHOLD` points replaces the portion and macros, a different
dish adds an item. `consumed_fraction = portion_eaten_percent / 100`;
`wearer_eating = any item detected`. Nothing is written to `meals`.

Known gaps between the replay and what the old per-photo system actually did
(read the baseline with these in mind):

- **Sampled frames only.** The live path analyzed every food-positive frame;
  the replay only sees the <= `EPISODE_MAX_FRAMES` sampled ones, so legacy gets
  fewer chances to detect (hurts its recall) and fewer chances to duplicate
  (helps its precision).
- **Food gate skipped.** The live path ran the cheap gpt-4o-mini
  "is there food?" check first; the replay passes `skip_food_check=True`, so a
  frame the gate would have dropped can still produce an item.
- **8 vs 4 macros on a portion update.** The live path only rewrote
  `portion_eaten_percent, calories, protein_g, carbs_g, fat_g` on an update;
  the replay rewrites all eight nutrition fields with the new detection's.
- **Meal selection.** The live path picked the first `active` meal started
  within the window using wall-clock `now()`; the replay uses the frame's
  timestamp and the most recently opened in-memory meal. Frames with equal
  timestamps are kept in input order.
- **Sanitizing** uses the live `_sanitize_analysis` (garbage portion -> 100,
  missing dish name -> `unknown`), so it matches what would have been stored.

## Metrics

Per episode (also in the JSON under `episodes[].metrics`):

- **wearer_correct** — predicted `wearer_eating` equals the truth. Undefined when
  the truth is undefined (see table above) or the prediction has no verdict.
- **item_status** — `scored`, `both_empty` (nothing predicted, nothing
  confirmed; the episode is already credited through wearer accuracy, so P/R
  are undefined instead of a free 1.0) or `truth_items_undefined` (see the
  truth table).
- **precision** — matched items / predicted items. Undefined when nothing was
  predicted, so **mean precision is conditional on the model having predicted
  something**; a model that predicts nothing has no precision, not a perfect
  one.
- **recall** — matched items / truth items. Truth items the wearer added by hand
  (`source == "user"`) are never matched: the model did not predict them, so
  they count as misses. Undefined when there are no truth items.
- **MAE-frac** — mean |pred − truth| `consumed_fraction` over matched pairs.
- **kcal agreement** (`kcal_agreement_mae`, column `kcalΔ`) — mean |pred − truth|
  consumed calories over matched pairs. **This is not ground truth.** For a
  model item the truth calories are the primary model's own full-portion
  estimate × the fraction the wearer confirmed; nobody weighed the food. Only
  user-added items carry human-entered calories, and those are never matched.
  Read it as "how far does this prediction sit from the primary provider's
  portion estimate", which is why it is left out of the one-line summary.
- **fraction_user_touched** (per matched pair, in `matches[]`) /
  **n_user_touched_fractions** — whether the wearer moved the item's fraction
  off the step the cart pre-selected. The cart only offers `0 / .25 / .5 / .75
  / 1` and pre-selects the nearest step to the model's fraction (ties go to the
  lower step), so a confirmed fraction equal to that snapped step is the wearer
  accepting the model, not correcting it; only a different step counts as
  touched. `null` when the truth item has no `model_consumed_fraction`.

Items are matched greedily, best pair first, one-to-one, on
`difflib.SequenceMatcher` ratio of normalized names (lowercase, punctuation
dropped, whitespace collapsed). Each pair is compared twice — once with a
leading brand prefix removed when it equals that item's `brand`, once on the
raw name — and the better ratio counts, so "Coca-Cola Zero"/brand Coca-Cola
still matches "Coca-Cola Zero"/brand null (providers fill `brand` differently).
Pairs below `0.6` stay unmatched.

Aggregate:

- **wearer accuracy** over episodes where the truth is defined.
- **mean P / mean R / F1** — means over episodes where each is defined; F1 from
  the two means. Because the two means can be taken over different episode
  subsets, treat them as the per-episode view, not the headline.
- **micro P / micro R / micro F1** — pooled: `matched / all predicted items`,
  `matched / all truth items`, over every item-scored episode. This is the
  denominator-immune view: an episode where the model said nothing contributes
  its truth items to the recall denominator and nothing to precision, so
  "predict nothing" cannot buy precision.
- **MAE fraction / kcal agreement** pooled over every matched pair;
  `n_user_touched_fractions` pooled over the same pairs.
- Counts: `n_episodes`, `n_wearer_scored`, `n_items_scored`,
  `n_items_undefined`, `n_pred_items`, `n_truth_items`, `n_matched_items`,
  `n_matched_pairs`, `n_user_touched_fractions`, `n_anchored`, `n_skipped`;
  `total_cost_usd` (rerun mode only).

Episodes with no prediction (`no_logged_analysis`, `no_sampled_frames`, a
provider error) are listed as `skipped` and excluded from every aggregate.

## The anchoring caveat

The analysis row the wearer confirmed from is exactly what they saw in the
cart and edited. Scoring that row `--from-logged` therefore measures "how much
did the wearer change the cart", not "how right was the model" — a model that
is never corrected because the wearer stopped looking scores perfectly. The
harness marks every such episode with `A` (`pred.anchored`) and prints a NOTE
when any row in the run is anchored. This is per episode, not per provider: a
Gemini row is anchored too if the cart happened to be built from it (OpenAI
failed that time). The fair comparisons are:

- the shadow provider `--from-logged` on episodes without an `A`,
- a `--provider openai` rerun (independent sample of the same model),
- `--baseline legacy` (the old per-photo system).

## Caveats

- **Item names favour the primary provider.** Truth dish names are whatever
  the primary provider's cart said unless the wearer renamed the item, so item
  P/R is biased toward the primary provider and toward the legacy baseline
  (same model family, same naming habits). A shadow provider that calls the
  same food "flat white" instead of "latte" is scored as a miss plus a false
  positive. Week-1 practice: before drawing any provider verdict, open the JSON
  and manually audit the unmatched pairs (`episodes[].pred.items` /
  `episodes[].truth.items` minus `episodes[].matches`) — most "misses" on a
  new provider are naming, not detection.
- **Truth is anchored to what the wearer saw** — see the section above.
- **kcal agreement is not accuracy** — see Metrics.

## Output

A fixed-width table on stdout: one row per episode (8-char episode id, date,
truth eating, predicted eating, `A` if anchored, P, R, MAE-frac, `kcalΔ`,
predicted/truth item counts — `n/-` when truth items are undefined) plus an
`ALL` row, then a one-line summary with the mean and micro item metrics, the
fraction MAE and the user-touched fraction count (kcal agreement is table-only,
see Metrics). `--out FILE.json` writes
`{"config", "aggregate", "episodes": [{"episode_id", "truth", "pred",
"matches", "metrics"}]}`. Neither output contains raw model text, evidence
strings or storage paths.

Tests: `cd logai-server && .venv/bin/python -m pytest tests/test_eval_scoring.py -v`
(pure functions, no network).

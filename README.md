# Wheelhouse

An agent pipeline that generates levels for a word-connect puzzle game (a letter
wheel, and a small crossword you fill by swiping words). An LLM proposes themes
and picks words; code builds the grid and enforces every rule; a reviewer agent
scores quality against a written rubric; and a playable web page measures how
hard levels really are, so the difficulty model can be checked against people.

<p align="center"><img src="docs/game.png" width="260" alt="the playtest game"> &nbsp; <img src="docs/curve.png" width="520" alt="difficulty curve of a 30-level pack"></p>

## Why it's built this way

**The model never decides what's valid.** It only picks from words the solver
computed for that wheel, and anything else is dropped and reported back. Grid
layout, dictionary rules, accidental words, connectivity and repeats are all
checked in code (`wheelhouse/checks.py`). A level that fails any check is never
shipped; the model gets the exact failures and tries again.

**Taste is measured, not assumed.** The reviewer's verdicts are compared with
your own ratings (`rate` → `agreement`), so you know how far to trust the judge,
and which mistakes it makes: shipping a level you'd reject is counted separately.

**Difficulty is a hypothesis until players say otherwise.** The score is a
weighted sum of features you can compute without a player. The playtest checks
whether it predicts real solve times, and `calibrate` refits the weights.

**There is a baseline.** `--generator baseline` makes levels with no model at
all (random aha word, most common sub-words). If the agent's levels don't beat it
on the reviewer and your own ratings, the model isn't earning its cost.

## Topical themes from what's trending

Models only know the world up to their training cutoff, so the pipeline brings
in current events itself:

```bash
python -m wheelhouse trends                      # Google Trends, India (default)
python -m wheelhouse trends --geo US             # another country
python -m wheelhouse trends --source wikipedia   # yesterday's most-read Wikipedia articles
python -m wheelhouse trends --file my_trends.txt # your own list: "title | context" per line
python -m wheelhouse pack --size 30 --name this-week --review --topical
```

1. **Fetch** trends, with news headlines where the source has them, so the model knows what each one is.
2. **Safety filter in code:** anything whose title or headlines mention deaths, crime, disasters, politics or health scares is dropped before the model sees it.
3. **Model turns the rest into themes**, keeping only light pop culture (film, TV, music, sports, games, festivals, food, fashion, tech launches), with a friendly title and 6–12 everyday words linked to it.
4. **Code validates the reply:** the trend must be one that was actually listed, the category must be allowed, and the theme text goes through the safety filter again.
5. **Generation** cycles through the themes. The theme is fixed in code, and grid words are still ordinary dictionary words, so a cricket-final level uses "pitch" and "score", never player names. Each level records which trend it came from, and the game shows a "trending" tag.

**Freshness.** Topical levels go stale, so the pack builder adds a cost of
`--freshness-weight` difficulty points (default 2) for each day since the trend
was fetched, and never uses a trend older than `--max-trend-age` days (default 7).
Evergreen levels count as 4 days old: a fresh trend beats an evergreen level of
similar difficulty, a week-old trend loses to it, and a level far off the curve
still loses to a closer one. `--reuse` adds earlier runs' levels that aren't in
another pack, so yesterday's leftovers compete with today's:

```bash
python -m wheelhouse pack --size 30 --name today --reuse --topical --review
python -m wheelhouse pack --size 30 --name today --reuse --pool-factor 0   # choose only from existing levels
```

The pack file records each level's `trend_age_days` plus the topical share and
mean trend age, and the curve plot circles the topical levels.

Themes are saved to `data/trends/<date>-<source>.json`, so a pack can always be
traced back to the trends behind it. The Wikipedia source's parser is tested, but
it wasn't run against the live API during the build.

## How a level is made

```
 propose_seeds (LLM)  ─►  code: aha word is common, right length, unused, makes enough words
        │                          └─ rejected? reasons go back to the model
        ▼
 solver (code)        ─►  every allowed word the wheel can make, tagged A/B/C by commonness
        ▼
 pick_words (LLM)     ─►  code drops anything not on the list
        ▼
 layout (code)        ─►  crossword placement, compactness search
        ▼
 checks (code)        ─►  11 checks; failures go back to pick_words (up to 3 tries)
        ▼
 difficulty (code)    ─►  off the target band? one more try to adjust
        ▼
 reviewer (LLM)       ─►  rubric scores, accept/reject, schema-validated
        ▼
 pack builder         ─►  pick levels to follow a rising curve with breathers every 5th level
```

Every model call, proposal, check result, level and review is written to
`runs/<id>/trace.jsonl`; `report` turns it into acceptance rate, failure reasons,
tokens, cost per accepted level and latency p50/p95.

### The checks

| check | rule |
|---|---|
| `wheel_size` | 5, 6 or 7 letters |
| `spelled_from_wheel` | every grid word can be spelled from the wheel |
| `grid_words_are_common` | Zipf ≥ 3.0 and in two dictionaries (filters surnames and oddities) |
| `word_count` | 4–9 grid words |
| `no_duplicate_words` | no word twice |
| `has_aha_word` | one word uses every letter |
| `all_words_placed` | the layout fitted every picked word |
| `grid_fits_screen` | at most 10×10 |
| `grid_connected` | one connected grid |
| `no_accidental_words` | every run of 2+ letters is a placed word (re-verifies the layout) |
| `not_a_repeat` | same letters and words never ship twice |

Blocked words (profanity plus `data/blocklist.txt`) are removed from the word
list entirely, so they can't even appear as bonus words.

## Setup

```bash
pip install -r requirements.txt
python -m pytest            # 55 tests, no API key needed
```

Pick a model:

```bash
# Claude
export ANTHROPIC_API_KEY=sk-ant-api03-...
export WHEELHOUSE_MODEL=claude-sonnet-5-5         # or claude-haiku-5-5 for cheaper runs

# or a local model through Ollama
export WHEELHOUSE_PROVIDER=ollama WHEELHOUSE_MODEL=qwen2.5:7b
```

`--provider dryrun` runs the whole pipeline with a stand-in "model" that has no
taste, for free. Use it to check your setup, never to judge quality.

## Workflow

```bash
# 1. a few levels to look at
python -m wheelhouse generate --n 5 --band medium
python -m wheelhouse show runs/<id>/levels.jsonl

# 2. a 30-level pack: pool of 60, reviewer filters, curve selection, plot
python -m wheelhouse pack --size 30 --name pack-v1 --review
python -m wheelhouse report runs/<id>

# 3. the same pack size from the baseline, for comparison
python -m wheelhouse pack --size 30 --name pack-baseline --generator baseline

# 4. judge vs you: review a set of levels, rate the same set yourself, compare
python -m wheelhouse review runs/<id>/levels.jsonl
python -m wheelhouse rate runs/<id>/levels.jsonl
python -m wheelhouse agreement

# 5. playtest: serve the game, send the link to friends, collect their exports
python -m wheelhouse web packs/pack-v1.json
python -m http.server 8000 -d web       # then open http://localhost:8000
python -m wheelhouse playtest packs/pack-v1.json results/playtest-*.json
python -m wheelhouse calibrate packs/pack-v1.json results/playtest-*.json --save
```

To let friends play from their phones, host the `web/` folder anywhere static
(GitHub Pages works) after running `wheelhouse web`. Results stay in each
player's browser until they tap **Export results** and send you the file.

## The numbers worth reporting

After a real run, these are the results that mean something:

1. **Checks:** share of candidate levels that passed on the first try, the top failure reasons, and how many model picks used words that weren't on the list.
2. **Judge vs you:** verdict agreement and Cohen's kappa on about 50 levels, and how many levels the judge would have shipped that you rejected.
3. **Agent vs baseline:** your average rating (and the judge's) for agent levels vs baseline levels.
4. **Difficulty:** Spearman correlation between the score and median solve time, before and after calibration, and how many players.
5. **Cost:** cost per accepted level and p50/p95 model latency.

`packs/sample-baseline.json` is a 30-level pack from the baseline generator, so
the game is playable before you've run a model.

## Layout

```
wheelhouse/
  lexicon.py     word list + solver            layout.py    crossword placement
  checks.py      the 11 hard rules             difficulty.py features, score, bands
  llm.py         Claude / Ollama / fake        generator.py agent + baseline generators
  reviewer.py    rubric judge                  pack.py      curve + freshness-aware selection
  evaluate.py    report, agreement, playtest, calibrate
  trace.py       JSONL tracing                 cli.py       commands
  trends.py      trending topics -> safe game themes
prompts/         generator and reviewer prompts (the rubric lives in rubric.md)
data/words.tsv   28.6K words with Zipf frequency (rebuild: python scripts/build_lexicon.py)
web/index.html   the playtest game (single file, no build step)
```

## Known limits

- Word data comes from wordfreq, Webster's 2nd and GCIDE. Some odd words and names
  still slip through; add them to `data/blocklist.txt` and rebuild.
- The difficulty weights start as hand-set guesses. Treat scores as rankings until you've calibrated on a playtest.
- `calibrate` reports an in-sample fit. Check new weights on a second playtest before trusting them.
- No art generation: themes are text only.

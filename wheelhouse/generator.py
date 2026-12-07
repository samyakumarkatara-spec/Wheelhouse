"""Level generators.

AgentGenerator: the model proposes themes and aha words, then picks grid words
from a list the solver computed. Code builds the grid, runs every check, and
sends the exact failures back to the model for another try.

BaselineGenerator: no model. Random aha word plus the most common sub-words.
It is the comparison point: if the agent's levels don't beat it on the
reviewer and on your own ratings, the model isn't earning its cost."""
from __future__ import annotations

import math
import random
import time
import uuid

from wheelhouse import checks, config, difficulty, layout
from wheelhouse.lexicon import Lexicon
from wheelhouse.llm import LLM, LLMError
from wheelhouse.trace import NullTracer, Tracer

BAND_GUIDANCE = {
    "easy": "4-5 words, mostly A-commonness, short words; wheel words should jump out.",
    "medium": "5-7 words, mix of A and B, a couple of 5+ letter words.",
    "hard": "7-9 words, include longer words and a few B or C words, fewer short giveaways.",
}
BAND_WHEEL = {"easy": 5, "medium": 6, "hard": 7}


def _prompt(name: str) -> str:
    return (config.PROMPTS_DIR / f"{name}.md").read_text()


def _commonness_tag(z: float) -> str:
    return "A" if z >= 4.3 else "B" if z >= 3.6 else "C"


def make_level(letters: list[str], picks: list[str], **meta) -> dict:
    lay = layout.build(picks, max_dim=config.MAX_GRID_DIM)
    return {
        "id": meta.pop("id", uuid.uuid4().hex[:8]),
        "letters": letters,
        "words": [p.as_dict() for p in lay.placements],
        "unplaced": lay.unplaced,
        **meta,
    }


def finish(level: dict, lx: Lexicon) -> dict:
    """Add bonus words and the difficulty assessment to a level that passed the checks."""
    grid = {p["word"] for p in level["words"]}
    level["bonus_words"] = [w for w in lx.words_from(level["letters"]) if w not in grid]
    level["difficulty"] = difficulty.assess(level, lx)
    level["created_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    return level


class AgentGenerator:
    def __init__(self, llm: LLM, lx: Lexicon, tracer: Tracer | None = None, seed: int | None = None):
        self.llm = llm
        self.lx = lx
        self.tracer = tracer or NullTracer()
        self.rng = random.Random(seed)
        self.system = _prompt("generator_system")

    # -- step 1: themes and aha words ----------------------------------------
    def _seed_ok(self, seed: str, wheel_size: int, used: set[str]) -> str | None:
        if len(seed) != wheel_size:
            return f"'{seed}' has {len(seed)} letters, need {wheel_size}"
        if not seed.isalpha():
            return f"'{seed}' is not a single word"
        if seed in used:
            return f"'{seed}' was already used"
        if not self.lx.is_grid_word(seed) or self.lx.commonness(seed) < config.MIN_ZIPF_SEED:
            return f"'{seed}' is not common enough for an aha word"
        n = len(self.lx.grid_words_from(seed))
        if n < config.MIN_GRID_WORDS + 2:
            return f"'{seed}' only makes {n} allowed words, too few for a level"
        return None

    def propose_seeds(self, band: str, used: set[str], recent_themes: list[str], topic: dict | None = None) -> list[dict]:
        wheel = BAND_WHEEL[band]
        feedback = ""
        topic_block = ""
        if topic:
            topic_block = (
                f"\nThis level has a fixed topical theme: \"{topic['theme']}\"\n"
                f"It is inspired by something trending now: {topic['trend']} ({topic.get('hook', '')}).\n"
                f"Everyday words linked to it: {', '.join(topic.get('words', [])) or 'none given'}.\n"
                "Use this theme for every proposal, and pick aha words that clearly belong to it.\n"
            )
        for attempt in range(config.MAX_SEED_ATTEMPTS):
            user = _prompt("propose_seeds").format(
                n=5, wheel_size=wheel, band=band, topic=topic_block,
                used_seeds=", ".join(sorted(used)[-40:]) or "none",
                recent_themes=", ".join(recent_themes[-10:]) or "none", feedback=feedback,
            )
            out = self.llm.chat_json("propose_seeds", self.system, user)
            good, bad = [], []
            for p in out.get("proposals", []):
                if topic:
                    p["theme"] = topic["theme"]  # the topical theme is fixed in code, not left to the model
                seed = str(p.get("seed", "")).strip().lower()
                why_not = self._seed_ok(seed, wheel, used)
                (bad if why_not else good).append({**p, "seed": seed, **({"rejected": why_not} if why_not else {})})
            self.tracer.emit("proposal", step="seeds", attempt=attempt, accepted=[g["seed"] for g in good],
                             rejected=[(b["seed"], b["rejected"]) for b in bad])
            if good:
                return good
            feedback = "\nYour last proposals were all rejected:\n" + "\n".join(f"- {b['rejected']}" for b in bad) + "\n"
        return []

    # -- step 2: pick grid words, with check feedback --------------------------
    def build_from_seed(self, theme: str, seed: str, band: str, history: set[str], fixed_theme: bool = False) -> dict | None:
        cands = self.lx.grid_words_from(seed)
        cand_set = set(cands)
        listing = "\n".join(f"- {w} ({_commonness_tag(self.lx.commonness(w))})" for w in cands)
        letters = list(seed)
        self.rng.shuffle(letters)
        feedback = ""
        for attempt in range(config.MAX_PICK_ATTEMPTS):
            theme_rule = (
                f'The theme is fixed: keep "theme" exactly as "{theme}".' if fixed_theme else
                "Name the theme LAST: look at the words you picked and give the level the theme that "
                "best fits them. You may keep the suggested theme or replace it."
            )
            user = _prompt("pick_words").format(
                theme=theme, seed=seed, band=band, letters=" ".join(l.upper() for l in letters),
                candidates=listing, min_words=config.MIN_GRID_WORDS, max_words=config.MAX_GRID_WORDS,
                band_guidance=BAND_GUIDANCE[band], feedback=feedback, theme_rule=theme_rule,
            )
            out = self.llm.chat_json("pick_words", self.system, user)
            raw = [str(w).strip().lower() for w in out.get("words", [])]
            picks = [w for w in dict.fromkeys(raw) if w in cand_set]
            off_list = [w for w in raw if w not in cand_set]
            final_theme = theme if fixed_theme else (str(out.get("theme") or theme).strip() or theme)
            on_theme = [w for w in dict.fromkeys(str(x).strip().lower() for x in out.get("on_theme", [])) if w in picks]
            level = make_level(letters, picks, theme=final_theme, suggested_theme=theme, target_band=band,
                               source="agent", model=f"{self.llm.provider}:{self.llm.model}",
                               why=out.get("why", ""), on_theme=on_theme)
            results = checks.run_all(level, self.lx, history)
            need = math.ceil(len(picks) * config.MIN_ON_THEME_SHARE)
            results.append(checks.CheckResult(
                "theme_coverage", len(on_theme) >= need,
                "" if len(on_theme) >= need else
                f"only {len(on_theme)} of {len(picks)} words fit the theme \"{final_theme}\" (need {need}): "
                f"pick more on-theme words, or choose a theme that fits the words"))
            fails = checks.failures(results)
            if off_list:
                fails.insert(0, checks.CheckResult("picked_from_list", False, f"not in the allowed list: {off_list}"))
            self.tracer.emit("proposal", step="pick", seed=seed, attempt=attempt, picks=picks, off_list=off_list)
            self.tracer.emit("checks", seed=seed, attempt=attempt, level_id=level["id"],
                             results=[r.as_dict() for r in results], passed=not fails)
            if not fails:
                finish(level, self.lx)
                got = level["difficulty"]["band"]
                if got != band and attempt < config.MAX_PICK_ATTEMPTS - 1:
                    order = ["easy", "medium", "hard"]
                    direction = "easier" if order.index(got) > order.index(band) else "harder"
                    feedback = (f"\nThe last pick passed every check but scored {level['difficulty']['score']} "
                                f"({got}); the target is {band}. Make it {direction}. Last pick: {picks}\n")
                    self.tracer.emit("proposal", step="band_retry", seed=seed, attempt=attempt, got=got, want=band)
                    continue
                level["attempts"] = attempt + 1
                return level
            feedback = ("\nYour last pick failed these checks; fix them:\n"
                        + "\n".join(f"- {f.name}: {f.detail}" for f in fails) + f"\nLast pick: {picks}\n")
        return None

    def generate(self, band: str, history: set[str], used: set[str], recent_themes: list[str],
                 topic: dict | None = None) -> dict | None:
        t0 = time.perf_counter()
        self.tracer.context = {"band": band, **({"topic": topic["theme"]} if topic else {})}
        try:
            proposals = self.propose_seeds(band, used, recent_themes, topic)
            for p in proposals:
                level = self.build_from_seed(p.get("theme", ""), p["seed"], band, history, fixed_theme=bool(topic))
                if level:
                    if topic:
                        level["trend"] = {k: topic.get(k) for k in ("trend", "source", "category", "hook", "date")}
                    self.tracer.emit("level", status="accepted", level_id=level["id"], seed=p["seed"],
                                     theme=level["theme"], score=level["difficulty"]["score"],
                                     got_band=level["difficulty"]["band"], seconds=round(time.perf_counter() - t0, 2))
                    return level
                used.add(p["seed"])  # don't keep proposing a seed that failed
        except LLMError as e:
            self.tracer.emit("level", status="error", error=str(e)[:500], seconds=round(time.perf_counter() - t0, 2))
            return None
        self.tracer.emit("level", status="gave_up", seconds=round(time.perf_counter() - t0, 2))
        return None


class BaselineGenerator:
    """No model: random aha word, most common sub-words. Same checks."""
    PICKS = {"easy": 4, "medium": 6, "hard": 8}

    def __init__(self, lx: Lexicon, tracer: Tracer | None = None, seed: int | None = None):
        self.lx = lx
        self.tracer = tracer or NullTracer()
        self.rng = random.Random(seed)
        self._seeds = {
            n: [w for w in lx.core if len(w) == n and lx.commonness(w) >= config.MIN_ZIPF_SEED]
            for n in config.WHEEL_SIZES
        }

    def generate(self, band: str, history: set[str], used: set[str], recent_themes=None, topic=None) -> dict | None:
        t0 = time.perf_counter()  # the baseline has no model, so it ignores topics
        self.tracer.context = {"band": band}
        pool = sorted(w for w in self._seeds[BAND_WHEEL[band]] if w not in used)
        for _ in range(30):
            seed = self.rng.choice(pool)
            cands = [w for w in self.lx.grid_words_from(seed) if w != seed]
            if len(cands) < config.MIN_GRID_WORDS + 1:
                continue
            k = self.PICKS[band] - 1
            top = cands[: max(k * 2, k)]
            top.sort(key=lambda w: -self.lx.commonness(w))
            picks = [seed] + self.rng.sample(top[: k + 3], min(k, len(top)))
            letters = list(seed)
            self.rng.shuffle(letters)
            level = make_level(letters, picks, theme="", target_band=band, source="baseline", model="none")
            results = checks.run_all(level, self.lx, history)
            self.tracer.emit("checks", seed=seed, level_id=level["id"], results=[r.as_dict() for r in results],
                             passed=not checks.failures(results))
            if not checks.failures(results):
                finish(level, self.lx)
                level["attempts"] = 1
                self.tracer.emit("level", status="accepted", level_id=level["id"], seed=seed,
                                 score=level["difficulty"]["score"], got_band=level["difficulty"]["band"],
                                 seconds=round(time.perf_counter() - t0, 2))
                return level
            used.add(seed)
        self.tracer.emit("level", status="gave_up", seconds=round(time.perf_counter() - t0, 2))
        return None

"""Reviewer agent: scores a level against prompts/rubric.md.

The reply is validated in code: every criterion must be an integer 1-5, the
verdict must be accept or reject, and a reason must be given. A reply that
breaks the schema is retried once, then recorded as an error, never guessed."""
from __future__ import annotations

from wheelhouse import config, layout
from wheelhouse.llm import LLM, LLMError
from wheelhouse.trace import NullTracer, Tracer

CRITERIA = ["theme_fit", "aha_word", "word_quality", "variety", "fairness"]


def describe(level: dict) -> str:
    words = sorted((p["word"] for p in level["words"]), key=lambda w: (-len(w), w))
    d = level.get("difficulty", {})
    return (
        f"Theme: {level.get('theme') or '(none given)'}\n"
        f"Wheel letters: {' '.join(l.upper() for l in level['letters'])}\n"
        f"Grid words: {', '.join(words)}\n"
        f"Difficulty label: {d.get('band', '?')} (score {d.get('score', '?')} of 100)\n"
        f"Grid as the player first sees it (every cell starts blank; a word appears only once found):\n"
        f"{layout.render(level['words'], reveal=False)}\n"
        f"Answer key (hidden from the player):\n{layout.render(level['words'])}\n"
    )


def validate(out: dict) -> str | None:
    scores = out.get("scores")
    if not isinstance(scores, dict):
        return "missing scores object"
    for c in CRITERIA:
        v = scores.get(c)
        if not isinstance(v, int) or not 1 <= v <= 5:
            return f"scores.{c} must be an integer 1-5, got {v!r}"
    if not isinstance(out.get("overall"), int) or not 1 <= out["overall"] <= 5:
        return f"overall must be an integer 1-5, got {out.get('overall')!r}"
    if out.get("verdict") not in ("accept", "reject"):
        return f"verdict must be accept or reject, got {out.get('verdict')!r}"
    if not str(out.get("reason", "")).strip():
        return "reason is empty"
    return None


class Reviewer:
    def __init__(self, llm: LLM, tracer: Tracer | None = None):
        self.llm = llm
        self.tracer = tracer or NullTracer()
        self.system = (config.PROMPTS_DIR / "rubric.md").read_text()

    def review(self, level: dict) -> dict:
        user = describe(level) + "\nReview this level."
        problem = None
        for attempt in range(2):
            try:
                out = self.llm.chat_json("review", self.system, user if not problem else
                                         f"{user}\n\nYour last reply was invalid: {problem}. Follow the JSON format exactly.")
            except LLMError as e:
                problem = str(e)
                continue
            problem = validate(out)
            if not problem:
                rec = {
                    "level_id": level["id"], "scores": out["scores"], "overall": out["overall"],
                    "verdict": out["verdict"], "reason": out["reason"],
                    # flag replies whose verdict contradicts their own score
                    "inconsistent": (out["verdict"] == "accept" and out["overall"] <= 2)
                    or (out["verdict"] == "reject" and out["overall"] >= 4),
                    "model": f"{self.llm.provider}:{self.llm.model}",
                }
                self.tracer.emit("review", **rec)
                return rec
        rec = {"level_id": level["id"], "error": problem, "model": f"{self.llm.provider}:{self.llm.model}"}
        self.tracer.emit("review", **rec)
        return rec

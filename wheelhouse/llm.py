"""Model providers behind one small interface: `chat_json(name, system, user) -> dict`.

Providers: Claude (Anthropic API), any local model through Ollama, and a
FakeLLM for tests and offline runs. Every call is traced with latency and tokens.
If a reply is not valid JSON, the model gets one repair attempt."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Callable

from wheelhouse import config
from wheelhouse.trace import NullTracer, Tracer


class LLMError(Exception):
    pass


def extract_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON object in reply")
    return json.loads(text[start : end + 1])


class LLM:
    provider = "base"

    def __init__(self, model: str, tracer: Tracer | None = None, temperature: float = 0.7):
        self.model = model
        self.tracer = tracer or NullTracer()
        self.temperature = temperature

    def _raw(self, system: str, user: str) -> tuple[str, int, int]:
        raise NotImplementedError

    def _call(self, name: str, system: str, user: str) -> str:
        t0 = time.perf_counter()
        try:
            text, tin, tout = self._raw(system, user)
        except Exception as e:  # noqa: BLE001 - recorded, then re-raised as LLMError
            self.tracer.emit("llm_call", name=name, provider=self.provider, model=self.model,
                             latency_s=round(time.perf_counter() - t0, 3), ok=False, error=str(e)[:500])
            raise LLMError(f"{self.provider} call failed: {e}") from e
        self.tracer.emit("llm_call", name=name, provider=self.provider, model=self.model,
                         latency_s=round(time.perf_counter() - t0, 3), ok=True,
                         tokens_in=tin, tokens_out=tout, reply=text[:2000])
        return text

    def chat_json(self, name: str, system: str, user: str) -> dict:
        text = self._call(name, system, user)
        try:
            return extract_json(text)
        except (ValueError, json.JSONDecodeError) as e:
            repair = (f"{user}\n\nYour previous reply was not valid JSON ({e}). "
                      "Reply again with only the JSON object, nothing else.")
            text = self._call(name + ":repair", system, repair)
            try:
                return extract_json(text)
            except (ValueError, json.JSONDecodeError) as e2:
                raise LLMError(f"model did not return valid JSON for {name}: {e2}") from e2


class AnthropicLLM(LLM):
    provider = "anthropic"

    def __init__(self, model: str, tracer=None, temperature: float = 0.7):
        super().__init__(model, tracer, temperature)
        import anthropic

        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise LLMError("ANTHROPIC_API_KEY is not set")
        # Personal keys (sk-ant-usr-...) need a recent API version header; older defaults
        # are rejected as "invalid x-api-key".
        self.client = anthropic.Anthropic(timeout=config.LLM_TIMEOUT_S,
                                          default_headers={"anthropic-version": config.ANTHROPIC_VERSION})

    def _raw(self, system, user):
        # Newer versions of the anthropic library reject `temperature`, so it isn't sent;
        # the model's default sampling is used for Claude.
        msg = self.client.messages.create(
            model=self.model, max_tokens=2000,
            system=system, messages=[{"role": "user", "content": user}],
        )
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        return text, msg.usage.input_tokens, msg.usage.output_tokens


class OllamaLLM(LLM):
    provider = "ollama"

    def _raw(self, system, user):
        import httpx

        r = httpx.post(
            f"{config.OLLAMA_URL}/api/chat",
            json={"model": self.model, "stream": False, "format": "json",
                  "options": {"temperature": self.temperature},
                  "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]},
            timeout=config.LLM_TIMEOUT_S,
        )
        r.raise_for_status()
        d = r.json()
        return d["message"]["content"], d.get("prompt_eval_count", 0), d.get("eval_count", 0)


class FakeLLM(LLM):
    """Answers with a function of (name, user prompt). Used in tests and dry runs."""
    provider = "fake"

    def __init__(self, responder: Callable[[str, str], str | dict], tracer=None):
        super().__init__("fake", tracer)
        self.responder = responder
        self.calls: list[tuple[str, str]] = []

    def _call(self, name, system, user):
        self.calls.append((name, user))
        return super()._call(name, system, user)

    def _raw(self, system, user):
        out = self.responder(self.calls[-1][0], user)
        text = out if isinstance(out, str) else json.dumps(out)
        return text, len(user) // 4, len(text) // 4


def dry_run_responder(seed: int = 0):
    """Stand-in for a model so the whole pipeline can run for free (--provider dryrun).
    It answers with plausible JSON but has no taste: use it to test plumbing, never to judge quality."""
    import random
    import re as _re

    from wheelhouse import lexicon

    rng = random.Random(seed)
    lx = lexicon.load()

    def respond(name: str, user: str):
        if name.startswith("propose_seeds"):
            n = int(_re.search(r"exactly (\d+) letters", user).group(1))
            pool = [w for w in lx.core if len(w) == n and lx.commonness(w) >= 4.0]
            return {"proposals": [{"theme": "dry run", "seed": w, "why": "random"} for w in rng.sample(sorted(pool), 5)]}
        if name.startswith("pick_words"):
            seed_word = _re.search(r"Aha word \(must be included\): (\w+)", user).group(1)
            cands = _re.findall(r"^- (\w+) \(([ABC])\)", user, _re.M)
            k = 4 if "Target difficulty: easy" in user else 6 if "medium" in user else 8
            common = [w for w, tag in cands if tag in "AB" and w != seed_word]
            words = [seed_word] + common[: k - 1]
            return {"theme": "dry run", "words": words, "on_theme": words, "why": "most common words"}
        if name.startswith("trend_themes"):
            titles = _re.findall(r"^\d+\. (.+?)(?:  \(traffic|$)", user, _re.M)
            return {"themes": [{"trend": t, "category": "culture", "theme": f"{t.title()} Buzz", "hook": "dry run",
                                "words": ["party", "music", "dance", "night", "crowd", "light"]} for t in titles[:3]],
                    "skipped": [{"trend": t, "reason": "dry run"} for t in titles[3:]]}
        if name.startswith("review"):
            ov = rng.choice([2, 3, 4, 4, 5])
            sc = {c: max(1, min(5, ov + rng.choice([-1, 0, 0, 1]))) for c in
                  ["theme_fit", "aha_word", "word_quality", "variety", "fairness"]}
            return {"scores": sc, "overall": ov, "verdict": "accept" if ov >= 3 else "reject", "reason": "dry run"}
        raise LLMError(f"dry run has no answer for {name}")
    return respond


def make(provider: str | None = None, model: str | None = None, tracer=None, temperature: float = 0.7) -> LLM:
    provider = provider or config.PROVIDER
    model = model or config.MODEL
    if provider == "dryrun":
        return FakeLLM(dry_run_responder(), tracer)
    if provider == "anthropic":
        return AnthropicLLM(model, tracer, temperature)
    if provider == "ollama":
        return OllamaLLM(model, tracer, temperature)
    raise LLMError(f"unknown provider {provider!r} (use anthropic, ollama or dryrun)")

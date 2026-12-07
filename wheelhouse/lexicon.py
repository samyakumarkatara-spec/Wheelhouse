"""The word list and the solver.

The solver is the source of truth for which words a wheel can make. The model
never invents words: it only picks from what the solver returns."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from wheelhouse import config


@dataclass(frozen=True)
class Lexicon:
    zipf: dict[str, float]
    core: frozenset[str] = frozenset()  # also in a second dictionary (GCIDE)

    def is_valid(self, word: str) -> bool:
        return self.zipf.get(word, 0.0) >= config.MIN_ZIPF_VALID and len(word) >= config.MIN_WORD_LEN

    def commonness(self, word: str) -> float:
        return self.zipf.get(word, 0.0)

    def is_grid_word(self, word: str) -> bool:
        """Good enough to be an answer in the grid: common, and in both dictionaries."""
        return word in self.core and self.zipf.get(word, 0.0) >= config.MIN_ZIPF_GRID

    def grid_words_from(self, letters: str | list[str]) -> list[str]:
        return [w for w in self.words_from(letters, config.MIN_ZIPF_GRID) if w in self.core]

    def words_from(self, letters: str | list[str], min_zipf: float | None = None) -> list[str]:
        """Every valid word that can be spelled from the wheel's letters
        (each letter used at most as many times as it appears)."""
        floor = config.MIN_ZIPF_VALID if min_zipf is None else min_zipf
        pool = Counter("".join(letters))
        out = []
        for w, z in self.zipf.items():
            if z < floor or len(w) < config.MIN_WORD_LEN or len(w) > sum(pool.values()):
                continue
            if can_spell(w, pool):
                out.append(w)
        return sorted(out, key=lambda w: (-len(w), -self.zipf[w], w))


def can_spell(word: str, pool: Counter) -> bool:
    need = Counter(word)
    return all(pool[c] >= n for c, n in need.items())


@lru_cache(maxsize=1)
def load() -> Lexicon:
    path = config.DATA_DIR / "words.tsv"
    if not path.exists():
        raise FileNotFoundError(f"{path} missing. Run: python scripts/build_lexicon.py")
    zipf, core = {}, set()
    for line in path.read_text().splitlines():
        w, z, c = line.split("\t")
        zipf[w] = float(z)
        if c == "1":
            core.add(w)
    return Lexicon(zipf, frozenset(core))

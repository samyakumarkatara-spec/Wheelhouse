"""Hard rules every level must pass, enforced in code rather than in the prompt.

Each check returns a CheckResult. `run_all` runs every check and never stops
early, so a failed level reports all its problems to the generator at once."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass

from wheelhouse import config
from wheelhouse.layout import Layout, Placement
from wheelhouse.lexicon import Lexicon, can_spell


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""

    def as_dict(self):
        return asdict(self)


def _placements(level: dict) -> list[Placement]:
    return [Placement(**p) for p in level["words"]]


def wheel_size(level, lx):
    n = len(level["letters"])
    return CheckResult("wheel_size", n in config.WHEEL_SIZES, f"{n} letters (allowed {config.WHEEL_SIZES})")


def spelled_from_wheel(level, lx):
    pool = Counter("".join(level["letters"]))
    bad = [p["word"] for p in level["words"] if not can_spell(p["word"], pool)]
    return CheckResult("spelled_from_wheel", not bad, f"cannot be spelled from the wheel: {bad}" if bad else "")


def grid_words_are_common(level, lx: Lexicon):
    bad = [p["word"] for p in level["words"] if not lx.is_grid_word(p["word"])]
    return CheckResult(
        "grid_words_are_common", not bad,
        f"not common dictionary words (need Zipf >= {config.MIN_ZIPF_GRID} and in both dictionaries): {bad}" if bad else "",
    )


def word_count(level, lx):
    n = len(level["words"])
    ok = config.MIN_GRID_WORDS <= n <= config.MAX_GRID_WORDS
    return CheckResult("word_count", ok, f"{n} grid words (allowed {config.MIN_GRID_WORDS}-{config.MAX_GRID_WORDS})")


def no_duplicate_words(level, lx):
    c = Counter(p["word"] for p in level["words"])
    dup = [w for w, n in c.items() if n > 1]
    return CheckResult("no_duplicate_words", not dup, f"duplicates: {dup}" if dup else "")


def has_aha_word(level, lx):
    n = len(level["letters"])
    longs = [p["word"] for p in level["words"] if len(p["word"]) == n]
    return CheckResult("has_aha_word", bool(longs), "" if longs else f"no grid word uses all {n} letters")


def all_words_placed(level, lx):
    missing = level.get("unplaced", [])
    return CheckResult("all_words_placed", not missing, f"could not fit in the grid: {missing}" if missing else "")


def grid_fits_screen(level, lx):
    ps = _placements(level)
    if not ps:
        return CheckResult("grid_fits_screen", False, "empty grid")
    lay = Layout(ps)
    ok = lay.rows <= config.MAX_GRID_DIM and lay.cols <= config.MAX_GRID_DIM
    return CheckResult("grid_fits_screen", ok, f"{lay.rows}x{lay.cols} (max {config.MAX_GRID_DIM})")


def grid_connected(level, lx):
    ps = _placements(level)
    if not ps:
        return CheckResult("grid_connected", False, "empty grid")
    cells = set(Layout(ps).grid)
    start = next(iter(cells))
    seen, stack = {start}, [start]
    while stack:
        r, c = stack.pop()
        for n in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
            if n in cells and n not in seen:
                seen.add(n)
                stack.append(n)
    return CheckResult("grid_connected", len(seen) == len(cells), "" if len(seen) == len(cells) else "grid is in separate pieces")


def no_accidental_words(level, lx):
    """Every horizontal or vertical run of 2+ letters must be one of the placed words.
    Catches layouts where two words touch and spell nonsense."""
    ps = _placements(level)
    grid = Layout(ps).grid
    placed = {(p.row, p.col, p.dir, p.word) for p in ps}
    bad = []
    for d, (dr, dc) in (("H", (0, 1)), ("V", (1, 0))):
        for (r, c) in grid:
            if (r - dr, c - dc) in grid:
                continue  # not the start of a run
            run, rr, cc = "", r, c
            while (rr, cc) in grid:
                run += grid[(rr, cc)]
                rr, cc = rr + dr, cc + dc
            if len(run) >= 2 and (r, c, d, run) not in placed:
                bad.append(run)
    return CheckResult("no_accidental_words", not bad, f"unintended letter runs: {bad}" if bad else "")


def not_a_repeat(level, lx, history: set[str] | None = None):
    sig = signature(level)
    ok = not history or sig not in history
    return CheckResult("not_a_repeat", ok, "" if ok else "same letters and words as an earlier level")


def signature(level: dict) -> str:
    return "".join(sorted(level["letters"])) + ":" + ",".join(sorted(p["word"] for p in level["words"]))


CHECKS = [
    wheel_size, spelled_from_wheel, grid_words_are_common, word_count, no_duplicate_words,
    has_aha_word, all_words_placed, grid_fits_screen, grid_connected, no_accidental_words,
]


def run_all(level: dict, lx: Lexicon, history: set[str] | None = None) -> list[CheckResult]:
    results = [chk(level, lx) for chk in CHECKS]
    results.append(not_a_repeat(level, lx, history))
    return results


def failures(results: list[CheckResult]) -> list[CheckResult]:
    return [r for r in results if not r.ok]

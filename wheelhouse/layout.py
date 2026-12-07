"""Crossword layout: place words on a grid so they cross like a word-connect level.

Placement rules (standard crossword rules):
  * a word may only overlap existing letters where the letters match;
  * the cells just before and after a word must be empty;
  * a newly written cell may not touch another word side-on, except where it crosses.
The layout tries several word orders and keeps the most compact result.
`checks.no_accidental_words` re-verifies the final grid independently."""
from __future__ import annotations

import random
from dataclasses import dataclass, field

H, V = "H", "V"


@dataclass
class Placement:
    word: str
    row: int
    col: int
    dir: str  # "H" or "V"

    def cells(self):
        for i, ch in enumerate(self.word):
            yield (self.row, self.col + i, ch) if self.dir == H else (self.row + i, self.col, ch)

    def as_dict(self):
        return {"word": self.word, "row": self.row, "col": self.col, "dir": self.dir}


@dataclass
class Layout:
    placements: list[Placement] = field(default_factory=list)
    unplaced: list[str] = field(default_factory=list)

    @property
    def grid(self) -> dict[tuple[int, int], str]:
        g = {}
        for p in self.placements:
            for r, c, ch in p.cells():
                g[(r, c)] = ch
        return g

    def bounds(self):
        g = self.grid
        rs = [r for r, _ in g]
        cs = [c for _, c in g]
        return min(rs), min(cs), max(rs), max(cs)

    @property
    def rows(self):
        r0, _, r1, _ = self.bounds()
        return r1 - r0 + 1

    @property
    def cols(self):
        _, c0, _, c1 = self.bounds()
        return c1 - c0 + 1

    def normalised(self) -> "Layout":
        r0, c0, _, _ = self.bounds()
        return Layout([Placement(p.word, p.row - r0, p.col - c0, p.dir) for p in self.placements], list(self.unplaced))

    def crossings(self) -> int:
        seen: dict[tuple[int, int], int] = {}
        for p in self.placements:
            for r, c, _ in p.cells():
                seen[(r, c)] = seen.get((r, c), 0) + 1
        return sum(1 for n in seen.values() if n > 1)


def _fits(grid: dict, p: Placement) -> tuple[bool, int]:
    dr, dc = (0, 1) if p.dir == H else (1, 0)
    before = (p.row - dr, p.col - dc)
    after = (p.row + dr * len(p.word), p.col + dc * len(p.word))
    if before in grid or after in grid:
        return False, 0
    crosses = 0
    for r, c, ch in p.cells():
        if (r, c) in grid:
            if grid[(r, c)] != ch:
                return False, 0
            crosses += 1
            continue
        # side neighbours of a new cell must be empty
        sides = [(r - 1, c), (r + 1, c)] if p.dir == H else [(r, c - 1), (r, c + 1)]
        if any(s in grid for s in sides):
            return False, 0
    if crosses == len(p.word):  # would lie entirely on top of existing letters
        return False, 0
    return True, crosses


def _candidates(layout: Layout, word: str):
    grid = layout.grid
    for (r, c), ch in grid.items():
        for i, wc in enumerate(word):
            if wc != ch:
                continue
            for d in (H, V):
                p = Placement(word, r, c - i, d) if d == H else Placement(word, r - i, c, d)
                ok, crosses = _fits(grid, p)
                if ok and crosses:
                    yield p, crosses


def _score(layout: Layout) -> float:
    if not layout.placements:
        return float("-inf")
    area = layout.rows * layout.cols
    squareness = -abs(layout.rows - layout.cols)
    return 1000 * len(layout.placements) + 10 * layout.crossings() - area + 2 * squareness


def build(words: list[str], max_dim: int = 10, tries: int = 40, seed: int = 0) -> Layout:
    """Place as many words as possible; returns the best layout found."""
    rng = random.Random(seed)
    words = sorted(dict.fromkeys(words), key=len, reverse=True)
    best = Layout(unplaced=list(words))
    for t in range(tries):
        order = words[:1] + (rng.sample(words[1:], len(words) - 1) if t else words[1:])
        lay = Layout([Placement(order[0], 0, 0, H)])
        for w in order[1:]:
            opts = []
            for p, crosses in _candidates(lay, w):
                trial = Layout(lay.placements + [p])
                if trial.rows > max_dim or trial.cols > max_dim:
                    continue
                opts.append((crosses, -trial.rows * trial.cols, rng.random(), p))
            if opts:
                opts.sort(reverse=True)
                lay.placements.append(opts[0][3])
            else:
                lay.unplaced.append(w)
        if _score(lay) > _score(best):
            best = lay
        if not best.unplaced and t >= 10:
            break
    return best.normalised() if best.placements else best


def render(placements: list[dict] | list[Placement], reveal: bool = True) -> str:
    """Text picture of the grid, for the terminal and for the reviewer prompt."""
    ps = [p if isinstance(p, Placement) else Placement(**p) for p in placements]
    grid = Layout(ps).grid
    if not grid:
        return "(empty)"
    rs = [r for r, _ in grid]
    cs = [c for _, c in grid]
    lines = []
    for r in range(min(rs), max(rs) + 1):
        row = []
        for c in range(min(cs), max(cs) + 1):
            ch = grid.get((r, c))
            row.append((ch.upper() if reveal else "_") if ch else "·")
        lines.append(" ".join(row))
    return "\n".join(lines)

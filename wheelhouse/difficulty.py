"""Difficulty score for a level, from features you can compute without a player.

The default weights are a hand-set starting point. After a playtest,
`wheelhouse calibrate` fits new weights to real solve times and writes
data/calibrated_weights.json, which this module then uses instead."""
from __future__ import annotations

import json
import statistics

from wheelhouse import config
from wheelhouse.layout import Layout, Placement
from wheelhouse.lexicon import Lexicon

FEATURES = [
    "wheel_size",       # more letters = more combinations to try
    "grid_words",       # more answers to find
    "mean_len",         # longer words are harder to spot
    "rarity",           # 6 - mean Zipf of grid words (higher = rarer words)
    "rarest",           # 6 - min Zipf (one obscure word can stall a player)
    "decoys",           # common words the wheel makes that are NOT in the grid
    "crossing_ratio",   # crossings reveal letters, so more crossings = easier
]

# Each feature is scaled to roughly 0..1 with these (low, high) ranges, then weighted.
RANGES = {
    "wheel_size": (5, 7), "grid_words": (4, 9), "mean_len": (3, 6), "rarity": (0.5, 3.0),
    "rarest": (1.0, 3.0), "decoys": (0, 30), "crossing_ratio": (0.0, 0.5),
}
DEFAULT_WEIGHTS = {
    "wheel_size": 20, "grid_words": 15, "mean_len": 20, "rarity": 20,
    "rarest": 10, "decoys": 10, "crossing_ratio": -5,
}


def features(level: dict, lx: Lexicon) -> dict[str, float]:
    words = [p["word"] for p in level["words"]]
    zipfs = [lx.commonness(w) for w in words] or [0.0]
    lay = Layout([Placement(**p) for p in level["words"]])
    cells = len(lay.grid) or 1
    common = set(lx.grid_words_from(level["letters"]))
    return {
        "wheel_size": len(level["letters"]),
        "grid_words": len(words),
        "mean_len": statistics.mean(len(w) for w in words) if words else 0.0,
        "rarity": round(6 - statistics.mean(zipfs), 3),
        "rarest": round(6 - min(zipfs), 3),
        "decoys": len(common - set(words)),
        "crossing_ratio": round(lay.crossings() / cells, 3),
    }


def load_weights() -> dict[str, float]:
    path = config.DATA_DIR / "calibrated_weights.json"
    if path.exists():
        return json.loads(path.read_text())["weights"]
    return dict(DEFAULT_WEIGHTS)


def score(feats: dict[str, float], weights: dict[str, float] | None = None) -> float:
    """0-100, higher = harder."""
    w = weights or load_weights()
    raw = 0.0
    for f, wt in w.items():
        lo, hi = RANGES[f]
        x = (feats[f] - lo) / (hi - lo) if hi > lo else 0.0
        raw += wt * min(max(x, 0.0), 1.0)
    pos = sum(v for v in w.values() if v > 0)
    neg = sum(v for v in w.values() if v < 0)
    return round(100 * (raw - neg) / (pos - neg), 1) if pos - neg else 0.0


def band(s: float) -> str:
    return "easy" if s < 35 else "medium" if s < 60 else "hard"


def assess(level: dict, lx: Lexicon) -> dict:
    f = features(level, lx)
    s = score(f)
    return {"features": f, "score": s, "band": band(s)}

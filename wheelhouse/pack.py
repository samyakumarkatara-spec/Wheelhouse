"""Build a level pack whose difficulty follows a designed curve.

Curve: difficulty rises steadily across the pack, and every 5th level is a
"breather" that drops back down, so players get a win before the next climb.
The builder generates a pool of levels (about 2x the pack size), then picks
the level closest to each target, avoiding the same theme twice in a row.

Freshness: topical levels go stale. Each level's cost is its distance from the
target difficulty plus `weight` points per day since its trend was fetched.
Levels whose trend is older than `max_age` days are never used. Evergreen
(non-topical) levels count as `evergreen_age` days old, so a fresh trend beats
an evergreen level of similar difficulty, but an evergreen level beats a stale trend."""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path

from wheelhouse import difficulty


def target_curve(n: int, lo: float = 20, hi: float = 75, breather_every: int = 5, dip: float = 18) -> list[float]:
    out = []
    for i in range(n):
        t = lo + (hi - lo) * (i / max(n - 1, 1))
        if breather_every and (i + 1) % breather_every == 0:
            t = max(lo - 5, t - dip)
        out.append(round(t, 1))
    return out


def band_for_target(t: float) -> str:
    return difficulty.band(t)


@dataclass
class Freshness:
    weight: float = 2.0        # difficulty points per day of trend age
    max_age: int = 7           # days; older topical levels are excluded
    evergreen_age: float = 4.0  # how old a non-topical level "counts as"
    today: dt.date | None = None


def trend_age(level: dict, today: dt.date) -> int | None:
    """Days since the level's trend was fetched; None for evergreen levels or unknown dates."""
    d = (level.get("trend") or {}).get("date")
    if not d:
        return None
    try:
        return max((today - dt.date.fromisoformat(d)).days, 0)
    except ValueError:
        return None


def select(pool: list[dict], targets: list[float], reviews: dict[str, dict] | None = None,
           fresh: Freshness | None = None) -> list[dict]:
    """Greedy: for each target in order, take the unused level with the lowest cost
    (distance from target + freshness penalty), preferring a theme different from the
    previous level. With reviews, rejected levels are skipped."""
    fresh = fresh or Freshness()
    today = fresh.today or dt.date.today()
    usable = []
    for l in pool:
        if reviews and reviews.get(l["id"], {}).get("verdict") != "accept":
            continue
        age = trend_age(l, today)
        if age is not None and age > fresh.max_age:
            continue
        usable.append((l, age))
    used, out, last_theme = set(), [], None
    for t in targets:
        free = [(l, a) for l, a in usable if l["id"] not in used]
        if not free:
            break
        # prefer a different theme from the previous level, but don't stall if none is left
        opts = [(l, a) for l, a in free if not l.get("theme") or l.get("theme") != last_theme] or free

        def cost(item):
            l, a = item
            return abs(l["difficulty"]["score"] - t) + fresh.weight * (fresh.evergreen_age if a is None else a)
        best, age = min(opts, key=cost)
        used.add(best["id"])
        out.append({**best, "target": t, "trend_age_days": age})
        last_theme = best.get("theme")
    return out


def freshness_summary(levels: list[dict]) -> dict:
    ages = [l["trend_age_days"] for l in levels if l.get("trend_age_days") is not None]
    return {"topical_levels": f"{len(ages)}/{len(levels)}",
            "mean_trend_age_days": round(sum(ages) / len(ages), 1) if ages else None,
            "oldest_trend_days": max(ages) if ages else None}


def fit_error(levels: list[dict]) -> float:
    if not levels:
        return float("nan")
    return round(sum(abs(l["difficulty"]["score"] - l["target"]) for l in levels) / len(levels), 1)


def save(levels: list[dict], path: Path, name: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pack = {"name": name, "built": dt.date.today().isoformat(), "levels": levels,
            "curve_mae": fit_error(levels), **freshness_summary(levels)}
    path.write_text(json.dumps(pack, indent=1))


def plot(levels: list[dict], png: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    xs = list(range(1, len(levels) + 1))
    fig, ax = plt.subplots(figsize=(8, 3.2))
    ax.plot(xs, [l["target"] for l in levels], color="#9aa0a6", lw=1.5, ls="--", label="target curve")
    ax.plot(xs, [l["difficulty"]["score"] for l in levels], color="#2a6fdb", lw=2, marker="o", ms=4, label="level score")
    topical = [(x, l["difficulty"]["score"]) for x, l in zip(xs, levels) if l.get("trend")]
    if topical:
        ax.scatter(*zip(*topical), s=70, facecolors="none", edgecolors="#d9622b", lw=1.6, zorder=3, label="topical level")
    ax.set_xlabel("level")
    ax.set_ylabel("difficulty (0-100)")
    ax.set_ylim(0, 100)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, loc="upper left")
    ax.set_title(f"Difficulty curve (mean distance from target: {fit_error(levels)})", fontsize=10, loc="left")
    fig.tight_layout()
    fig.savefig(png, dpi=150)
    plt.close(fig)

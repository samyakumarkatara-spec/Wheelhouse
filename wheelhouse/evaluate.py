"""Evaluation: the run report, judge-vs-you agreement, and the playtest.

report     - from trace.jsonl: acceptance rate, why levels failed, model calls,
             tokens, cost per accepted level, latency p50/p95.
agreement  - the reviewer's verdicts vs your own ratings (data/ratings.jsonl):
             accuracy, Cohen's kappa, Spearman correlation, and every disagreement.
playtest   - exported results from the web game vs the difficulty score:
             does the score predict real solve time and hint use?
calibrate  - fit difficulty weights to real solve times."""
from __future__ import annotations

import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from wheelhouse import config, difficulty
from wheelhouse.trace import read


def _pct(xs: list[float], q: float) -> float:
    if not xs:
        return float("nan")
    xs = sorted(xs)
    k = (len(xs) - 1) * q
    f, c = math.floor(k), math.ceil(k)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


# ---------------------------------------------------------------- run report
def report(trace_path: Path) -> dict:
    ev = read(trace_path)
    levels = [e for e in ev if e["type"] == "level"]
    calls = [e for e in ev if e["type"] == "llm_call"]
    chk = [e for e in ev if e["type"] == "checks"]
    reviews = [e for e in ev if e["type"] == "review"]
    fails = Counter(r["name"] for e in chk for r in e["results"] if not r["ok"])
    accepted = [l for l in levels if l["status"] == "accepted"]
    tin = sum(c.get("tokens_in", 0) for c in calls)
    tout = sum(c.get("tokens_out", 0) for c in calls)
    cost = 0.0
    for c in calls:
        pin, pout = config.PRICES.get(c.get("model", ""), (0.0, 0.0))
        cost += c.get("tokens_in", 0) * pin / 1e6 + c.get("tokens_out", 0) * pout / 1e6
    lat = [c["latency_s"] for c in calls if c.get("ok")]
    band_hits = sum(1 for l in accepted if l.get("got_band") == l.get("band"))
    out = {
        "levels_requested": len(levels),
        "levels_accepted": len(accepted),
        "gave_up": sum(1 for l in levels if l["status"] == "gave_up"),
        "errors": sum(1 for l in levels if l["status"] == "error"),
        "level_error_messages": sorted({l.get("error", "")[:200] for l in levels if l["status"] == "error"})[:5],
        "candidates_checked": len(chk),
        "candidates_passed": sum(1 for e in chk if e["passed"]),
        "check_failures": dict(fails.most_common()),
        "hit_target_band": f"{band_hits}/{len(accepted)}",
        "llm_calls": len(calls),
        "llm_errors": sum(1 for c in calls if not c.get("ok")),
        "llm_error_messages": sorted({c.get("error", "")[:200] for c in calls if not c.get("ok")})[:5],
        "json_repairs": sum(1 for c in calls if c.get("name", "").endswith(":repair")),
        "tokens_in": tin,
        "tokens_out": tout,
        "est_cost_usd": round(cost, 4),
        "cost_per_accepted_level_usd": round(cost / len(accepted), 4) if accepted else None,
        "llm_latency_p50_s": round(_pct(lat, 0.5), 2) if lat else None,
        "llm_latency_p95_s": round(_pct(lat, 0.95), 2) if lat else None,
        "seconds_per_level_p50": round(_pct([l["seconds"] for l in accepted], 0.5), 2) if accepted else None,
    }
    if reviews:
        ok = [r for r in reviews if "verdict" in r]
        out["reviews"] = len(reviews)
        out["review_accept_rate"] = f"{sum(r['verdict'] == 'accept' for r in ok)}/{len(ok)}"
        out["review_inconsistent"] = sum(1 for r in ok if r.get("inconsistent"))
        out["review_errors"] = len(reviews) - len(ok)
    return out


# ---------------------------------------------------------- stats helpers
def spearman(xs: list[float], ys: list[float]) -> float:
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return r

    if len(xs) < 3:
        return float("nan")
    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return round(num / den, 3) if den else float("nan")


def cohen_kappa(a: list[str], b: list[str]) -> float:
    n = len(a)
    if not n:
        return float("nan")
    po = sum(x == y for x, y in zip(a, b)) / n
    labels = set(a) | set(b)
    pe = sum((a.count(l) / n) * (b.count(l) / n) for l in labels)
    return round((po - pe) / (1 - pe), 3) if pe < 1 else 1.0


# ------------------------------------------------------- judge vs you
def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()] if Path(path).exists() else []


def agreement(reviews: list[dict], ratings: list[dict]) -> dict:
    """Latest rating per level wins. Only levels with both a valid review and a rating count."""
    rv = {r["level_id"]: r for r in reviews if "verdict" in r}
    hu = {r["level_id"]: r for r in ratings}
    ids = sorted(set(rv) & set(hu))
    if not ids:
        return {"levels_compared": 0}
    jv = [rv[i]["verdict"] for i in ids]
    hv = [hu[i]["verdict"] for i in ids]
    disagreements = [
        {"level_id": i, "judge": rv[i]["verdict"], "judge_overall": rv[i]["overall"], "judge_reason": rv[i]["reason"],
         "you": hu[i]["verdict"], "your_overall": hu[i]["overall"], "your_note": hu[i].get("note", "")}
        for i in ids if rv[i]["verdict"] != hu[i]["verdict"]
    ]
    # the costly mistake: judge ships a level you would have rejected
    judge_pass_you_reject = sum(1 for i in ids if rv[i]["verdict"] == "accept" and hu[i]["verdict"] == "reject")
    return {
        "levels_compared": len(ids),
        "verdict_accuracy": f"{sum(a == b for a, b in zip(jv, hv))}/{len(ids)}",
        "cohen_kappa": cohen_kappa(jv, hv),
        "spearman_overall": spearman([rv[i]["overall"] for i in ids], [hu[i]["overall"] for i in ids]),
        "judge_accepted_you_rejected": judge_pass_you_reject,
        "judge_rejected_you_accepted": sum(1 for i in ids if rv[i]["verdict"] == "reject" and hu[i]["verdict"] == "accept"),
        "disagreements": disagreements,
    }


# ------------------------------------------------------------- playtest
def load_playtest(paths: list[Path]) -> list[dict]:
    rows = []
    for p in paths:
        d = json.loads(Path(p).read_text())
        for r in d.get("results", []):
            rows.append({**r, "player": d.get("player", "?")})
    return rows


def playtest(levels: list[dict], rows: list[dict]) -> dict:
    by = defaultdict(list)
    for r in rows:
        if r.get("completed"):
            by[r["level_id"]].append(r)
    table = []
    for l in levels:
        rs = by.get(l["id"], [])
        if not rs:
            continue
        table.append({
            "level_id": l["id"], "score": l["difficulty"]["score"], "players": len(rs),
            "median_seconds": round(statistics.median(r["seconds"] for r in rs), 1),
            "mean_hints": round(statistics.mean(r.get("hints", 0) for r in rs), 2),
        })
    players = sorted({r["player"] for r in rows})
    if len(table) < 3:
        return {"players": players, "levels_with_data": len(table), "note": "need at least 3 levels with results"}
    return {
        "players": players,
        "levels_with_data": len(table),
        "spearman_score_vs_seconds": spearman([t["score"] for t in table], [t["median_seconds"] for t in table]),
        "spearman_score_vs_hints": spearman([t["score"] for t in table], [t["mean_hints"] for t in table]),
        "per_level": table,
    }


def calibrate(levels: list[dict], rows: list[dict]) -> dict:
    """Least-squares fit of log(median solve seconds) on the scaled features.
    The fitted coefficients become the new difficulty weights (rescaled so the
    positive weights sum to 100). Needs more levels than features to mean much."""
    import numpy as np

    pt = playtest(levels, rows)
    if "per_level" not in pt or len(pt["per_level"]) <= len(difficulty.FEATURES) + 2:
        return {"error": f"need more than {len(difficulty.FEATURES) + 2} levels with playtest data"}
    secs = {t["level_id"]: t["median_seconds"] for t in pt["per_level"]}
    X, y = [], []
    for l in levels:
        if l["id"] not in secs:
            continue
        f = l["difficulty"]["features"]
        X.append([min(max((f[k] - lo) / (hi - lo), 0), 1) for k, (lo, hi) in
                  ((k, difficulty.RANGES[k]) for k in difficulty.FEATURES)] + [1.0])
        y.append(math.log(max(secs[l["id"]], 1)))
    coef, *_ = np.linalg.lstsq(np.array(X), np.array(y), rcond=None)
    w = dict(zip(difficulty.FEATURES, coef[:-1]))
    pos = sum(v for v in w.values() if v > 0) or 1
    weights = {k: round(100 * v / pos, 1) for k, v in w.items()}
    new_scores = [difficulty.score(l["difficulty"]["features"], weights) for l in levels if l["id"] in secs]
    rho_new = spearman(new_scores, [secs[l["id"]] for l in levels if l["id"] in secs])
    return {"weights": weights, "levels_used": len(y),
            "spearman_before": pt["spearman_score_vs_seconds"], "spearman_after_in_sample": rho_new,
            "warning": "in-sample fit; check it on a fresh playtest before trusting it"}

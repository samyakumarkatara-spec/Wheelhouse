"""Command line: python -m wheelhouse <command> --help"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path

from wheelhouse import checks, config, evaluate, layout, lexicon, pack
from wheelhouse.generator import AgentGenerator, BaselineGenerator
from wheelhouse.trace import Tracer


# ------------------------------------------------------------------ helpers
def load_levels(path: Path) -> list[dict]:
    path = Path(path)
    if path.suffix == ".json":
        return json.loads(path.read_text())["levels"]
    return evaluate.load_jsonl(path)


def all_known_levels() -> list[dict]:
    out = []
    for p in config.RUNS_DIR.glob("*/levels.jsonl"):
        out += evaluate.load_jsonl(p)
    for p in config.PACKS_DIR.glob("*.json"):
        out += json.loads(p.read_text()).get("levels", [])
    return out


def reusable_levels(exclude_pack: str) -> tuple[list[dict], dict[str, dict]]:
    """Levels from earlier runs that aren't in any other pack yet, plus every review on file."""
    in_packs = set()
    for p in config.PACKS_DIR.glob("*.json"):
        if p.stem != exclude_pack:
            in_packs |= {l["id"] for l in json.loads(p.read_text()).get("levels", [])}
    levels = {}
    for p in sorted(config.RUNS_DIR.glob("*/levels.jsonl")):
        for l in evaluate.load_jsonl(p):
            if l["id"] not in in_packs:
                levels[l["id"]] = l
    reviews = {}
    for p in [*sorted(config.RUNS_DIR.glob("*/reviews.jsonl")), config.DATA_DIR / "reviews.jsonl"]:
        for r in evaluate.load_jsonl(p):
            if "verdict" in r:
                reviews[r["level_id"]] = r
    return list(levels.values()), reviews


def make_generator(args, tracer, lx):
    if args.generator == "baseline":
        return BaselineGenerator(lx, tracer, seed=args.seed)
    from wheelhouse import llm

    return AgentGenerator(llm.make(args.provider, args.model, tracer), lx, tracer, seed=args.seed)


def show(level: dict) -> str:
    d = level.get("difficulty", {})
    words = ", ".join(sorted((p["word"] for p in level["words"]), key=lambda w: (-len(w), w)))
    return (f"[{level['id']}] theme: {level.get('theme') or '-'} | {d.get('band', '?')} {d.get('score', '?')}\n"
            f"wheel: {' '.join(l.upper() for l in level['letters'])}\nwords: {words}\n"
            f"{layout.render(level['words'])}\n")


def load_topics(arg: str | None) -> list[dict]:
    """--topical with no value uses the newest file in data/trends/; with a path, that file."""
    if arg is None:
        return []
    from wheelhouse import trends

    data = json.loads(Path(arg).read_text()) if arg != "latest" else trends.latest()
    if not data or not data.get("themes"):
        raise FileNotFoundError("no topical themes found; run: python -m wheelhouse trends")
    return [{**t, "date": data.get("date")} for t in data["themes"]]


def _generate(gen, bands: list[str], tracer: Tracer, topics: list[dict] | None = None) -> list[dict]:
    known = all_known_levels()
    history = {checks.signature(l) for l in known}
    used = {max((p["word"] for p in l["words"]), key=len) for l in known}
    themes = [l.get("theme", "") for l in known if l.get("theme")]
    out = []
    out_path = tracer.dir / "levels.jsonl"
    for i, band in enumerate(bands, 1):
        topic = topics[(i - 1) % len(topics)] if topics else None   # round-robin over trending themes
        lvl = gen.generate(band, history, used, themes, topic=topic)
        status = "ok" if lvl else "failed"
        print(f"  {i}/{len(bands)} {band:<6} {status}" + (f"  {lvl['difficulty']['score']:>5} {lvl.get('theme', '')}" if lvl else ""))
        if not lvl:
            continue
        history.add(checks.signature(lvl))
        used.add(max((p["word"] for p in lvl["words"]), key=len))
        if lvl.get("theme"):
            themes.append(lvl["theme"])
        with out_path.open("a") as f:
            f.write(json.dumps(lvl) + "\n")
        out.append(lvl)
    return out


# ----------------------------------------------------------------- commands
def cmd_generate(args):
    lx = lexicon.load()
    tracer = Tracer()
    gen = make_generator(args, tracer, lx)
    print(f"run {tracer.run_id}: generating {args.n} {args.band} levels with {args.generator}")
    levels = _generate(gen, [args.band] * args.n, tracer, load_topics(args.topical))
    print(f"\n{len(levels)}/{args.n} levels saved to {tracer.dir / 'levels.jsonl'}")
    print(json.dumps(evaluate.report(tracer.path), indent=1))


def cmd_pack(args):
    lx = lexicon.load()
    tracer = Tracer()
    targets = pack.target_curve(args.size)
    pool_bands = [pack.band_for_target(t) for t in targets] * args.pool_factor
    pool, reviews = [], None
    if pool_bands:
        gen = make_generator(args, tracer, lx)
        print(f"run {tracer.run_id}: generating a pool of {len(pool_bands)} levels for a {args.size}-level pack")
        pool = _generate(gen, pool_bands, tracer, load_topics(args.topical))
    if args.reuse:
        old, old_reviews = reusable_levels(args.name)
        new_ids = {l["id"] for l in pool}
        pool += [l for l in old if l["id"] not in new_ids]
        print(f"reusing {len(pool) - len(new_ids)} levels from earlier runs")
        if args.review:
            reviews = dict(old_reviews)
    if args.review:
        reviews = reviews or {}
        from wheelhouse import llm
        from wheelhouse.reviewer import Reviewer

        rv = Reviewer(llm.make(args.provider, args.model, tracer, temperature=0.0), tracer)
        with (tracer.dir / "reviews.jsonl").open("a") as f:
            for l in pool:
                if l["id"] in reviews:
                    continue  # reused level already reviewed
                r = rv.review(l)
                reviews[l["id"]] = r
                f.write(json.dumps(r) + "\n")
        print(f"reviewer accepted {sum(r.get('verdict') == 'accept' for r in reviews.values())}/{len(pool)}")
    fresh = pack.Freshness(weight=args.freshness_weight, max_age=args.max_trend_age)
    ages = [pack.trend_age(l, dt.date.today()) for l in pool]
    stale = sum(1 for a in ages if a is not None and a > fresh.max_age)
    chosen = pack.select(pool, targets, reviews, fresh)
    out = config.PACKS_DIR / f"{args.name}.json"
    pack.save(chosen, out, args.name)
    pack.plot(chosen, out.with_suffix(".png"))
    print(f"\npack: {len(chosen)}/{args.size} levels -> {out}  (curve plot: {out.with_suffix('.png')})")
    print(f"mean distance from target curve: {pack.fit_error(chosen)}")
    print(f"freshness: {json.dumps(pack.freshness_summary(chosen))}; left out {stale} levels with trends older than {fresh.max_age} days")
    if pool_bands:
        print(json.dumps(evaluate.report(tracer.path), indent=1))


def cmd_review(args):
    from wheelhouse import llm
    from wheelhouse.reviewer import Reviewer

    levels = load_levels(args.levels)
    tracer = Tracer()
    rv = Reviewer(llm.make(args.provider, args.model, tracer, temperature=0.0), tracer)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a") as f:
        for i, l in enumerate(levels, 1):
            r = rv.review(l)
            f.write(json.dumps(r) + "\n")
            print(f"  {i}/{len(levels)} {l['id']} {r.get('verdict', 'ERROR')} {r.get('overall', '')} {r.get('reason', r.get('error', ''))[:90]}")
    print(f"reviews appended to {out}")


def cmd_rate(args):
    levels = load_levels(args.levels)
    out = Path(args.out)
    done = {r["level_id"] for r in evaluate.load_jsonl(out)}
    todo = [l for l in levels if l["id"] not in done]
    print(f"{len(todo)} levels to rate ({len(done)} already rated). Ctrl+C to stop; progress is saved.\n"
          "Rate as if you were shipping it today. overall 1-5, verdict a(ccept)/r(eject), optional note.\n")
    for l in todo:
        print(show(l))
        try:
            overall = int(input("overall 1-5: ").strip())
            verdict = {"a": "accept", "r": "reject"}[input("accept or reject [a/r]: ").strip().lower()[:1]]
            note = input("note (why?): ").strip()
        except (KeyError, ValueError):
            print("skipped (invalid input)\n")
            continue
        except (KeyboardInterrupt, EOFError):
            print("\nstopped")
            return
        with out.open("a") as f:
            f.write(json.dumps({"level_id": l["id"], "overall": overall, "verdict": verdict, "note": note}) + "\n")
        print()


def cmd_agreement(args):
    res = evaluate.agreement(evaluate.load_jsonl(args.reviews), evaluate.load_jsonl(args.ratings))
    print(json.dumps(res, indent=1))


def cmd_report(args):
    p = Path(args.run)
    print(json.dumps(evaluate.report(p / "trace.jsonl" if p.is_dir() else p), indent=1))


def cmd_show(args):
    for l in load_levels(args.levels)[: args.limit]:
        print(show(l))


def cmd_trends(args):
    from wheelhouse import llm, trends

    if args.file:
        items, source = trends.load_file(Path(args.file)), "file"
    elif args.source == "wikipedia":
        day = dt.date.fromisoformat(args.date) if args.date else None
        items, source = trends.fetch_wikipedia(day), "wikipedia"
    else:
        items, source = trends.fetch_google(args.geo), f"google-{args.geo}"
    print(f"fetched {len(items)} trends from {source}")
    tracer = Tracer()
    model = llm.make(args.provider, args.model, tracer, temperature=0.3)
    res = trends.build_themes(model, items, tracer, args.max)
    path = trends.save(res, source)
    for t in res["themes"]:
        print(f"  [{t['category']:<8}] {t['theme']}  <- {t['trend']}\n             words: {', '.join(t['words'])}")
    print(f"\ndropped by the safety filter: {len(res['dropped_sensitive'])}  |  skipped by the model: {len(res['skipped'])}")
    print(f"saved {path}\nuse it with:  python -m wheelhouse pack --topical")


def cmd_web(args):
    dst = config.ROOT / "web" / "pack.json"
    shutil.copy(args.pack, dst)
    print(f"copied {args.pack} -> {dst}\nnow run:  python -m http.server 8000 -d web   and open http://localhost:8000")


def cmd_playtest(args):
    levels = load_levels(args.pack)
    rows = evaluate.load_playtest([Path(p) for p in args.results])
    print(json.dumps(evaluate.playtest(levels, rows), indent=1))


def cmd_calibrate(args):
    levels = load_levels(args.pack)
    rows = evaluate.load_playtest([Path(p) for p in args.results])
    res = evaluate.calibrate(levels, rows)
    print(json.dumps(res, indent=1))
    if "weights" in res and args.save:
        (config.DATA_DIR / "calibrated_weights.json").write_text(json.dumps(res, indent=1))
        print("saved to data/calibrated_weights.json")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="wheelhouse", description="Agentic level generator for a word-connect game")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def gen_opts(p):
        p.add_argument("--generator", choices=["agent", "baseline"], default="agent")
        p.add_argument("--provider", default=None, help="anthropic, ollama, or dryrun (free, no model; tests the plumbing)")
        p.add_argument("--model", default=None, help="model name (default from WHEELHOUSE_MODEL)")
        p.add_argument("--seed", type=int, default=None)
        p.add_argument("--topical", nargs="?", const="latest", default=None,
                       help="base themes on trending topics (newest data/trends file, or a path)")

    p = sub.add_parser("generate", help="generate levels into runs/<id>/levels.jsonl")
    p.add_argument("--n", type=int, default=5)
    p.add_argument("--band", choices=["easy", "medium", "hard"], default="medium")
    gen_opts(p)
    p.set_defaults(fn=cmd_generate)

    p = sub.add_parser("pack", help="generate a pool and select a difficulty-curved pack")
    p.add_argument("--size", type=int, default=30)
    p.add_argument("--pool-factor", type=int, default=2, help="pool = size x this; 0 with --reuse picks only from earlier levels")
    p.add_argument("--name", default="pack")
    p.add_argument("--review", action="store_true", help="only use levels the reviewer accepts")
    p.add_argument("--reuse", action="store_true", help="also choose from earlier runs' levels not already in another pack")
    p.add_argument("--max-trend-age", type=int, default=7, help="days; older topical levels are never used")
    p.add_argument("--freshness-weight", type=float, default=2.0, help="difficulty points of penalty per day of trend age")
    gen_opts(p)
    p.set_defaults(fn=cmd_pack)

    p = sub.add_parser("review", help="run the reviewer agent over levels")
    p.add_argument("levels")
    p.add_argument("--out", default=str(config.DATA_DIR / "reviews.jsonl"))
    p.add_argument("--provider", default=None, help="anthropic, ollama or dryrun")
    p.add_argument("--model", default=None)
    p.set_defaults(fn=cmd_review)

    p = sub.add_parser("rate", help="rate levels yourself, for the judge-agreement eval")
    p.add_argument("levels")
    p.add_argument("--out", default=str(config.DATA_DIR / "ratings.jsonl"))
    p.set_defaults(fn=cmd_rate)

    p = sub.add_parser("agreement", help="compare reviewer verdicts with your ratings")
    p.add_argument("--reviews", default=str(config.DATA_DIR / "reviews.jsonl"))
    p.add_argument("--ratings", default=str(config.DATA_DIR / "ratings.jsonl"))
    p.set_defaults(fn=cmd_agreement)

    p = sub.add_parser("report", help="summarise a run's trace")
    p.add_argument("run", help="runs/<id> or a trace.jsonl path")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("show", help="print levels as text grids")
    p.add_argument("levels")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(fn=cmd_show)

    p = sub.add_parser("trends", help="fetch trending topics and turn them into level themes")
    p.add_argument("--source", choices=["google", "wikipedia"], default="google")
    p.add_argument("--geo", default="IN", help="country code for Google Trends (IN, US, GB...)")
    p.add_argument("--date", default=None, help="wikipedia only: YYYY-MM-DD (default yesterday)")
    p.add_argument("--file", default=None, help="your own list instead: one 'title | context' per line")
    p.add_argument("--max", type=int, default=8)
    p.add_argument("--provider", default=None)
    p.add_argument("--model", default=None)
    p.set_defaults(fn=cmd_trends)

    p = sub.add_parser("web", help="put a pack into the web game")
    p.add_argument("pack")
    p.set_defaults(fn=cmd_web)

    p = sub.add_parser("playtest", help="does the difficulty score predict real solve times?")
    p.add_argument("pack")
    p.add_argument("results", nargs="+", help="JSON files exported from the web game")
    p.set_defaults(fn=cmd_playtest)

    p = sub.add_parser("calibrate", help="fit difficulty weights to playtest solve times")
    p.add_argument("pack")
    p.add_argument("results", nargs="+")
    p.add_argument("--save", action="store_true")
    p.set_defaults(fn=cmd_calibrate)

    args = ap.parse_args(argv)
    from wheelhouse.llm import LLMError

    try:
        args.fn(args)
    except (FileNotFoundError, LLMError) as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()

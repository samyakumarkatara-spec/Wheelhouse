"""Topical themes from what's trending now.

A model only knows the world up to its training cutoff, so it can't know this
week's films, matches or album drops. This module fetches current trends, removes
anything unsafe for a casual game in code, and asks the model to turn the rest
into game themes, giving it the news headlines so it knows what each trend is.

Sources:
  google     Google Trends daily RSS for a country (default IN). Includes headlines.
  wikipedia  Most-viewed English Wikipedia articles for a day (Wikimedia REST API).
  file       Your own list, one trend per line: "title | optional context".

Grid words stay ordinary dictionary words; a trend only shapes the theme and
which aha words the model proposes. So a level about a cricket final still uses
words like "score" and "pitch", never player names."""
from __future__ import annotations

import datetime as dt
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path

from wheelhouse import config
from wheelhouse.llm import LLM
from wheelhouse.trace import NullTracer, Tracer

USER_AGENT = "wheelhouse-level-generator/0.1 (personal portfolio project)"
TRENDS_DIR = config.DATA_DIR / "trends"

# Categories a theme may come from. Everything else is skipped.
ALLOWED_CATEGORIES = {"film", "tv", "music", "sports", "games", "festival", "tech", "food", "fashion", "culture"}

# Hard filter in code, applied to the trend title and its headlines before the model
# sees anything. A puzzle themed on a tragedy or a political fight reads badly no
# matter how the words are chosen.
SENSITIVE = re.compile(
    r"\b(dies|died|dead|death|deaths|killed|kills|murder\w*|shooting|shootings|shooter|gunman|stab\w*|attack\w*|crash\w*|accident\w*|"
    r"war|wars|missile\w*|bomb\w*|terror\w*|riot\w*|protest\w*|election\w*|vote\w*|poll|polls|minister|"
    r"president|parliament|arrest\w*|police|court|verdict|jail\w*|scam\w*|fraud|rape\w*|assault\w*|"
    r"suicide|overdose|flood\w*|earthquake\w*|cyclone\w*|hurricane\w*|wildfire\w*|outbreak|virus|"
    r"hospital\w*|funeral|tribute|obituary|condolence\w*|stampede|collapse\w*|layoff\w*|lawsuit|nsfw|porn\w*|onlyfans)\b",
    re.I,
)
WIKI_SKIP = re.compile(r"^(Main_Page|Special:|Wikipedia:|File:|Portal:|Help:|Talk:|Template:|Category:|-$)")


@dataclass
class Trend:
    title: str
    source: str
    traffic: str = ""
    headlines: list[str] = field(default_factory=list)

    def text(self) -> str:
        return " ".join([self.title, *self.headlines])


def is_sensitive(t: Trend) -> bool:
    return bool(SENSITIVE.search(t.text()))


# ------------------------------------------------------------------ fetchers
def parse_google_rss(xml_text: str) -> list[Trend]:
    root = ET.fromstring(xml_text)
    ns = {"ht": "https://trends.google.com/trending/rss"}
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        traffic = item.findtext("ht:approx_traffic", default="", namespaces=ns)
        heads = [h.text.strip() for h in item.findall("ht:news_item/ht:news_item_title", ns) if h.text]
        out.append(Trend(title, "google", traffic, heads))
    return out


def fetch_google(geo: str = "IN") -> list[Trend]:
    import httpx

    r = httpx.get("https://trends.google.com/trending/rss", params={"geo": geo},
                  headers={"User-Agent": USER_AGENT}, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return parse_google_rss(r.text)


def parse_wikipedia_top(data: dict, limit: int = 60) -> list[Trend]:
    arts = data.get("items", [{}])[0].get("articles", [])
    out = []
    for a in arts:
        name = a.get("article", "")
        if WIKI_SKIP.match(name):
            continue
        out.append(Trend(name.replace("_", " "), "wikipedia", str(a.get("views", ""))))
        if len(out) >= limit:
            break
    return out


def fetch_wikipedia(day: dt.date | None = None, project: str = "en.wikipedia") -> list[Trend]:
    """Untested against the live API from the build environment; the parser is unit-tested."""
    import httpx

    day = day or (dt.date.today() - dt.timedelta(days=1))
    url = (f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{project}/all-access/"
           f"{day.year}/{day.month:02d}/{day.day:02d}")
    r = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=20)
    r.raise_for_status()
    return parse_wikipedia_top(r.json())


def load_file(path: Path) -> list[Trend]:
    out = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        title, _, ctx = line.partition("|")
        out.append(Trend(title.strip(), "file", headlines=[ctx.strip()] if ctx.strip() else []))
    return out


# --------------------------------------------------------- trends -> themes
def build_themes(llm: LLM, trends: list[Trend], tracer: Tracer | None = None, max_themes: int = 8) -> dict:
    tracer = tracer or NullTracer()
    safe = [t for t in trends if not is_sensitive(t)]
    dropped = [t.title for t in trends if is_sensitive(t)]
    tracer.emit("trends", fetched=len(trends), dropped_sensitive=dropped)
    if not safe:
        return {"themes": [], "dropped_sensitive": dropped, "skipped": []}
    listing = "\n".join(
        f"{i}. {t.title}" + (f"  (traffic {t.traffic})" if t.traffic else "")
        + "".join(f"\n   - headline: {h}" for h in t.headlines[:3])
        for i, t in enumerate(safe, 1)
    )
    user = (config.PROMPTS_DIR / "trend_themes.md").read_text().format(
        trends=listing, max_themes=max_themes, categories=", ".join(sorted(ALLOWED_CATEGORIES)))
    system = (config.PROMPTS_DIR / "generator_system.md").read_text()
    out = llm.chat_json("trend_themes", system, user)

    themes, skipped = [], []
    titles = {t.title.lower(): t for t in safe}
    for item in out.get("themes", []):
        src = str(item.get("trend", "")).strip()
        why_not = None
        if src.lower() not in titles:
            why_not = "not one of the listed trends"
        elif item.get("category") not in ALLOWED_CATEGORIES:
            why_not = f"category {item.get('category')!r} not allowed"
        elif not str(item.get("theme", "")).strip():
            why_not = "empty theme"
        elif SENSITIVE.search(" ".join([str(item.get("theme", "")), str(item.get("hook", ""))])):
            why_not = "theme text is sensitive"
        if why_not:
            skipped.append({"trend": src, "reason": why_not})
            continue
        t = titles[src.lower()]
        words = [w.lower() for w in item.get("words", []) if isinstance(w, str) and w.isalpha()]
        themes.append({"trend": t.title, "source": t.source, "category": item["category"],
                       "theme": item["theme"].strip(), "hook": str(item.get("hook", "")).strip(), "words": words[:12]})
    skipped += [{"trend": s.get("trend", ""), "reason": s.get("reason", "model skipped")} for s in out.get("skipped", [])]
    themes = themes[:max_themes]
    tracer.emit("trend_themes", kept=[t["theme"] for t in themes], skipped=skipped)
    return {"themes": themes, "dropped_sensitive": dropped, "skipped": skipped}


def save(result: dict, source: str, day: dt.date | None = None) -> Path:
    TRENDS_DIR.mkdir(parents=True, exist_ok=True)
    day = day or dt.date.today()
    path = TRENDS_DIR / f"{day.isoformat()}-{source}.json"
    path.write_text(json.dumps({"date": day.isoformat(), "source": source, **result}, indent=1))
    return path


def latest() -> dict | None:
    files = sorted(TRENDS_DIR.glob("*.json")) if TRENDS_DIR.exists() else []
    return json.loads(files[-1].read_text()) if files else None

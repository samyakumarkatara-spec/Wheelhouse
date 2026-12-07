import pytest

from wheelhouse import lexicon, trends
from wheelhouse.generator import AgentGenerator
from wheelhouse.llm import FakeLLM
from wheelhouse.trace import Tracer, read

RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:ht="https://trends.google.com/trending/rss" version="2.0"><channel>
<item><title>efl cup</title><ht:approx_traffic>500+</ht:approx_traffic>
  <ht:news_item><ht:news_item_title>Arsenal reach EFL Cup final after penalty drama</ht:news_item_title></ht:news_item></item>
<item><title>some actor</title><ht:approx_traffic>2000+</ht:approx_traffic>
  <ht:news_item><ht:news_item_title>Actor dies at 81, tributes pour in</ht:news_item_title></ht:news_item></item>
<item><title>new album</title><ht:approx_traffic>200+</ht:approx_traffic></item>
</channel></rss>"""


def test_parse_google_rss():
    ts = trends.parse_google_rss(RSS)
    assert [t.title for t in ts] == ["efl cup", "some actor", "new album"]
    assert ts[0].traffic == "500+" and "penalty" in ts[0].headlines[0]


def test_sensitive_filter_uses_headlines():
    ts = trends.parse_google_rss(RSS)
    assert [trends.is_sensitive(t) for t in ts] == [False, True, False]


def test_parse_wikipedia_skips_meta_pages():
    data = {"items": [{"articles": [{"article": "Main_Page", "views": 9}, {"article": "Special:Search", "views": 8},
                                    {"article": "Squid_Game_(season_3)", "views": 7}]}]}
    assert [t.title for t in trends.parse_wikipedia_top(data)] == ["Squid Game (season 3)"]


def test_load_file(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text("# my list\nIPL auction | teams bid for players\nDiwali\n")
    ts = trends.load_file(f)
    assert ts[0].title == "IPL auction" and ts[0].headlines == ["teams bid for players"] and ts[1].headlines == []


def test_build_themes_validates_model_output(tmp_path):
    tr = Tracer(root=tmp_path)
    reply = {"themes": [
        {"trend": "efl cup", "category": "sports", "theme": "Cup Final Night", "hook": "a cup final", "words": ["goal", "score", "Arsenal1"]},
        {"trend": "invented trend", "category": "music", "theme": "X"},          # not in the list
        {"trend": "new album", "category": "politics", "theme": "Y"},           # category not allowed
    ], "skipped": []}
    llm = FakeLLM(lambda n, u: reply, tr)
    res = trends.build_themes(llm, trends.parse_google_rss(RSS), tr)
    assert [t["theme"] for t in res["themes"]] == ["Cup Final Night"]
    assert res["themes"][0]["words"] == ["goal", "score"]          # non-alphabetic word dropped
    assert res["dropped_sensitive"] == ["some actor"]
    assert {s["reason"] for s in res["skipped"]} >= {"not one of the listed trends", "category 'politics' not allowed"}
    prompt = llm.calls[0][1]
    assert "some actor" not in prompt and "penalty drama" in prompt  # model never sees the sensitive trend


def test_sensitive_theme_text_rejected(tmp_path):
    reply = {"themes": [{"trend": "efl cup", "category": "sports", "theme": "Final Day Crash", "hook": "x"}]}
    res = trends.build_themes(FakeLLM(lambda n, u: reply, Tracer(root=tmp_path)), trends.parse_google_rss(RSS))
    assert res["themes"] == [] and res["skipped"][0]["reason"] == "theme text is sensitive"


def test_topic_fixes_theme_and_reaches_prompt(tmp_path):
    lx = lexicon.load()
    tr = Tracer(root=tmp_path)
    topic = {"trend": "efl cup", "theme": "Cup Final Night", "hook": "a cup final", "words": ["goal", "score"],
             "source": "google", "category": "sports", "date": "2026-12-06"}

    def respond(name, user):
        if name.startswith("propose_seeds"):
            return {"proposals": [{"theme": "something else", "seed": "planet"}]}
        return {"theme": "Model tried to rename", "words": ["planet", "plant", "plane", "leap", "tape", "net"],
                "on_theme": ["planet", "plant", "plane"]}
    llm = FakeLLM(respond, tr)
    lvl = AgentGenerator(llm, lx, tr, seed=1).generate("medium", set(), set(), [], topic=topic)
    assert lvl["theme"] == "Cup Final Night" and lvl["trend"]["trend"] == "efl cup"
    assert "Cup Final Night" in llm.calls[0][1] and "goal, score" in llm.calls[0][1]
    assert any(e.get("topic") == "Cup Final Night" for e in read(tr.path))


def test_sports_and_party_words_are_not_blocked():
    for text in ["Penalty shootout decides the cup", "Album release party", "Three-point shot record"]:
        assert not trends.is_sensitive(trends.Trend(text, "file"))

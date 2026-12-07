import json

import pytest

from wheelhouse import checks, evaluate, lexicon
from wheelhouse.generator import AgentGenerator, BaselineGenerator
from wheelhouse.llm import FakeLLM, LLMError, extract_json
from wheelhouse.reviewer import Reviewer, validate
from wheelhouse.trace import Tracer, read


@pytest.fixture(scope="module")
def lx():
    return lexicon.load()


def scripted(seed_replies, pick_replies):
    """FakeLLM that returns the next scripted reply for each prompt name."""
    seeds, picks = list(seed_replies), list(pick_replies)

    def respond(name, user):
        if name.startswith("propose_seeds"):
            return seeds.pop(0)
        if name.startswith("pick_words"):
            return picks.pop(0)
        raise AssertionError(name)
    return respond


# ------------------------------------------------------------------- llm
def test_extract_json_handles_fences_and_chatter():
    assert extract_json('Sure!\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('blah {"a": {"b": 2}} trailing') == {"a": {"b": 2}}
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_bad_json_gets_one_repair_then_fails(tmp_path):
    replies = iter(["not json", "still not json"])
    llm = FakeLLM(lambda n, u: next(replies), Tracer(root=tmp_path))
    with pytest.raises(LLMError):
        llm.chat_json("x", "sys", "user")
    assert [c[0] for c in llm.calls] == ["x", "x:repair"]


def test_repair_succeeds(tmp_path):
    replies = iter(["oops", '{"ok": true}'])
    llm = FakeLLM(lambda n, u: next(replies), Tracer(root=tmp_path))
    assert llm.chat_json("x", "s", "u") == {"ok": True}


# ------------------------------------------------------------- generator
def test_agent_happy_path_traced(lx, tmp_path):
    tr = Tracer(root=tmp_path)
    llm = FakeLLM(scripted(
        [{"proposals": [{"theme": "space", "seed": "planet", "why": "x"}]}],
        [{"theme": "Flight Deck", "words": ["planet", "plant", "plane", "leap", "tape", "net"],
          "on_theme": ["plane", "leap", "planet", "tape"], "why": "x"}] * 3,
    ), tr)
    lvl = AgentGenerator(llm, lx, tr, seed=1).generate("medium", set(), set(), [])
    # the model renamed the theme after seeing its words
    assert lvl is not None and lvl["theme"] == "Flight Deck" and lvl["suggested_theme"] == "space"
    assert lvl["source"] == "agent"
    assert checks.failures(checks.run_all(lvl, lx)) == []
    ev = read(tr.path)
    assert any(e["type"] == "llm_call" and e["name"] == "pick_words" for e in ev)
    assert any(e["type"] == "level" and e["status"] == "accepted" for e in ev)


def test_agent_rejects_bad_seeds_with_feedback(lx, tmp_path):
    tr = Tracer(root=tmp_path)
    llm = FakeLLM(scripted(
        [{"proposals": [{"theme": "a", "seed": "xqzvwk"}, {"theme": "b", "seed": "cat"}]},
         {"proposals": [{"theme": "space", "seed": "planet"}]}],
        [{"words": ["planet", "plant", "plane", "leap", "tape", "net"]}] * 3,
    ), tr)
    AgentGenerator(llm, lx, tr, seed=1).generate("medium", set(), set(), [])
    second_prompt = [u for n, u in llm.calls if n == "propose_seeds"][1]
    assert "rejected" in second_prompt and "cat" in second_prompt


def test_agent_drops_invented_words_and_feeds_back(lx, tmp_path):
    tr = Tracer(root=tmp_path)
    llm = FakeLLM(scripted(
        [{"proposals": [{"theme": "space", "seed": "planet"}]}],
        [{"words": ["planet", "plantz", "leap"]},  # invented word, too few words
         {"words": ["planet", "plant", "plane", "leap", "tape", "net"]},
         {"words": ["planet", "plant", "plane", "leap", "tape", "net"]}],
    ), tr)
    AgentGenerator(llm, lx, tr, seed=1).generate("medium", set(), set(), [])
    picks = [u for n, u in llm.calls if n == "pick_words"]
    assert "plantz" in picks[1] and "not in the allowed list" in picks[1]
    ev = read(tr.path)
    first = next(e for e in ev if e["type"] == "proposal" and e.get("step") == "pick")
    assert first["off_list"] == ["plantz"] and "plantz" not in first["picks"]


def test_agent_never_ships_failing_level(lx, tmp_path):
    tr = Tracer(root=tmp_path)
    bad = {"words": ["planet", "net"]}  # always too few words
    llm = FakeLLM(scripted([{"proposals": [{"theme": "s", "seed": "planet"}]}] * 4, [bad] * 20), tr)
    assert AgentGenerator(llm, lx, tr, seed=1).generate("medium", set(), set(), []) is None
    assert any(e["type"] == "level" and e["status"] == "gave_up" for e in read(tr.path))


def test_agent_llm_error_is_recorded(lx, tmp_path):
    tr = Tracer(root=tmp_path)

    def boom(name, user):
        raise RuntimeError("network down")
    assert AgentGenerator(FakeLLM(boom, tr), lx, tr).generate("easy", set(), set(), []) is None
    ev = read(tr.path)
    assert any(e["type"] == "llm_call" and not e["ok"] for e in ev)
    assert any(e["type"] == "level" and e["status"] == "error" for e in ev)


def test_baseline_generates_valid_levels(lx, tmp_path):
    g = BaselineGenerator(lx, Tracer(root=tmp_path), seed=0)
    hist, used = set(), set()
    for band in ["easy", "medium", "hard"]:
        lvl = g.generate(band, hist, used)
        assert lvl is not None and lvl["bonus_words"] is not None
        assert len(lvl["letters"]) == {"easy": 5, "medium": 6, "hard": 7}[band]


# --------------------------------------------------------------- reviewer
GOOD_REVIEW = {"scores": {"theme_fit": 4, "aha_word": 5, "word_quality": 4, "variety": 3, "fairness": 4},
               "overall": 4, "verdict": "accept", "reason": "PLANET is a nice find."}


def sample_level(lx):
    return BaselineGenerator(lx, seed=2).generate("medium", set(), set())


def test_validate_review_schema():
    assert validate(GOOD_REVIEW) is None
    assert "theme_fit" in validate({**GOOD_REVIEW, "scores": {**GOOD_REVIEW["scores"], "theme_fit": 7}})
    assert "verdict" in validate({**GOOD_REVIEW, "verdict": "maybe"})
    assert "reason" in validate({**GOOD_REVIEW, "reason": " "})


def test_reviewer_retries_invalid_then_accepts(lx, tmp_path):
    replies = iter([{**GOOD_REVIEW, "overall": "four"}, GOOD_REVIEW])
    rv = Reviewer(FakeLLM(lambda n, u: next(replies), Tracer(root=tmp_path)))
    r = rv.review(sample_level(lx))
    assert r["verdict"] == "accept" and not r["inconsistent"]


def test_reviewer_gives_up_cleanly(lx, tmp_path):
    rv = Reviewer(FakeLLM(lambda n, u: {"verdict": "accept"}, Tracer(root=tmp_path)))
    r = rv.review(sample_level(lx))
    assert "error" in r and "verdict" not in r


def test_reviewer_flags_inconsistent(lx, tmp_path):
    rv = Reviewer(FakeLLM(lambda n, u: {**GOOD_REVIEW, "overall": 1}, Tracer(root=tmp_path)))
    assert rv.review(sample_level(lx))["inconsistent"]


# ------------------------------------------------------------- evaluation
def test_spearman_and_kappa():
    assert evaluate.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert evaluate.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == -1.0
    assert evaluate.cohen_kappa(["a", "r", "a", "r"], ["a", "r", "a", "r"]) == 1.0
    assert evaluate.cohen_kappa(["a", "a", "r", "r"], ["a", "r", "a", "r"]) == 0.0


def test_agreement_counts_costly_mistakes():
    reviews = [{"level_id": "1", "verdict": "accept", "overall": 4, "reason": "x"},
               {"level_id": "2", "verdict": "accept", "overall": 4, "reason": "y"},
               {"level_id": "3", "verdict": "reject", "overall": 2, "reason": "z"}]
    ratings = [{"level_id": "1", "verdict": "accept", "overall": 5},
               {"level_id": "2", "verdict": "reject", "overall": 2, "note": "obscure word"},
               {"level_id": "3", "verdict": "reject", "overall": 1}]
    a = evaluate.agreement(reviews, ratings)
    assert a["verdict_accuracy"] == "2/3" and a["judge_accepted_you_rejected"] == 1
    assert a["disagreements"][0]["your_note"] == "obscure word"


def test_playtest_correlation():
    levels = [{"id": str(i), "difficulty": {"score": i * 10}} for i in range(5)]
    rows = [{"level_id": str(i), "completed": True, "seconds": 10 + i * 5, "hints": i, "player": p}
            for i in range(5) for p in ("a", "b")]
    res = evaluate.playtest(levels, rows)
    assert res["spearman_score_vs_seconds"] == 1.0 and res["players"] == ["a", "b"]


def test_report_from_trace(lx, tmp_path):
    tr = Tracer(root=tmp_path)
    g = BaselineGenerator(lx, tr, seed=0)
    g.generate("easy", set(), set())
    tr.emit("llm_call", name="x", model="claude-sonnet-5-5", ok=True, latency_s=1.0, tokens_in=1000, tokens_out=100)
    r = evaluate.report(tr.path)
    assert r["levels_accepted"] == 1 and r["llm_calls"] == 1
    assert r["est_cost_usd"] == pytest.approx(0.0045)


def test_level_is_json_serialisable(lx):
    json.dumps(sample_level(lx))


def test_low_theme_coverage_is_rejected_with_feedback(lx, tmp_path):
    tr = Tracer(root=tmp_path)
    words = ["planet", "plant", "plane", "leap", "tape", "net"]
    llm = FakeLLM(scripted(
        [{"proposals": [{"theme": "Outer Space", "seed": "planet"}]}],
        [{"theme": "Outer Space", "words": words, "on_theme": ["planet"]},           # 1 of 6: rejected
         {"theme": "Picnic", "words": words, "on_theme": ["plate", "plant", "net", "tape"]},  # 'plate' not picked: ignored
         {"theme": "Picnic", "words": words, "on_theme": ["plant", "net", "tape"]}],  # 3 of 6: passes
    ), tr)
    lvl = AgentGenerator(llm, lx, tr, seed=1).generate("medium", set(), set(), [])
    picks = [u for n, u in llm.calls if n == "pick_words"]
    assert "theme_coverage" in picks[1] and "only 1 of 6" in picks[1]
    assert lvl is not None and lvl["theme"] == "Picnic" and "plate" not in lvl["on_theme"]


def test_reviewer_sees_blank_grid_first(lx):
    from wheelhouse.reviewer import describe
    text = describe(sample_level(lx))
    player_view, answer_key = text.split("Answer key")
    assert "_" in player_view and not any(c.isupper() for c in player_view.split("first sees it")[1].replace("A word", ""))
    assert any(c.isupper() for c in answer_key)

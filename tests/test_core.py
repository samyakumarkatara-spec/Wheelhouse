from collections import Counter

import pytest

from wheelhouse import checks, difficulty, layout, lexicon, pack
from wheelhouse.generator import make_level


@pytest.fixture(scope="module")
def lx():
    return lexicon.load()


def level_from(words, letters):
    return make_level(list(letters), words, theme="t", target_band="medium", source="test")


# ---------------------------------------------------------------- lexicon
def test_solver_only_uses_wheel_letters(lx):
    for w in lx.words_from("planet"):
        assert lexicon.can_spell(w, Counter("planet"))


def test_solver_respects_letter_counts(lx):
    assert "bell" not in lx.words_from("belt")  # only one L on the wheel
    assert "bell" in lx.words_from("bells") or not lx.is_valid("bell")


def test_grid_words_are_core_and_common(lx):
    for w in lx.grid_words_from("planet"):
        assert lx.is_grid_word(w)
    assert "patel" not in lx.grid_words_from("planet")  # surname, blocklisted


def test_blocklist_applied(lx):
    for w in ["kill", "nazi", "paris"]:
        assert not lx.is_valid(w)


# ----------------------------------------------------------------- layout
def test_layout_places_all_and_crosses():
    lay = layout.build(["planet", "plant", "plane", "leap", "tape", "net"])
    assert not lay.unplaced
    assert lay.crossings() >= len(lay.placements) - 1  # connected tree needs n-1 crossings


def test_layout_is_deterministic():
    a = layout.build(["garden", "danger", "range", "dear", "read"], seed=3)
    b = layout.build(["garden", "danger", "range", "dear", "read"], seed=3)
    assert [p.as_dict() for p in a.placements] == [p.as_dict() for p in b.placements]


def test_layout_respects_max_dim():
    lay = layout.build(["planet", "plant", "plane", "panel", "plate", "petal", "leap", "tape"], max_dim=6)
    assert lay.rows <= 6 and lay.cols <= 6


def test_render_has_every_letter():
    lay = layout.build(["wagon", "gown", "own"])
    text = layout.render(lay.placements).replace(" ", "").replace("\n", "").replace("·", "").lower()
    assert sorted(text) == sorted(Counter(layout.Layout(lay.placements).grid.values()).elements())


# ----------------------------------------------------------------- checks
def test_good_level_passes_all(lx):
    lvl = level_from(["planet", "plant", "plane", "leap", "tape", "net"], "planet")
    assert checks.failures(checks.run_all(lvl, lx)) == []


def names(results):
    return {r.name for r in checks.failures(results)}


def test_word_not_from_wheel_fails(lx):
    lvl = level_from(["planet", "plant", "plane", "leap", "stone"], "planet")
    assert "spelled_from_wheel" in names(checks.run_all(lvl, lx))


def test_missing_aha_word_fails(lx):
    lvl = level_from(["plant", "plane", "leap", "tape", "net"], "planet")
    assert "has_aha_word" in names(checks.run_all(lvl, lx))


def test_obscure_word_fails(lx):
    lvl = level_from(["planet", "plant", "plane", "leap", "alp"], "planet")
    res = names(checks.run_all(lvl, lx))
    assert lx.is_grid_word("alp") or "grid_words_are_common" in res


def test_too_few_words_fails(lx):
    lvl = level_from(["planet", "plant", "net"], "planet")
    assert "word_count" in names(checks.run_all(lvl, lx))


def test_accidental_word_detected(lx):
    # two horizontal words stacked directly on top of each other spell junk vertically
    lvl = {"letters": list("planet"), "unplaced": [], "words": [
        {"word": "plan", "row": 0, "col": 0, "dir": "H"},
        {"word": "tape", "row": 1, "col": 0, "dir": "H"},
    ]}
    assert not checks.no_accidental_words(lvl, lx).ok


def test_disconnected_grid_detected(lx):
    lvl = {"letters": list("planet"), "unplaced": [], "words": [
        {"word": "plan", "row": 0, "col": 0, "dir": "H"},
        {"word": "tape", "row": 5, "col": 5, "dir": "H"},
    ]}
    assert not checks.grid_connected(lvl, lx).ok


def test_repeat_detected(lx):
    lvl = level_from(["planet", "plant", "plane", "leap", "tape"], "planet")
    hist = {checks.signature(lvl)}
    assert "not_a_repeat" in names(checks.run_all(lvl, lx, hist))


def test_unplaced_words_fail(lx):
    lvl = level_from(["planet", "plant", "plane", "leap"], "planet")
    lvl["unplaced"] = ["tape"]
    assert "all_words_placed" in names(checks.run_all(lvl, lx))


# ------------------------------------------------------------- difficulty
def test_score_in_range_and_monotone_in_rarity(lx):
    lvl = level_from(["planet", "plant", "plane", "leap", "tape", "net"], "planet")
    f = difficulty.features(lvl, lx)
    s = difficulty.score(f)
    assert 0 <= s <= 100
    harder = dict(f, rarity=f["rarity"] + 1.0)
    assert difficulty.score(harder) > s


def test_crossings_make_it_easier(lx):
    f = {"wheel_size": 6, "grid_words": 6, "mean_len": 4.5, "rarity": 1.5, "rarest": 2, "decoys": 10, "crossing_ratio": 0.1}
    assert difficulty.score(dict(f, crossing_ratio=0.45)) < difficulty.score(f)


def test_bands():
    assert difficulty.band(10) == "easy" and difficulty.band(50) == "medium" and difficulty.band(80) == "hard"


# ------------------------------------------------------------------- pack
def test_curve_rises_with_breathers():
    c = pack.target_curve(20)
    assert c[0] < c[-1]
    assert c[4] < c[3] and c[9] < c[8]  # every 5th level dips


def test_select_hits_targets_and_skips_rejected():
    pool = [{"id": str(i), "theme": f"t{i}", "difficulty": {"score": float(i * 5)}} for i in range(21)]
    targets = [10, 50, 90]
    reviews = {str(i): {"verdict": "accept"} for i in range(21)}
    reviews["10"] = {"verdict": "reject"}
    got = pack.select(pool, targets, reviews)
    assert [g["id"] for g in got][0] == "2"
    assert "10" not in [g["id"] for g in got]


def test_select_avoids_same_theme_twice():
    pool = [{"id": "a", "theme": "food", "difficulty": {"score": 20}},
            {"id": "b", "theme": "food", "difficulty": {"score": 21}},
            {"id": "c", "theme": "sea", "difficulty": {"score": 30}}]
    got = pack.select(pool, [20, 21])
    assert got[0]["theme"] != got[1]["theme"]


def test_select_does_not_stall_when_themes_repeat():
    pool = [{"id": str(i), "theme": "same", "difficulty": {"score": 10.0 * i}} for i in range(5)]
    assert len(pack.select(pool, [0, 10, 20, 30])) == 4


# -------------------------------------------------------------- freshness
import datetime as dt  # noqa: E402

TODAY = dt.date(2026, 12, 6)


def lvl(id_, score, days_old=None, theme=None):
    l = {"id": id_, "theme": theme or id_, "difficulty": {"score": score}}
    if days_old is not None:
        l["trend"] = {"trend": "x", "date": (TODAY - dt.timedelta(days=days_old)).isoformat()}
    return l


def test_fresher_trend_wins_at_similar_difficulty():
    pool = [lvl("old", 50, days_old=5), lvl("new", 51, days_old=0)]
    got = pack.select(pool, [50], fresh=pack.Freshness(today=TODAY))
    assert got[0]["id"] == "new" and got[0]["trend_age_days"] == 0


def test_stale_trends_excluded():
    pool = [lvl("stale", 50, days_old=10), lvl("evergreen", 70)]
    got = pack.select(pool, [50], fresh=pack.Freshness(today=TODAY, max_age=7))
    assert [g["id"] for g in got] == ["evergreen"]


def test_fresh_trend_beats_evergreen_but_stale_one_does_not():
    f = pack.Freshness(today=TODAY, weight=2.0, evergreen_age=4)
    assert pack.select([lvl("ever", 50), lvl("fresh", 52, days_old=1)], [50], fresh=f)[0]["id"] == "fresh"
    assert pack.select([lvl("ever", 50), lvl("week", 50, days_old=6)], [50], fresh=f)[0]["id"] == "ever"


def test_difficulty_still_matters_more_than_a_day():
    f = pack.Freshness(today=TODAY, weight=2.0)
    got = pack.select([lvl("close", 50, days_old=2), lvl("far", 80, days_old=0)], [50], fresh=f)
    assert got[0]["id"] == "close"


def test_freshness_summary():
    levels = [{"trend_age_days": 1}, {"trend_age_days": 3}, {"trend_age_days": None}]
    s = pack.freshness_summary(levels)
    assert s == {"topical_levels": "2/3", "mean_trend_age_days": 2.0, "oldest_trend_days": 3}

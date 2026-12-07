"""Build data/words.tsv: the word list every check and the solver use.

A word is kept when it is 3-8 lowercase letters, appears as a lowercase entry
in Webster's 2nd (or is a regular inflection of one: -s, -es, -ed, -ing, -er),
is in wordfreq's top 80k English words, and is not on the blocklist.
Each row stores the word, its Zipf frequency (higher = more common) and a
"core" flag: 1 when the word (or its stem) is also in GCIDE, a second
dictionary. Grid answers must be core words, which filters surnames and
oddities that slip into one list but not both.

Run once: python scripts/build_lexicon.py
"""
from __future__ import annotations

import pathlib

from better_profanity import profanity
from english_words import get_english_words_set
from wordfreq import top_n_list, zipf_frequency

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "words.tsv"
BLOCK = ROOT / "data" / "blocklist.txt"


def stems(w: str) -> list[str]:
    out = []
    if w.endswith("ies"):
        out.append(w[:-3] + "y")
    if w.endswith("es"):
        out.append(w[:-2])
    if w.endswith("s"):
        out.append(w[:-1])
    if w.endswith("ed"):
        out += [w[:-2], w[:-1]]
        if len(w) > 4 and w[-3] == w[-4]:
            out.append(w[:-3])
    if w.endswith("ing"):
        out += [w[:-3], w[:-3] + "e"]
        if len(w) > 5 and w[-4] == w[-5]:
            out.append(w[:-4])
    if w.endswith("er"):
        out += [w[:-2], w[:-1]]
    return out


def main() -> None:
    lower = get_english_words_set(["web2"], lower=False, alpha=True)
    lower = {w for w in lower if w.islower()}
    # GCIDE capitalises every headword, so compare lowercased
    gcide = get_english_words_set(["gcide"], lower=True, alpha=True)
    blocked = {l.strip() for l in BLOCK.read_text().splitlines() if l.strip() and not l.startswith("#")}
    profanity.load_censor_words()
    rows = []
    for w in top_n_list("en", 80000):
        if not (w.isalpha() and w.isascii() and w.islower() and 3 <= len(w) <= 8):
            continue
        if w in blocked or profanity.contains_profanity(w):
            continue
        if w in lower or any(s in lower for s in stems(w)):
            core = int(w in gcide or any(s in gcide for s in stems(w)))
            rows.append((w, zipf_frequency(w, "en"), core))
    rows.sort()
    OUT.write_text("".join(f"{w}\t{z:.2f}\t{c}\n" for w, z, c in rows))
    print(f"wrote {len(rows)} words to {OUT}")


if __name__ == "__main__":
    main()

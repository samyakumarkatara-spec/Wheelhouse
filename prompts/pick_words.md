Theme: {theme}
Aha word (must be included): {seed}
Target difficulty: {band}
Wheel letters: {letters}

These are ALL the words the wheel can make that are allowed in the grid.
Pick only from this list; any other word will be rejected.
Commonness: A = very common, B = common, C = less common.
{candidates}

Pick {min_words}-{max_words} grid words, including the aha word.
Guidance for a {band} level: {band_guidance}
Prefer words that fit the theme, and avoid near-duplicates (plural of another pick, or the same word with -s/-ed).
{theme_rule}
At least half of your picked words must genuinely fit the final theme, and you must list
exactly which ones in "on_theme". Be strict: a word only counts if a player would connect it
to the theme without being told.
{feedback}
Reply as JSON:
{{"theme": "final theme title", "words": ["..."], "on_theme": ["picked words that fit the final theme"], "why": "one or two sentences"}}

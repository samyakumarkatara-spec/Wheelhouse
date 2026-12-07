These are things people are searching for or reading about right now. You may not
know some of them; the headlines tell you what each one is about.

{trends}

Turn up to {max_themes} of them into themes for a casual word-puzzle level.

Keep a trend only if it is light, fun pop culture: a film, show, album, tour, match,
tournament, game release, festival, food trend, fashion moment or gadget launch.
Skip anything about a tragedy, crime, politics, health scares, legal fights, or a
person's private life, and anything you can't understand from the headlines.

For each kept trend:
- "theme": a short, friendly level title (2-5 words) that nods to the trend.
  It may name the event, but the level must still make sense to someone who
  doesn't follow it. Example: a cricket final -> "Final Over Nerves".
- "hook": one line saying what the trend is.
- "words": 6-12 everyday English words linked to the theme, lowercase, no names
  or brands (for a cricket final: pitch, score, catch, toss, crowd, trophy).
- "category": one of {categories}.

Reply as JSON:
{{"themes": [{{"trend": "exact trend title from the list", "category": "...", "theme": "...", "hook": "...", "words": ["..."]}}],
 "skipped": [{{"trend": "...", "reason": "..."}}]}}

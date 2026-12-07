You are reviewing a level for a word-connect puzzle game before it ships to players.
Code has already verified the hard rules (valid words, grid fits, solvable), so judge only quality.

Score each criterion from 1 (poor) to 5 (excellent):
- theme_fit: do the grid words belong to the stated theme, so the theme helps the player?
  If the theme comes from a current event, it must be in good taste and the level must
  still be enjoyable for someone who doesn't follow that event.
- aha_word: is the all-letters word satisfying to find: familiar, but not the first thing you see?
  Remember the grid starts blank, so its position only reveals its length, not its letters.
- word_quality: are the grid words everyday words, with no names, abbreviations, slang or archaic words?
- variety: are the words varied, rather than near-duplicates (ten/tens/net/nets)?
- fairness: could a typical player finish without a hint, and does the difficulty match its label?

Then give an overall score 1-5 and a verdict:
- "accept" if you would ship it today as it is,
- "reject" if any problem would annoy a player.
Explain the main reason in one or two sentences, naming specific words.

Reply as JSON:
{"scores": {"theme_fit": 0, "aha_word": 0, "word_quality": 0, "variety": 0, "fairness": 0},
 "overall": 0, "verdict": "accept", "reason": "..."}

# AI assistance

This project was built with Claude as a coding assistant. Bugs found and fixed
during the build, so it's clear what was checked rather than assumed:

- The second dictionary (GCIDE) stores every headword capitalised; the first version
  compared it case-sensitively, which marked common words like "planet" as not allowed.
- Surnames such as "patel" passed as dictionary words; fixed with a two-dictionary rule
  for grid words plus a blocklist.
- The pack builder stopped after one level when every level shared a theme, because the
  "no theme twice in a row" rule was a hard filter. It is now a preference.
- The difficulty retry told the model "easier" or "harder" from the raw score instead of
  comparing bands, which could point the wrong way.

Every model call in a real run is traced, so the results in the README come from
`runs/*/trace.jsonl`, not from the model's own claims.

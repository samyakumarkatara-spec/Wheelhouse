"""Structured run traces: one JSON object per line in runs/<run_id>/trace.jsonl.

Event types:
  llm_call   - provider, model, prompt name, latency, tokens, ok/error
  proposal   - a theme/seed or word pick, with what code accepted or rejected
  checks     - every check result for one candidate level
  level      - a finished level (accepted or given up), with attempts
  review     - a reviewer verdict
`wheelhouse report` reads these files."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from wheelhouse import config


class Tracer:
    def __init__(self, run_id: str | None = None, root: Path | None = None):
        self.run_id = run_id or time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        self.dir = (root or config.RUNS_DIR) / self.run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "trace.jsonl"
        self.context: dict = {}

    def emit(self, type_: str, **data) -> None:
        rec = {"ts": round(time.time(), 3), "run_id": self.run_id, "type": type_, **self.context, **data}
        with self.path.open("a") as f:
            f.write(json.dumps(rec, default=str) + "\n")


class NullTracer(Tracer):
    def __init__(self):
        self.run_id = "none"
        self.context = {}

    def emit(self, type_: str, **data) -> None:
        pass


def read(path: Path) -> list[dict]:
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]

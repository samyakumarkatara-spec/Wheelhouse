"""Tunable settings in one place. Every rule a level must meet is defined here
so the checks, the generator prompt and the README all quote the same numbers."""
from __future__ import annotations

import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
PROMPTS_DIR = ROOT / "prompts"
RUNS_DIR = ROOT / "runs"
PACKS_DIR = ROOT / "packs"

# --- word rules -----------------------------------------------------------
MIN_WORD_LEN = 3
MIN_ZIPF_VALID = 2.5     # a word counts as "real" (accepted if the player finds it)
MIN_ZIPF_GRID = 3.0      # a word may be a grid answer (no obscure filler in the grid)
MIN_ZIPF_SEED = 3.3      # the all-letters "aha" word must be familiar

# --- level rules ----------------------------------------------------------
WHEEL_SIZES = (5, 6, 7)  # number of letters on the wheel
MIN_GRID_WORDS = 4
MAX_GRID_WORDS = 9
MAX_GRID_DIM = 10        # rows and columns, so it fits a phone screen
MIN_ON_THEME_SHARE = 0.5 # at least this share of grid words must fit the theme

# --- agent loop -------------------------------------------------------------
MAX_SEED_ATTEMPTS = 4    # theme/seed proposals per level
MAX_PICK_ATTEMPTS = 3    # word-pick retries per seed, with check feedback

# --- model ----------------------------------------------------------------
PROVIDER = os.environ.get("WHEELHOUSE_PROVIDER", "anthropic")   # anthropic | ollama
MODEL = os.environ.get("WHEELHOUSE_MODEL", "claude-opus-5-5")
ANTHROPIC_VERSION = os.environ.get("ANTHROPIC_VERSION", "2026-10-21")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
LLM_TIMEOUT_S = 120

# USD per million tokens (input, output), used only for the cost report.
# Update these if your model's pricing differs.
PRICES = {
    "claude-sonnet-5-5": (3.0, 15.0),
    "claude-haiku-5-5": (1.0, 5.0),
    "claude-opus-5-5": (0.0, 0.0),  # fill in from the pricing page
}

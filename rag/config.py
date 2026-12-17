"""Settings for every step. Defaults live here; override them in .env or the shell,
e.g. `DB_PATH=/tmp/test.db make db`."""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")  # shell variables take precedence over .env


def _path(name: str, default: str) -> Path:
    """A path setting: absolute, or relative to the repo root."""
    return (ROOT / os.environ.get(name, default)).resolve()


DB_PATH = _path("DB_PATH", "data/rag.db")
OUTPUT_DIR = _path("OUTPUT_DIR", "output")  # raw scraper output, read by clean
INGEST_DIR = _path("INGEST_DIR", "output-to-ingest")  # cleaned output, read by ingest

# Ingest: a module opening (whole lines) shared by at least this many modules is treated
# as a prompt and stripped from the answer.
PROMPT_MIN_SHARED = int(os.environ.get("PROMPT_MIN_SHARED", "5"))

EMBED_MODEL = os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
EMBED_DIM = int(os.environ.get("EMBED_DIM", "384"))  # must match EMBED_MODEL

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

# Hugging Face model cache, shared by every run. "~" is expanded here because the HF libraries
# read this variable as-is.
if "HF_HOME" in os.environ:
    os.environ["HF_HOME"] = str(Path(os.environ["HF_HOME"]).expanduser())

# Embedding model (see rag/embedder.py for per-model settings such as query prefixes).
EMBED_MODEL = os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
EMBED_DIM = int(os.environ.get("EMBED_DIM", "384"))  # must match EMBED_MODEL; checked when it loads
EMBED_DEVICE = os.environ.get("EMBED_DEVICE", "auto")  # auto = mps (Apple GPU) if available, else cpu
EMBED_BATCH_SIZE = int(os.environ.get("EMBED_BATCH_SIZE", "32"))

# Chunking: answers longer than the model's token limit are split into overlapping pieces.
# 0 = use the model's own limit (minus any document prefix).
CHUNK_MAX_TOKENS = int(os.environ.get("CHUNK_MAX_TOKENS", "0"))
CHUNK_OVERLAP_TOKENS = int(os.environ.get("CHUNK_OVERLAP_TOKENS", "64"))

# Search: how many chunks `make search` returns.
SEARCH_TOP_K = int(os.environ.get("SEARCH_TOP_K", "8"))
# Hybrid/vector search return nothing if the closest chunk's cosine similarity is below this.
# Tuned for bge-small on FYA 2025 (relevant queries >= 0.75, off-topic <= 0.59); recheck if the
# model changes. 0 turns the check off.
MIN_SIMILARITY = float(os.environ.get("MIN_SIMILARITY", "0.65"))

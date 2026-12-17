"""SQLite database: connection (with sqlite-vec loaded) and schema.

    python -m rag.db init     # create data/rag.db and its tables (safe to re-run)
    python -m rag.db stats    # row counts and settings
    python -m rag.db reset    # delete the database file
"""

import argparse
import sqlite3
import sys
from pathlib import Path

import sqlite_vec

from rag import config
from rag.program_types import PROGRAM_TYPES

# Bump when rag/schema.sql changes. There are no migrations: the database is rebuilt from
# output-to-ingest/ (make reset-db && make db && make ingest), see docs/schema.md.
SCHEMA_VERSION = 2

# Plain tables, plus the FTS5 index kept in sync with `chunks` by triggers (see docs/schema.md).
# The vec0 table is created in init() because its size depends on EMBED_DIM.
SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def connect(path=None) -> sqlite3.Connection:
    """Open the database with sqlite-vec loaded and foreign keys on."""
    path = path or config.DB_PATH
    db = sqlite3.connect(path)
    db.enable_load_extension(True)
    sqlite_vec.load(db)
    db.enable_load_extension(False)
    db.execute("PRAGMA foreign_keys = ON")
    db.row_factory = sqlite3.Row
    return db


def _check_version(db: sqlite3.Connection) -> None:
    """Refuse to touch a database built with another schema version."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone():
        return
    row = db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if row and int(row[0]) != SCHEMA_VERSION:
        sys.exit(
            f"{config.DB_PATH} uses schema version {row[0]}, but the code expects {SCHEMA_VERSION}.\n"
            f"Rebuild it: make reset-db && make db && make ingest"
        )


def _load_program_types(db: sqlite3.Connection) -> None:
    """Insert or update program_types and prompts from rag/program_types.py."""
    for t in PROGRAM_TYPES:
        db.execute(
            "INSERT INTO program_types(type_slug, name) VALUES (?, ?) "
            "ON CONFLICT(type_slug) DO UPDATE SET name = excluded.name",
            (t.slug, t.name),
        )
        db.executemany(
            "INSERT INTO prompts(program_type, number, section, text) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(program_type, number) DO UPDATE SET section = excluded.section, text = excluded.text",
            [(t.slug, q.number, q.section, q.text) for q in t.questions],
        )


def init() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    existed = config.DB_PATH.exists()
    db = connect()
    _check_version(db)
    with db:
        db.executescript(SCHEMA_FILE.read_text())
        _load_program_types(db)
        # Vectors: one row per chunk, same id as chunks.chunk_id. Cosine distance suits
        # sentence-transformers embeddings. Not tied to `chunks` by triggers: `embed` fills it.
        db.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS chunk_vec USING vec0("
            f"chunk_id INTEGER PRIMARY KEY, embedding float[{config.EMBED_DIM}] distance_metric=cosine)"
        )
        stored = dict(db.execute("SELECT key, value FROM meta").fetchall())
        if "embed_dim" in stored and int(stored["embed_dim"]) != config.EMBED_DIM:
            sys.exit(
                f"{config.DB_PATH} was created for {stored['embed_dim']}-d vectors "
                f"({stored.get('embed_model')}), but EMBED_DIM is {config.EMBED_DIM}.\n"
                f"Run `make reset-db` and `make db` to start over with the new model."
            )
        db.executemany(
            "INSERT OR IGNORE INTO meta(key, value) VALUES (?, ?)",
            [
                ("schema_version", str(SCHEMA_VERSION)),
                ("embed_model", config.EMBED_MODEL),
                ("embed_dim", str(config.EMBED_DIM)),
            ],
        )
    db.close()
    print(f"{'Checked' if existed else 'Created'} {config.DB_PATH}")


def stats() -> None:
    if not config.DB_PATH.exists():
        sys.exit(f"No database at {config.DB_PATH}. Run `make db` first.")
    db = connect()
    print(f"{config.DB_PATH} ({config.DB_PATH.stat().st_size / 1024:.0f} KB)")
    for key, value in db.execute("SELECT key, value FROM meta ORDER BY key"):
        print(f"  {key:<16} {value}")
    for table in ("program_types", "prompts", "programs", "portfolios", "modules", "chunks", "chunk_vec"):
        count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        print(f"  {table:<16} {count} rows")
    db.close()


def reset() -> None:
    removed = False
    for suffix in ("", "-wal", "-shm", "-journal"):
        f = config.DB_PATH.with_name(config.DB_PATH.name + suffix)
        if f.exists():
            f.unlink()
            removed = True
    print(f"Deleted {config.DB_PATH}" if removed else f"Nothing to delete at {config.DB_PATH}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m rag.db", description=__doc__.split("\n")[0])
    parser.add_argument("command", choices=["init", "stats", "reset"])
    args = parser.parse_args()
    {"init": init, "stats": stats, "reset": reset}[args.command]()


if __name__ == "__main__":
    main()

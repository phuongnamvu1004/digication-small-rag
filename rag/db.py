"""SQLite database: connection (with sqlite-vec loaded) and schema.

    python -m rag.db init     # create data/rag.db and its tables (safe to re-run)
    python -m rag.db stats    # row counts and settings
    python -m rag.db reset    # delete the database file
"""

import argparse
import sqlite3
import sys

import sqlite_vec

from rag import config

SCHEMA_VERSION = 1

# Plain tables, plus the FTS5 index kept in sync with `chunks` by triggers.
# The vec0 table is created separately because its size depends on EMBED_DIM.
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- One row per scraped program (one scraper output folder).
CREATE TABLE IF NOT EXISTS programs (
    program_slug TEXT PRIMARY KEY,
    program_id   TEXT,
    name         TEXT,
    scraped_at   TEXT
);

-- One row per student portfolio. A submission (and a submitter) can have several portfolios.
CREATE TABLE IF NOT EXISTS portfolios (
    portfolio_id  INTEGER PRIMARY KEY,
    submission_id INTEGER NOT NULL,
    submitter_id  TEXT,           -- the student; links all of one student's portfolios
    submitted_at  TEXT,           -- ISO timestamp
    program_slug  TEXT NOT NULL REFERENCES programs(program_slug) ON DELETE CASCADE,
    title         TEXT,
    full_url      TEXT
);
CREATE INDEX IF NOT EXISTS portfolios_program ON portfolios(program_slug);
CREATE INDEX IF NOT EXISTS portfolios_submitter ON portfolios(submitter_id);

-- Shared question text that many modules start with (detected by ingest), e.g.
-- "What are some academic skills you want to develop further this semester, and why?"
CREATE TABLE IF NOT EXISTS prompts (
    prompt_id INTEGER PRIMARY KEY,
    text      TEXT NOT NULL UNIQUE
);

-- One row per chunk of a student's answer. A module is one chunk unless the answer is too
-- long for the embedder. `text` is the answer only (the prompt is stripped off), because
-- that is what gets embedded and keyword-indexed. Original module text = prompt + answer.
-- Modules that contain only a prompt (unanswered) get no chunk.
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id     INTEGER PRIMARY KEY,
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(portfolio_id) ON DELETE CASCADE,
    prompt_id    INTEGER REFERENCES prompts(prompt_id),  -- NULL: module has no shared prompt
    page         TEXT,
    module_id    TEXT NOT NULL,
    chunk_index  INTEGER NOT NULL DEFAULT 0,
    text         TEXT NOT NULL,
    text_hash    TEXT NOT NULL,  -- lets ingest/embed skip unchanged text
    UNIQUE (portfolio_id, module_id, chunk_index)
);
CREATE INDEX IF NOT EXISTS chunks_prompt ON chunks(prompt_id);

-- Keyword index over chunks.text (BM25). "External content" = it stores no copy of the text.
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    content = 'chunks',
    content_rowid = 'chunk_id',
    tokenize = 'porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.chunk_id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.chunk_id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE OF text ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.chunk_id, old.text);
    INSERT INTO chunks_fts(rowid, text) VALUES (new.chunk_id, new.text);
END;
"""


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


def init() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    existed = config.DB_PATH.exists()
    db = connect()
    with db:
        db.executescript(SCHEMA)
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
    for table in ("programs", "portfolios", "prompts", "chunks", "chunk_vec"):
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

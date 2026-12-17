-- Schema for data/rag.db (schema_version 2). Loaded by rag/db.py on `make db`; every statement
-- is IF NOT EXISTS, so re-running is safe. Explained in docs/schema.md.
--
-- Not in this file:
--   * the sqlite-vec table `chunk_vec`, because its vector size depends on EMBED_DIM.
--     rag/db.py creates it as:
--       CREATE VIRTUAL TABLE chunk_vec USING vec0(
--           chunk_id INTEGER PRIMARY KEY, embedding float[<EMBED_DIM>] distance_metric=cosine)
--   * the rows of `program_types` and `prompts`, which rag/db.py loads from rag/program_types.py.

-- Settings the database was built with: schema_version, embed_model, embed_dim.
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Kinds of program, each with a fixed question list (from rag/program_types.py).
CREATE TABLE IF NOT EXISTS program_types (
    type_slug TEXT PRIMARY KEY,  -- 'fya', 'microinternship'
    name      TEXT NOT NULL
);

-- The questions of each program type, in order (canonical wording; the other wordings used
-- for matching live in rag/program_types.py).
CREATE TABLE IF NOT EXISTS prompts (
    prompt_id    INTEGER PRIMARY KEY,
    program_type TEXT NOT NULL REFERENCES program_types(type_slug),
    number       INTEGER NOT NULL,  -- position in the question list, from 1
    section      TEXT,              -- e.g. 'About Me', 'Term Objective'
    text         TEXT NOT NULL,
    UNIQUE (program_type, number)
);

-- One row per scraped program (one cleaned.json).
CREATE TABLE IF NOT EXISTS programs (
    program_slug TEXT PRIMARY KEY,
    program_id   TEXT,
    name         TEXT,
    program_type TEXT NOT NULL REFERENCES program_types(type_slug),
    scraped_at   TEXT
);

-- One row per submission: its latest portfolio (the cleaner drops older ones).
CREATE TABLE IF NOT EXISTS portfolios (
    portfolio_id  INTEGER PRIMARY KEY,
    submission_id INTEGER NOT NULL UNIQUE,
    submitter_id  TEXT,           -- the student
    submitted_at  TEXT,           -- ISO timestamp
    program_slug  TEXT NOT NULL REFERENCES programs(program_slug) ON DELETE CASCADE,
    title         TEXT,
    full_url      TEXT
);
CREATE INDEX IF NOT EXISTS portfolios_program ON portfolios(program_slug);

-- Every module of a portfolio, as decided by the cleaner (docs/cleaned-format.md): which
-- question it answers, how that was decided, and whether it's an answer at all.
CREATE TABLE IF NOT EXISTS modules (
    module_id    TEXT PRIMARY KEY,
    portfolio_id INTEGER NOT NULL REFERENCES portfolios(portfolio_id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,  -- order in the portfolio, from 1
    page         TEXT,
    raw_text     TEXT NOT NULL,     -- as scraped, question included
    prompt_id    INTEGER REFERENCES prompts(prompt_id),  -- NULL: unassigned or skipped
    answer       TEXT,              -- question stripped; NULL unless status = 'answered'
    match        TEXT CHECK (match IN ('text', 'position', 'none')),  -- NULL when skipped
    status       TEXT NOT NULL CHECK (status IN ('answered', 'empty', 'skipped')),
    note         TEXT,
    UNIQUE (portfolio_id, position)
);
CREATE INDEX IF NOT EXISTS modules_prompt ON modules(prompt_id);

-- The pieces of answers that get searched. An answer is one chunk unless it's too long for the
-- embedder. Only modules with status = 'answered' get chunks.
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id    INTEGER PRIMARY KEY,
    module_id   TEXT NOT NULL REFERENCES modules(module_id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    text        TEXT NOT NULL,
    text_hash   TEXT NOT NULL,  -- lets embed skip unchanged text
    UNIQUE (module_id, chunk_index)
);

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

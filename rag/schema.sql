-- Schema for data/rag.db (schema_version 1). Loaded by rag/db.py on `make db`; every statement
-- is IF NOT EXISTS, so re-running is safe. Explained in docs/schema.md.
--
-- Not in this file: the sqlite-vec table `chunk_vec`, because its vector size depends on the
-- EMBED_DIM setting. rag/db.py creates it as:
--   CREATE VIRTUAL TABLE chunk_vec USING vec0(
--       chunk_id INTEGER PRIMARY KEY, embedding float[<EMBED_DIM>] distance_metric=cosine)

-- Settings the database was built with: schema_version, embed_model, embed_dim.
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

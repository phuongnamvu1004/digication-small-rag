# Database schema

Status: schema_version 2, as of 2026-12-17. The SQL is in [`rag/schema.sql`](../rag/schema.sql), which `make db` loads; this doc explains it.

One SQLite file, `data/rag.db` (gitignored: it holds student text). It is a **rebuildable copy** of `output-to-ingest/*/cleaned.json` ([cleaned-format.md](cleaned-format.md)): nothing is entered into it by hand, so it can always be deleted and rebuilt.

```mermaid
erDiagram
    program_types ||--o{ prompts : "type_slug"
    program_types ||--o{ programs : "type_slug"
    programs ||--o{ portfolios : "program_slug"
    portfolios ||--o{ modules : "portfolio_id"
    prompts |o--o{ modules : "prompt_id (nullable)"
    modules ||--o{ chunks : "module_id (answered only)"
    chunks ||--|| chunks_fts : "chunk_id = rowid (triggers)"
    chunks ||--o| chunk_vec : "chunk_id (filled by embed)"

    program_types {
        TEXT type_slug PK
        TEXT name
    }
    prompts {
        INTEGER prompt_id PK
        TEXT program_type FK
        INTEGER number
        TEXT section
        TEXT text
    }
    programs {
        TEXT program_slug PK
        TEXT program_id
        TEXT name
        TEXT program_type FK
        TEXT scraped_at
    }
    portfolios {
        INTEGER portfolio_id PK
        INTEGER submission_id UK
        TEXT submitter_id
        TEXT submitted_at
        TEXT program_slug FK
        TEXT title
        TEXT full_url
    }
    modules {
        TEXT module_id PK
        INTEGER portfolio_id FK
        INTEGER position
        TEXT page
        TEXT raw_text
        INTEGER prompt_id FK
        TEXT answer
        TEXT match
        TEXT status
        TEXT note
    }
    chunks {
        INTEGER chunk_id PK
        TEXT module_id FK
        INTEGER chunk_index
        TEXT text
        TEXT text_hash
    }
```

## Tables

### `program_types` and `prompts`: the fixed question lists

Loaded by `make db` from [`rag/program_types.py`](../rag/program_types.py), not by ingest. Re-running `make db` updates them, so editing a question there and running `make db` is enough.

| `program_types` | |
|---|---|
| `type_slug` | Primary key: `fya`, `microinternship` |
| `name` | Display name |

| `prompts` | |
|---|---|
| `prompt_id` | Primary key |
| `program_type` | → `program_types` |
| `number` | Position in the question list, from 1. Unique per type. Matches `question` in `cleaned.json`. |
| `section` | e.g. About Me, Term Objective |
| `text` | Canonical wording. The other wordings, used only for cleaning, stay in `program_types.py`. |

### `programs`: one row per program (one `cleaned.json`)

| Column | Notes |
|---|---|
| `program_slug` | Primary key, e.g. `first-year-advising-portfolio-summer-2025` |
| `program_id`, `name`, `scraped_at` | From the scrape |
| `program_type` | → `program_types` |

### `portfolios`: one row per submission

| Column | Notes |
|---|---|
| `portfolio_id` | Primary key |
| `submission_id` | **Unique**: only the latest portfolio per submission is kept |
| `submitter_id`, `submitted_at` | The student, and when they submitted |
| `program_slug` | → `programs` |
| `title`, `full_url` | Used in citations |

### `modules`: every module, with the cleaner's decision

All modules are stored, skipped ones included, so every decision can be inspected (e.g. in PyCharm: `WHERE match = 'none'` or `WHERE status = 'skipped'`).

| Column | Notes |
|---|---|
| `module_id` | Primary key (Digication's module ID) |
| `portfolio_id` | → `portfolios`. Unique together with `position`. |
| `position` | Order in the portfolio, from 1 |
| `page` | Portfolio page path. Contains the student's name. |
| `raw_text` | As scraped, question included |
| `prompt_id` | → `prompts`; NULL when unassigned or skipped |
| `answer` | Question stripped; NULL unless `status = 'answered'` |
| `match` | `text`, `position`, `none`; NULL when skipped |
| `status` | `answered`, `empty`, `skipped` (enforced by a CHECK) |
| `note` | The cleaner's reason, e.g. `academic planning`, `out of order` |

### `chunks`: what gets searched

| Column | Notes |
|---|---|
| `chunk_id` | Primary key; also the row id in `chunks_fts` and `chunk_vec` |
| `module_id` | → `modules`. Only `answered` modules get chunks. |
| `chunk_index` | 0 unless an answer is split for the embedder |
| `text` | The answer, or a piece of it |
| `text_hash` | So embed can skip unchanged text |

### `meta`

`schema_version` (2), `embed_model`, `embed_dim`. `make db` refuses a database with another schema version or vector size.

## Search indexes

| Index | Kind | Kept in sync by |
|---|---|---|
| `chunks_fts` | FTS5 keyword index over `chunks.text`, BM25 ranking, `porter unicode61` tokenizer | Triggers on `chunks` (insert, delete, update of `text`) |
| `chunk_vec` | sqlite-vec `vec0`: `chunk_id` → `embedding float[EMBED_DIM]`, cosine distance. Created by `rag/db.py`, since its size depends on `EMBED_DIM`. | **Nothing automatic**: whatever deletes chunks must delete their vectors |

Deleting a program cascades to its portfolios, modules and chunks, and the triggers clear the keyword index.

## Common queries

```sql
-- Every answer to one question, one per student (the per-question summary use case)
SELECT pf.title, pf.full_url, m.answer
FROM modules m
JOIN prompts p     USING (prompt_id)
JOIN portfolios pf USING (portfolio_id)
WHERE p.program_type = 'fya' AND p.number = 7 AND m.status = 'answered';

-- What the cleaner couldn't place, or skipped
SELECT portfolio_id, position, status, match, note FROM modules
WHERE match = 'none' OR status = 'skipped'
ORDER BY portfolio_id, position;
```

## Rebuilding (and why there are no migrations)

The database is rebuilt instead of migrated:

```bash
make reset-db   # delete data/rag.db (asks first)
make db         # create the current schema, load program types and questions
make ingest     # load output-to-ingest/*/cleaned.json (to be built)
make embed      # vectors (to be built)
```

`make db` refuses a database built with an older schema version and prints these commands.

**Why not Alembic:** migrations protect data that can't be recreated. Everything here is recreated from `cleaned.json` in seconds, so a rebuild is simpler and can't drift. Alembic would also add SQLAlchemy and still need hand-written SQL, because it doesn't understand FTS5, sqlite-vec tables or triggers. Revisit this once the database holds something that exists nowhere else: hand labels, user feedback, or embeddings that are expensive to recompute. Until then, keep hand labels in files (e.g. an overrides file the cleaner reads), not in the database.

## Changing the schema

1. Edit `rag/schema.sql`. Keep every statement `IF NOT EXISTS`.
2. Bump `SCHEMA_VERSION` in `rag/db.py`.
3. Rebuild: `make reset-db && make db && make ingest`.
4. Update this doc.

## History

| Version | Change |
|---|---|
| 2 | `program_types`, `prompts` as fixed lists per type, `programs.program_type`, unique `portfolios.submission_id`, new `modules`, slimmer `chunks` (linked to `modules`) |
| 1 | `programs`, `portfolios`, `prompts` detected from the data, `chunks` linked to portfolios |

Possible later additions, from [ml-module-question-pairing.md](ml-module-question-pairing.md): `modules.prompt_confidence`, `modules.runner_up_prompt_id`, more `match` values (`model`, `manual`, `llm`).

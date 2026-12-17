# Database schema

Status: schema_version 1, as of 2026-12-17. The SQL itself is in [`rag/schema.sql`](../rag/schema.sql), which `make db` loads; this doc explains it. A redesign is planned (see [Planned changes](#planned-changes)).

One SQLite file, `data/rag.db` (gitignored: it holds student text). Four tables hold the data, two search indexes are built from it, and one table records the settings it was built with.

```mermaid
erDiagram
    programs ||--o{ portfolios : "program_slug"
    portfolios ||--o{ chunks : "portfolio_id"
    prompts |o--o{ chunks : "prompt_id (nullable)"
    chunks ||--|| chunks_fts : "chunk_id = rowid (triggers)"
    chunks ||--o| chunk_vec : "chunk_id (filled by embed)"

    programs {
        TEXT program_slug PK
        TEXT program_id
        TEXT name
        TEXT scraped_at
    }
    portfolios {
        INTEGER portfolio_id PK
        INTEGER submission_id
        TEXT submitter_id
        TEXT submitted_at
        TEXT program_slug FK
        TEXT title
        TEXT full_url
    }
    prompts {
        INTEGER prompt_id PK
        TEXT text UK
    }
    chunks {
        INTEGER chunk_id PK
        INTEGER portfolio_id FK
        INTEGER prompt_id FK
        TEXT page
        TEXT module_id
        INTEGER chunk_index
        TEXT text
        TEXT text_hash
    }
```

## Tables

### `programs`: one row per scraped program

| Column | Type | Notes |
|---|---|---|
| `program_slug` | TEXT, primary key | e.g. `first-year-advising-portfolio-summer-2025`; the scraper's output folder name |
| `program_id` | TEXT | Digication's program ID |
| `name` | TEXT | Program display name |
| `scraped_at` | TEXT | ISO timestamp of the scrape |

Deleting a program deletes its portfolios, and through them their chunks (`ON DELETE CASCADE`).

### `portfolios`: one row per student portfolio

| Column | Type | Notes |
|---|---|---|
| `portfolio_id` | INTEGER, primary key | Digication's portfolio ID |
| `submission_id` | INTEGER, required | Not unique yet: a submission can have several portfolios |
| `submitter_id` | TEXT | The student; links all of one student's portfolios |
| `submitted_at` | TEXT | ISO timestamp |
| `program_slug` | TEXT, required | → `programs` |
| `title` | TEXT | Portfolio title, used in citations |
| `full_url` | TEXT | Portfolio URL, used in citations |

Indexes: `portfolios_program` (`program_slug`), `portfolios_submitter` (`submitter_id`).

### `prompts`: shared question text

| Column | Type | Notes |
|---|---|---|
| `prompt_id` | INTEGER, primary key | |
| `text` | TEXT, required, unique | The question, e.g. "What are some academic skills you want to develop further this semester, and why?" |

### `chunks`: the student answers that get searched

| Column | Type | Notes |
|---|---|---|
| `chunk_id` | INTEGER, primary key | Also the row id in `chunks_fts` and `chunk_vec` |
| `portfolio_id` | INTEGER, required | → `portfolios` |
| `prompt_id` | INTEGER | → `prompts`; NULL when the module isn't tied to a question |
| `page` | TEXT | Portfolio page path. Contains the student's name. |
| `module_id` | TEXT, required | Digication's module ID; unique across the current scrape |
| `chunk_index` | INTEGER, default 0 | 0 unless an answer is split for the embedder |
| `text` | TEXT, required | **The answer only**, question stripped. This is what's embedded and keyword-indexed. |
| `text_hash` | TEXT, required | Hash of `text`, so ingest and embed can skip unchanged answers |

Unique on (`portfolio_id`, `module_id`, `chunk_index`). Index: `chunks_prompt` (`prompt_id`). Unanswered modules (question only) get no row.

### `meta`: settings the database was built with

| Key | Example |
|---|---|
| `schema_version` | `1` |
| `embed_model` | `BAAI/bge-small-en-v1.5` |
| `embed_dim` | `384` |

`make db` refuses to run if `EMBED_DIM` no longer matches `embed_dim`, so vectors from two models are never mixed.

## Search indexes

| Index | Kind | Filled by | Kept in sync by |
|---|---|---|---|
| `chunks_fts` | SQLite FTS5 keyword index over `chunks.text`, BM25 ranking, `porter unicode61` tokenizer (lowercase, accents stripped, "running" matches "run") | Inserting into `chunks` | Three triggers on `chunks`: insert, delete, update of `text` |
| `chunk_vec` | sqlite-vec `vec0` table: `chunk_id` → `embedding float[EMBED_DIM]`, cosine distance | `make embed` (to be built) | **Nothing automatic.** Whatever deletes chunks must delete their vectors too |

`chunks_fts` is "external content": it stores the search index only and reads the text from `chunks`. `chunk_vec` isn't in `schema.sql`, because its size depends on `EMBED_DIM`; `rag/db.py` creates it.

## Where each column comes from

What ingest has to produce from the scraper's output (`output/<program-slug>/`):

| Column | Source |
|---|---|
| `programs.program_slug` | Output folder name |
| `programs.program_id`, `name` | `submissions.json` → `program.id`, `program.name` |
| `programs.scraped_at` | `submissions.json` → `scrapedAt` |
| `portfolios.*` | `submissions.json` → `submissions[].submissionId` and `submissions[].portfolios[]` (`portfolioId`, `submitterId`, `submittedAt`, `title`, `fullUrl`) |
| `prompts.text` | Not in the scrape: the question lists in [use-cases-for-rag.md](use-cases-for-rag.md) and their wordings |
| `chunks.module_id`, `page` | `modules/<submissionId>.json` → `modules[].moduleId`, `modules[].page` |
| `chunks.text`, `prompt_id` | `modules[].text`, split into question and answer. This is the cleaning step ([ingest-design.md](ingest-design.md)). |

## Commands

| Command | Does |
|---|---|
| `make db` | Create `data/rag.db` from `rag/schema.sql` plus `chunk_vec`. Safe to re-run: never deletes data. |
| `make db-stats` | Settings from `meta`, and row counts per table |
| `make reset-db` | Delete the database file (asks first). Everything in it can be rebuilt from `output/`. |

To browse it in PyCharm: every table opens normally except `chunk_vec`, which needs the sqlite-vec extension loaded in the console (see [tech-stack.md](tech-stack.md#database-sqlite--fts5--sqlite-vec)).

## Changing the schema

1. Edit `rag/schema.sql`. Keep every statement `IF NOT EXISTS`.
2. Bump `SCHEMA_VERSION` in `rag/db.py`.
3. There are no migrations yet: `make reset-db`, `make db`, then re-run ingest and embed.
4. Update this doc.

## Planned changes

From [ingest-design.md](ingest-design.md) (schema_version 2, not built yet):

| Change | Why |
|---|---|
| New `program_types` (`fya`, `microinternship`) and `programs.program_type` | Each type has a fixed question list |
| `prompts` redesigned: `program_type`, `position`, `section`, canonical `text` | Questions come from a fixed list, not detection |
| New `prompt_variants` | Other wordings of each question, for matching and stripping |
| `portfolios.submission_id` becomes `UNIQUE` | One portfolio per submission: the latest (highest `portfolio_id`) |
| New `modules`: every module with `position`, raw text, `prompt_id`, `prompt_match`, answer, `status` | Records how each module was matched to a question, or why it was skipped |
| `chunks` slimmed to `module_id`, `chunk_index`, `text` | The question link moves to `modules` |

[ml-module-question-pairing.md](ml-module-question-pairing.md) adds `modules.prompt_confidence` and `runner_up_prompt_id` if the learned matching is built.

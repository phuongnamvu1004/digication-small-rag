# Tech stack: Digication small RAG (PoC)

Status: draft, 2026-12-01. Based on the Claude Doc [RAG PoC: Disk and RAM Budget](https://claude.ai/artifact/5mNTJXvJzJ7HXtQ6fFAxVm), with these changes: **conda + `requirements.txt`** instead of uv, a **reranker** stage added, and a **Makefile** as the single entry point for every step except scraping. Expect changes as the PoC develops.

The plan in one line: a fully local pipeline that reads the scraper's JSON, stores modules and their embeddings in **one SQLite file** (FTS5 for keywords, sqlite-vec for vectors), retrieves with hybrid search, reranks with a cross-encoder, and later answers with a local LLM through **Ollama**. Everything runs natively on the Mac for now, and Docker comes later.

## At a glance

| Layer           | Choice                                                                                        | Status        |
|-----------------|-----------------------------------------------------------------------------------------------|---------------|
| Data source     | `scraper/` (Node + Playwright, git subtree) → `output/<program-slug>/`                        | Done          |
| Environment     | conda env (Python 3.12) + `pip install -r requirements.txt`                                   | Next step     |
| Task runner     | `Makefile`: one target per step (`make db`, `make ingest`, `make embed`, `make search`, …)    | Next step     |
| Database        | SQLite + FTS5 + [sqlite-vec](https://github.com/asg017/sqlite-vec), one file at `data/rag.db` | Next step     |
| Embedding model | `sentence-transformers`, start with `BAAI/bge-small-en-v1.5` (384-d)                          | Next step     |
| Retrieval       | Hybrid: FTS5 BM25 + vector KNN, merged with Reciprocal Rank Fusion ([search.md](search.md))  | Done          |
| Reranker        | Cross-encoder, start with `BAAI/bge-reranker-base`                                            | Later         |
| Generator       | Ollama, native, `llama3.1:8b` (Q4_K_M, already pulled)                                        | Later         |
| UI              | Streamlit                                                                                     | Later         |
| Packaging       | Docker (Python app only; Ollama stays native on macOS)                                        | After the PoC |

## Pipeline

```mermaid
flowchart LR
    S[scraper/<br/>npm start] -->|JSON| O[output/&lt;program&gt;/<br/>submissions.json<br/>modules/*.json]
    O --> I[ingest<br/>parse + chunk]
    I --> DB[(data/rag.db<br/>modules · FTS5 · vec0)]
    I --> E[embedder<br/>sentence-transformers]
    E --> DB
    Q[question] --> R[hybrid retrieve<br/>BM25 + KNN → RRF]
    DB --> R
    R -->|top ~30| RR[reranker<br/>cross-encoder]
    RR -->|top ~8| G[generator<br/>Ollama]
    G --> A[answer + citations]
```

## Target machine

| | |
|---|---|
| Machine | Apple M1 Pro, 8 cores, **16 GB RAM** |
| Free disk | ~61 GB |
| Acceleration | Metal: PyTorch `mps` for the embedder/reranker; Ollama uses Metal natively |

The budget doc puts peak RAM at 7–9 GB with the embedder and an 8B generator both loaded. That fits in 16 GB, but it's tight next to a browser, so don't run embedding jobs while the generator is active.

## Data source

The scraper writes one folder per program and replaces it on every run:

```
output/<program-slug>/
  submission-ids.json
  submissions.json          # program info + each submission's portfolio(s)
  modules/<submissionId>.json   # { submissionId, portfolioId, title, fullUrl, modules: [{ page, moduleId, text }] }
```

Current size (one program): 51 portfolios, 479 modules, 520 KB. The median module is ~520 characters, the 90th percentile ~1,100, and the max ~3,000 (roughly 750 tokens).

**Most modules are "shared prompt + student answer".** 431 of 479 modules start with one of about 12 prompts that every portfolio shares, e.g. *"What are some academic skills you want to develop further this semester, and why?"*. Prompts run 150–500 characters, about a third to half of a typical module. About 33 modules are the prompt alone, with no answer. A few prompts have variants (the music-student versions) or take 2 lines.

**Chunking decision: one answer = one chunk, with the prompt stripped off.**
- `make clean-data` matches each module to its program type's fixed question list (by wording, then by position) and strips the question. See [ingest-design.md](ingest-design.md) and [cleaned-format.md](cleaned-format.md).
- Only the answer is embedded and keyword-indexed. Otherwise the answers to one prompt would cluster together by question instead of by what each student said, and prompt words would match about 49 chunks each.
- Unanswered modules (prompt only) get no chunk.
- `prompt_id` also makes per-question retrieval possible ("what did students say their goals were?").
- Almost every answer fits in a 512-token embedder window. Only answers over the model's limit get split, with a small overlap. Revisit this if new programs bring much longer modules.

## Environment: conda + requirements.txt

conda provides only the Python interpreter. Every package comes from pip through `requirements.txt` at the repo root, which is also what a Docker image installs later.

```bash
conda create -n digication-rag -c conda-forge python=3.12
conda activate digication-rag
pip install -r requirements.txt
```

Proposed `requirements.txt` (to create in the next step; pin exact versions once the PoC works):

```text
sqlite-vec
sentence-transformers   # pulls torch (CPU/MPS wheel on macOS arm64)
numpy
python-dotenv
# later: ollama, streamlit
```

Notes:
- Create the env from **conda-forge** Python. Its `sqlite3` module supports `enable_load_extension`, which sqlite-vec needs. Some Python builds, such as the macOS system Python, ship with extension loading disabled.
- PyTorch comes from pip. The macOS arm64 wheel already includes MPS, so a separate CUDA build isn't needed.
- Don't mix `conda install` and `pip install` for the same packages. Use conda only to create the env, so `requirements.txt` stays the single list of dependencies.
- Set `HF_HOME` to a single model cache (e.g. `~/.cache/huggingface`) so native and future Docker runs share the same weights.
- The scraper keeps its own Node toolchain in `scraper/` and isn't part of the conda env.

## Makefile: one target per step

Every Python step runs through `make` from the repo root. Each target does one thing and can be re-run on its own. Scraping is the exception: it stays manual, with `npm start` inside `scraper/`.

| Target | Does | Step |
|---|---|---|
| `make env` | Create the conda env (Python 3.12, conda-forge) | Next |
| `make install` | `pip install -r requirements.txt` into the env | Next |
| `make db` | Create `data/rag.db` and its schema; does nothing if it already exists | Next |
| `make clean-data` | Split raw `output/*/` modules into question + answer → `output-to-ingest/*/cleaned.json` | Done |
| `make model-check` | Download (first time) and test the embedding model: device, vector size, token limit, a sanity test | Done |
| `make ingest` | Load `output-to-ingest/*/cleaned.json` into `programs`, `portfolios`, `modules` + `chunks`, splitting answers over the model's token limit (FTS index fills itself) | Done |
| `make embed` | Embed chunks without a vector into `chunk_vec` (`REBUILD=1` re-embeds all, e.g. after changing model) | Done |
| `make search Q="..."` | Keyword + vector search merged with RRF (`MODE=keyword` or `MODE=vector` to compare, `QUESTION=`, `PROGRAM=`, `K=`, `FULL=1`); prints the top chunks with question, portfolio and link. Reranking comes later. | Done |
| `make answer Q="..."` | Search + Ollama generation, with citations | Later |
| `make ui` | Start the Streamlit app | Later |
| `make reset-db` | Delete `data/rag.db` (asks to confirm first) | Next |
| `make all` | `db` → `ingest` → `embed` | Done |

How it runs Python:
- Targets call `conda run --no-capture-output -n digication-rag python -m rag.<module>`, so they work without activating the env first. `--no-capture-output` makes progress output show up live.
- Each `rag/` module is also a small CLI, e.g. `python -m rag.ingest --output-dir output`, so a step can still be run or debugged outside make, or from PyCharm.
- Settings (DB path, model names, `top_k`) have defaults in a `rag/config.py` file, can be overridden in `.env`, and can be overridden per run on the make command line, e.g. `make embed EMBED_MODEL=...`.

## Database: SQLite + FTS5 + sqlite-vec

One file, `data/rag.db`. It's gitignored, because it holds student text. Tables: `program_types`, `prompts`, `programs`, `portfolios`, `modules`, `chunks`, plus the `chunks_fts` keyword index, the `chunk_vec` vector table and `meta`. The full schema, with a diagram and rebuild instructions, is in [schema.md](schema.md).

Why this shape:
- **One file, zero servers.** Back it up or reset it by copying or deleting a single file.
- **Brute-force KNN is fine.** 479 chunks × 384 dims × 4 bytes ≈ 0.7 MB of vectors, and even 10,000 modules at 768-d is ~30 MB. sqlite-vec's exact scan finishes in milliseconds at that size, so no ANN index is needed.
- **Hybrid search for free.** FTS5 handles exact terms such as names, course codes and acronyms, which embeddings handle poorly.
- **Re-runs are cheap.** `text_hash` lets ingest skip unchanged modules, and storing the model name in `meta` means switching models is a deliberate re-embed rather than silently mixing vectors.

**Viewing it in PyCharm:** the database tool opens `rag.db` like any SQLite file. `portfolios`, `chunks`, `meta` and `chunks_fts` show and query normally. `chunk_vec` fails with `no such module: vec0`, because PyCharm's SQLite driver doesn't load sqlite-vec. To query it from a PyCharm console:

1. In the data source's **Advanced** tab, set `enable_load_extension` to `true`.
2. Get the extension's path with `conda run -n digication-rag python -c "import sqlite_vec; print(sqlite_vec.loadable_path())"`.
3. In the console, run `SELECT load_extension('<that path>');`, then e.g. `SELECT chunk_id, vec_to_json(embedding) FROM chunk_vec LIMIT 5;`.

The extension stays loaded only for that console session. The table tree may still show an error for `chunk_vec`, which is harmless. The raw vectors are just numbers anyway, so `make search` is the more useful way to inspect retrieval.

## Models

| Role | Start with | Size | Alternatives | Why |
|---|---|---|---|---|
| Embedder | `BAAI/bge-small-en-v1.5` | 33M params, 384-d, 512-token limit, ~130 MB | `nomic-embed-text-v1.5` (768-d, 8k context); `google/embeddinggemma-300m` (768-d, 2k context) | Small and fast, and good enough for a PoC. Move to a 768-d model if retrieval quality is the bottleneck. |
| Reranker | `BAAI/bge-reranker-base` | ~278M params, cross-encoder | `cross-encoder/ms-marco-MiniLM-L-6-v2` (22M, faster); `BAAI/bge-reranker-v2-m3` (568M, stronger) | Reranking ~30 candidates per query is cheap and usually the biggest quality gain after hybrid search. |
| Generator | `llama3.1:8b` via Ollama (Q4_K_M) | ~4.9 GB | `llama3.2` (3B, ~2 GB) if RAM is tight | Already pulled. It only summarizes and cites retrieved text, so 8B is plenty. |

Embedder and reranker run in-process with `sentence-transformers` (`SentenceTransformer`, `CrossEncoder`) on `device="mps"`. The embedder lives in `rag/embedder.py`: a profile per supported model (vector size, query/document prefixes), device selection, and token-based splitting of long answers. Switching models means adding a profile, setting `EMBED_MODEL`/`EMBED_DIM` in `.env`, and rebuilding the database. The generator stays in Ollama so its weights load once and are shared across runs.

Ollama currently has six models pulled (~19.6 GB). The budget doc recommends keeping only the one in use. `ollama rm` the rest once the generator is chosen.

## Retrieval flow

Steps 1–3 are built (`make search`); see [search.md](search.md) for how they work, settings and measurements. The built version takes the top 30 from each search and adds spelling correction for keyword search.

1. Embed the question with the same model used for the chunks. bge needs the query instruction prefix.
2. Get the top 50 from `chunks_fts` (BM25) and the top 50 from `chunk_vec` (KNN).
3. Merge with Reciprocal Rank Fusion (`score = Σ 1 / (60 + rank)`) and keep the top ~30.
4. Rerank those with the cross-encoder and keep the top ~8.
5. Send those to the generator with their portfolio title, page and URL so the answer can cite them.

## Privacy

The scraped data is student records. All of it stays local:
- `output/` and `data/` are gitignored. `/data/` still needs adding to the root `.gitignore`.
- There are no hosted APIs: embeddings, reranking and generation all run on the machine.
- Model downloads from Hugging Face and Ollama are the only network traffic, and they send no data.

## Docker (after the PoC)

From the budget doc, unchanged:
- Containerize only the Python app. Keep Ollama native on macOS, because Docker Desktop has no Metal passthrough and runs a 1–2 GB Linux VM on top.
- Mount `data/` and the `HF_HOME` cache as volumes so model weights never get copied into image layers.
- Expect +11–27 GB of disk, mostly build cache. Run `docker system prune --filter "until=168h"` weekly.
- The image doesn't need conda: a `python:3.12-slim` base plus `pip install -r requirements.txt` reproduces the env. The Makefile targets can then be called with `docker compose run app make ingest`.

## Proposed layout

```
digication-small-rag/
  scraper/            # git subtree (Node)
  output/             # scraper output (gitignored)
  data/rag.db         # SQLite DB (gitignored)
  docs/tech-stack.md
  Makefile            # one target per step (not scraping)
  requirements.txt
  .env.example        # all settings with their defaults; copy to .env
  .env                # optional overrides (gitignored)
  rag/
    config.py         # defaults: paths, model names, top_k
    db.py             # connect, load sqlite-vec, create schema
    ingest.py         # output/ JSON → portfolios + chunks
    embed.py          # chunks → chunk_vec
    search.py         # hybrid retrieve + rerank
    answer.py         # later: Ollama generation
```

## Open questions

- Embedder: stay on bge-small (384-d), or start directly with a 768-d model? It's cheap to test both on 479 chunks once there's a small set of evaluation questions.
- Is a handful of hand-written test questions with known answers available? Without them, there's no way to compare embedders or rerankers.
- Will more programs be scraped? If so, add `program_slug` filtering to retrieval.
- Does the generator need to answer across students (aggregate questions), or only about one portfolio at a time? This changes how many chunks reach the prompt.

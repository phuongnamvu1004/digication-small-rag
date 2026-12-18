# Search: how retrieval works

Status: built, 2026-12-18. Code: [`rag/search.py`](../rag/search.py). Run with `make search Q="..."`.

Search is **hybrid**: a lexical (keyword) search and a semantic (vector) search run side by side over the same chunks, and their rankings are merged. Each catches what the other misses.

```mermaid
flowchart LR
    Q[query] --> F{filters<br/>QUESTION / PROGRAM}
    F --> S[spelling correction<br/>against words in the answers]
    S --> K[lexical: FTS5 + BM25<br/>chunks_fts → top 30]
    F --> E[embed query<br/>bge-small + query prefix]
    E --> V[semantic: sqlite-vec KNN<br/>cosine, chunk_vec → top 30]
    K --> R[Reciprocal Rank Fusion]
    V --> G{best similarity<br/>≥ MIN_SIMILARITY?}
    G -- no --> N[No relevant results]
    G -- yes --> R
    R --> T[top K chunks<br/>+ question, portfolio, link]
    T -.later.-> RR[reranker] -.-> A[LLM answer]
```

| Step | What it does | Why |
|---|---|---|
| **Filters** | `QUESTION=7` and/or `PROGRAM=<slug>` restrict which chunks either search can return. Applied *inside* both searches, so a filtered search still returns a full top K. | Per-question use cases: "what did students say about their academic skills (Q7)?" |
| **Spelling correction** (lexical only) | A query word that matches no chunk is replaced by the closest word used in the answers (`difflib`, similarity ≥ 0.75, ties go to the more common word): "acadmic writin" → "academic writing". Words under 5 letters, or with nothing close, are dropped. `make search` prints what it used. | Lexical search only matches words in the index, so one typo used to turn its results into noise and drag hybrid down. Vector search gets the original text; it copes with typos itself. |
| **Lexical: FTS5 + BM25** | Each word quoted and OR'd, ranked by BM25. The `porter` tokenizer stems words ("advising" ≈ "advisor"). | Exact terms: names, course codes, rare words ("TIMARA", "orchestra"). Quoting makes user text safe: `AND`, `NEAR`, `*`, `"` can't break the query. |
| **Semantic: sqlite-vec KNN** | The query is embedded with bge-small and its query prefix; nearest chunks by cosine distance. Exact (brute-force) search, milliseconds at this size. | Meaning: "struggling with deadlines" finds "I procrastinate and fall behind". |
| **Relevance gate** | If even the closest chunk's cosine similarity is under `MIN_SIMILARITY` (default 0.65), hybrid and vector search return nothing and `make search` says so, with the score. `MIN_SIMILARITY=0` turns it off for a run. Keyword-only mode isn't gated (it has no similarity). | Vector search always finds *some* nearest chunks, and RRF scores are rank-based (the top result always scores ≈ 2/61), so without it "rubiks" returned 8 unrelated answers. Raw similarity is the one score that separates relevant from off-topic queries. |
| **Reciprocal Rank Fusion** | Each chunk scores `Σ 1 / (60 + rank)` over the lists it's in; top K by score. | Uses ranks only, so BM25 scores and cosine distances never need to be on one scale. Chunks both searches like rise to the top. |

Settings: `K` / `SEARCH_TOP_K` (default 8), `MIN_SIMILARITY` (default 0.65), and in `rag/search.py` `CANDIDATES = 30` per search, `RRF_K = 60`, `SPELL_CUTOFF = 0.75`. `MODE=keyword` or `MODE=vector` runs one search alone, to compare.

## Measured on FYA summer 2025 (380 chunks)

- Real queries: every hybrid top-8 result was found by both searches.
- "skills I want to improve this semester": vector top 8 are all Q7 answers; hybrid 7 of 8.
- Relevance gate, best vector similarity: relevant queries 0.75–0.85; off-topic ("rubiks", "best pizza recipe in Rome", "stock market crash 2008", "how to change a car tire", "quantum chromodynamics") 0.52–0.60. Keyword hits and RRF scores did *not* separate them: off-topic queries still match words like "how" and "in".
- Typos, overlap with the correctly spelled query's top 8: lexical 0/8 before spelling correction, 8/8 after; hybrid 5/8 → 5–7/8 (the rest is the vector side seeing the typo).

## Known limits

- The gate is per query, not per result: once a query passes, all K results come back, even weak ones further down. Per-result cutoffs belong with the reranker, whose scores judge each chunk much better.
- `MIN_SIMILARITY` is tuned on about a dozen queries and only for bge-small: each model scores on its own scale, so recheck it after changing `EMBED_MODEL`. Queries between 0.60 and 0.75 are untested ground.
- Lexical words are always OR'd: no phrase search ("time management" as one phrase) or required words.
- Chunks with no question assigned (9, from the answers-only portfolio) are searchable but excluded by `QUESTION=`.
- Questions like "summarize all Q7 answers" need *every* answer to a question, not the top K. The answer step should fetch those by question instead of searching.

## Next

1. **`make answer`**: search, then `llama3.1:8b` via Ollama answers from the top chunks, with citations. Optionally an LLM query-rewrite step before search (typos, synonyms), at ~1–3 s per question.
2. **Reranker** (`BAAI/bge-reranker-base`) on the merged top 30, if answers show weak excerpts.
3. **`make ui`**: Streamlit chat over the same functions.

"""Search the chunks: keyword (FTS5/BM25), vector (sqlite-vec), or both merged with RRF.

    python -m rag.search "time management struggles"
    python -m rag.search "time management" --mode keyword --question 7 --k 5 --full

Hybrid (the default) runs both searches, takes the top CANDIDATES of each, and merges them by
Reciprocal Rank Fusion: score = sum of 1 / (RRF_K + rank) over the lists a chunk appears in.
"""

import argparse
import difflib
import json
import re
import sys
import textwrap
from collections import Counter
from dataclasses import dataclass, field

from rag import config, db as rag_db

MODES = ("hybrid", "keyword", "vector")
CANDIDATES = 30  # chunks taken from each search before merging
RRF_K = 60  # standard RRF constant: damps the gap between rank 1 and rank 2


@dataclass
class Hit:
    chunk_id: int
    score: float  # hybrid: RRF score; keyword: -bm25 (higher is better); vector: 1 - cosine distance
    ranks: dict = field(default_factory=dict)  # {"keyword": 3, "vector": 1}: where each search placed it
    text: str = ""
    question: int | None = None
    question_text: str | None = None
    program_slug: str = ""
    portfolio_id: int = 0
    title: str | None = None
    full_url: str | None = None


# --- Filters ---------------------------------------------------------------------------------


def allowed_chunks(db, question: int | None, program: str | None) -> list[int] | None:
    """Chunk ids matching the filters, or None when there are no filters."""
    if question is None and program is None:
        return None
    sql = ("SELECT c.chunk_id FROM chunks c JOIN modules m USING (module_id) "
           "JOIN portfolios p USING (portfolio_id) LEFT JOIN prompts q USING (prompt_id) WHERE 1")
    args = []
    if question is not None:
        sql += " AND q.number = ?"
        args.append(question)
    if program is not None:
        sql += " AND p.program_slug = ?"
        args.append(program)
    return [r[0] for r in db.execute(sql, args)]


# --- The two searches --------------------------------------------------------------------------


SPELL_CUTOFF = 0.75  # difflib similarity needed to replace an unknown word (0-1)


def _corpus_words(db) -> Counter:
    """Every word in the chunks, with counts: the dictionary typos are corrected against."""
    words = Counter()
    for (text,) in db.execute("SELECT text FROM chunks"):
        words.update(re.findall(r"[a-z]{3,}", text.lower()))
    return words


def keyword_words(db, text: str) -> tuple[list[str], dict[str, str | None]]:
    """Query words for keyword search, with typos fixed against words used in the answers.

    A word that matches no chunk is replaced by the closest word in the answers ("writin" ->
    "writing"; ties go to the more common word), or dropped if nothing is close, so it can't
    skew the ranking. Words under 5 letters are too ambiguous to correct and are dropped.
    Returns (words, corrections). Vector search gets the original text: it copes with typos.
    """
    words, fixes, corpus = [], {}, None
    for w in re.findall(r"\w+", text.lower()):
        if db.execute("SELECT 1 FROM chunks_fts WHERE chunks_fts MATCH ? LIMIT 1", (f'"{w}"',)).fetchone():
            words.append(w)
            continue
        if corpus is None:
            corpus = _corpus_words(db)
        close = difflib.get_close_matches(w, corpus, n=5, cutoff=SPELL_CUTOFF) if len(w) >= 5 else []
        best = max(close, key=lambda c: (round(difflib.SequenceMatcher(None, w, c).ratio(), 2), corpus[c]),
                   default=None)
        fixes[w] = best
        if best:
            words.append(best)
    return words, fixes


def keyword_search(db, query: str, k: int, allowed: list[int] | None) -> list[Hit]:
    # Each word quoted (so AND/NOT/NEAR or symbols aren't read as FTS syntax) and OR'd, so
    # BM25 ranks chunks by how many, and how rare, of the words they contain.
    words, _ = keyword_words(db, query)
    q = " OR ".join(f'"{w}"' for w in words) or None
    if q is None:
        return []
    sql = "SELECT rowid, bm25(chunks_fts) FROM chunks_fts WHERE chunks_fts MATCH ?"
    args = [q]
    if allowed is not None:
        sql += " AND rowid IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(allowed))
    sql += " ORDER BY bm25(chunks_fts) LIMIT ?"  # bm25() is negative: lower = better match
    args.append(k)
    return [Hit(cid, -score, {"keyword": i}) for i, (cid, score) in enumerate(db.execute(sql, args), 1)]


def vector_search(db, query: str, k: int, allowed: list[int] | None) -> list[Hit]:
    from rag.embedder import Embedder

    vec = Embedder().embed_query(query)
    sql = "SELECT chunk_id, distance FROM chunk_vec WHERE embedding MATCH ? AND k = ?"
    args = [vec.tobytes(), k]
    if allowed is not None:  # applied inside the KNN search, so k results still come back
        sql += " AND chunk_id IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(allowed))
    sql += " ORDER BY distance"
    return [Hit(cid, 1 - dist, {"vector": i}) for i, (cid, dist) in enumerate(db.execute(sql, args), 1)]


def rrf(*lists: list[Hit]) -> list[Hit]:
    merged: dict[int, Hit] = {}
    for hits in lists:
        for h in hits:
            m = merged.setdefault(h.chunk_id, Hit(h.chunk_id, 0.0))
            for search, rank in h.ranks.items():
                m.ranks[search] = rank
                m.score += 1 / (RRF_K + rank)
    return sorted(merged.values(), key=lambda h: h.score, reverse=True)


# --- Putting it together -------------------------------------------------------------------------


def _attach_details(db, hits: list[Hit]) -> None:
    rows = {r["chunk_id"]: r for r in db.execute(
        "SELECT c.chunk_id, c.text, q.number, q.text AS question_text, p.program_slug, "
        "p.portfolio_id, p.title, p.full_url "
        "FROM chunks c JOIN modules m USING (module_id) JOIN portfolios p USING (portfolio_id) "
        "LEFT JOIN prompts q USING (prompt_id) "
        "WHERE c.chunk_id IN (SELECT value FROM json_each(?))",
        (json.dumps([h.chunk_id for h in hits]),),
    )}
    for h in hits:
        r = rows[h.chunk_id]
        h.text, h.question, h.question_text = r["text"], r["number"], r["question_text"]
        h.program_slug, h.portfolio_id, h.title, h.full_url = (
            r["program_slug"], r["portfolio_id"], r["title"], r["full_url"])


class Results(list):
    """The hits, plus the best vector similarity, used to reject queries nothing matches."""

    best_similarity: float | None = None
    rejected: bool = False  # True when best_similarity < min_similarity: no hits returned


def search(db, query: str, mode: str = "hybrid", k: int = config.SEARCH_TOP_K,
           question: int | None = None, program: str | None = None,
           min_similarity: float = config.MIN_SIMILARITY) -> Results:
    """Top k chunks for the query. Used by the CLI, and later by the answer step and the UI.

    Hybrid and vector searches return nothing when even the closest chunk's cosine similarity
    is under min_similarity: vector search always finds *some* nearest chunks, and RRF scores
    are rank-based, so without this an unrelated query still gets k results. Keyword-only
    search has no similarity to check (0 disables the check).
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    results = Results()
    allowed = allowed_chunks(db, question, program)
    if allowed == []:
        return results
    if mode == "keyword":
        hits = keyword_search(db, query, k, allowed)
    else:
        vec = vector_search(db, query, max(k, CANDIDATES) if mode == "hybrid" else k, allowed)
        results.best_similarity = vec[0].score if vec else None
        if results.best_similarity is not None and results.best_similarity < min_similarity:
            results.rejected = True
            return results
        hits = vec[:k] if mode == "vector" else rrf(keyword_search(db, query, max(k, CANDIDATES), allowed), vec)[:k]
    _attach_details(db, hits)
    results.extend(hits)
    return results


def _print(hits: Results, mode: str, full: bool) -> None:
    if hits.rejected:
        print(f"No relevant results: the closest answer's similarity is {hits.best_similarity:.3f}, "
              f"under MIN_SIMILARITY {config.MIN_SIMILARITY}.\n"
              f"Rephrase the question, or lower the cutoff for this run: MIN_SIMILARITY=0.5 make search Q=...")
        return
    if not hits:
        print("No results.")
        return
    if hits.best_similarity is not None:
        print(f"Closest answer's similarity: {hits.best_similarity:.3f} (cutoff {config.MIN_SIMILARITY})")
    for i, h in enumerate(hits, 1):
        found = ", ".join(f"{s} #{r}" for s, r in sorted(h.ranks.items()))
        q = f"Q{h.question}" if h.question else "no question"
        print(f"\n{i}. [{q}] {h.title or 'Untitled'}  (score {h.score:.4f}; {found})")
        print(f"   {h.full_url or ''}")
        text = h.text if full else textwrap.shorten(h.text, 300, placeholder=" …")
        print(textwrap.indent(textwrap.fill(text, 100) if not full else text, "   | "))
    print()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m rag.search", description=__doc__.split("\n")[0])
    parser.add_argument("query")
    parser.add_argument("--mode", choices=MODES, default="hybrid")
    parser.add_argument("--k", type=int, default=config.SEARCH_TOP_K, help="results to show")
    parser.add_argument("--question", type=int, help="only answers to this question number")
    parser.add_argument("--program", help="only this program slug")
    parser.add_argument("--full", action="store_true", help="show whole chunks instead of snippets")
    args = parser.parse_args()

    if not config.DB_PATH.exists():
        sys.exit(f"No database at {config.DB_PATH}. Run `make all` first.")
    db = rag_db.connect()
    rag_db.check_version(db)
    if args.mode != "keyword" and not db.execute("SELECT count(*) FROM chunk_vec").fetchone()[0]:
        sys.exit("No vectors yet. Run `make embed`, or use MODE=keyword.")
    if args.mode != "vector":
        words, fixes = keyword_words(db, args.query)
        if fixes:
            changes = ", ".join(f"{w} -> {f or '(dropped)'}" for w, f in fixes.items())
            print(f"Keyword search used: {' '.join(words) or '(nothing)'}  [{changes}]")
    hits = search(db, args.query, args.mode, args.k, args.question, args.program)
    _print(hits, args.mode, args.full)
    db.close()


if __name__ == "__main__":
    main()

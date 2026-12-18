"""Embed chunks that have no vector yet into chunk_vec.

    python -m rag.embed            # only chunks without a vector (safe to re-run)
    python -m rag.embed --rebuild  # delete all vectors and embed every chunk again

Run after `make ingest`. Vectors are stored under the same id as their chunk
(chunk_vec.chunk_id = chunks.chunk_id). The model must be the one recorded in the database's
meta table: vectors from two models can't be compared, so they're never mixed.
"""

import argparse
import sys
import time

from rag import config, db as rag_db
from rag.embedder import Embedder

# Chunks embedded and written per transaction. The model batches internally (EMBED_BATCH_SIZE);
# this only limits memory use and how much work an interruption loses.
WRITE_BATCH = 256


def check_model(db, rebuild: bool) -> None:
    """Make sure the configured model matches the one the stored vectors came from."""
    meta = dict(db.execute("SELECT key, value FROM meta").fetchall())
    if int(meta.get("embed_dim", config.EMBED_DIM)) != config.EMBED_DIM:
        sys.exit(f"The database holds {meta['embed_dim']}-d vectors but EMBED_DIM is {config.EMBED_DIM}.\n"
                 f"A new vector size needs a new database: make reset-db && make db && make ingest")
    stored = meta.get("embed_model")
    if stored == config.EMBED_MODEL:
        return
    has_vectors = db.execute("SELECT count(*) FROM chunk_vec").fetchone()[0] > 0
    if has_vectors and not rebuild:
        sys.exit(f"The database's vectors come from {stored}, but EMBED_MODEL is {config.EMBED_MODEL}.\n"
                 f"Re-embed everything with the new model: make embed REBUILD=1")
    # No vectors yet, or about to replace them all: record the new model.
    with db:
        db.execute("UPDATE meta SET value = ? WHERE key = 'embed_model'", (config.EMBED_MODEL,))
    print(f"Model changed from {stored} to {config.EMBED_MODEL}")


def embed(rebuild: bool = False) -> None:
    if not config.DB_PATH.exists():
        sys.exit(f"No database at {config.DB_PATH}. Run `make db` and `make ingest` first.")
    db = rag_db.connect()
    rag_db.check_version(db)
    check_model(db, rebuild)

    with db:
        if rebuild:
            removed = db.execute("DELETE FROM chunk_vec").rowcount
            print(f"Deleted {removed} vectors")
        # Safety net: vectors whose chunk is gone (ingest normally deletes these itself).
        orphans = db.execute(
            "DELETE FROM chunk_vec WHERE chunk_id NOT IN (SELECT chunk_id FROM chunks)"
        ).rowcount
        if orphans:
            print(f"Deleted {orphans} vectors whose chunk no longer exists")

    todo = db.execute(
        "SELECT chunk_id, text FROM chunks "
        "WHERE chunk_id NOT IN (SELECT chunk_id FROM chunk_vec) ORDER BY chunk_id"
    ).fetchall()
    total = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
    if not todo:
        print(f"Nothing to embed: all {total} chunks have vectors.")
        db.close()
        return

    embedder = Embedder()
    print(f"Embedding {len(todo)} of {total} chunks with {embedder.model_name} on {embedder.device}")
    start = time.perf_counter()
    for i in range(0, len(todo), WRITE_BATCH):
        batch = todo[i:i + WRITE_BATCH]
        vectors = embedder.embed_documents([r["text"] for r in batch])
        with db:  # each batch is saved on its own, so an interrupted run resumes where it stopped
            db.executemany(
                "INSERT INTO chunk_vec (chunk_id, embedding) VALUES (?, ?)",
                [(r["chunk_id"], v.tobytes()) for r, v in zip(batch, vectors)],
            )
        print(f"  {min(i + WRITE_BATCH, len(todo))}/{len(todo)}")
    print(f"Done in {time.perf_counter() - start:.1f}s: "
          f"{db.execute('SELECT count(*) FROM chunk_vec').fetchone()[0]} of {total} chunks have vectors.")
    db.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m rag.embed", description=__doc__.split("\n")[0])
    parser.add_argument("--rebuild", action="store_true", help="delete all vectors and embed every chunk again")
    args = parser.parse_args()
    embed(args.rebuild)


if __name__ == "__main__":
    main()

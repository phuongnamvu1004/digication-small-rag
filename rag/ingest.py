"""Load cleaned output into the database.

    python -m rag.ingest                 # every output-to-ingest/<program-slug>/cleaned.json
    python -m rag.ingest <program-slug>  # one program

For each program, in one transaction: delete what the database holds for it (its vectors too),
then insert programs, portfolios, modules and chunks from cleaned.json (docs/cleaned-format.md).
Re-running is safe and gives the same result. The keyword index fills itself via triggers;
vectors are added later by `make embed`, so re-ingested chunks need embedding again.
"""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from rag import config, db as rag_db
from rag.embedder import split_text

SUPPORTED_FORMATS = {1}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def delete_program(db, slug: str) -> int:
    """Remove a program and everything under it. Returns how many vectors were deleted.

    Portfolios, modules, chunks and keyword-index rows go by ON DELETE CASCADE and triggers;
    chunk_vec isn't linked to chunks, so its rows are deleted here first.
    """
    chunk_ids = [r[0] for r in db.execute(
        "SELECT c.chunk_id FROM chunks c JOIN modules m USING (module_id) "
        "JOIN portfolios p USING (portfolio_id) WHERE p.program_slug = ?",
        (slug,),
    )]
    db.executemany("DELETE FROM chunk_vec WHERE chunk_id = ?", [(i,) for i in chunk_ids])
    db.execute("DELETE FROM programs WHERE program_slug = ?", (slug,))
    return len(chunk_ids)


def ingest_file(db, path: Path) -> dict:
    data = json.loads(path.read_text())
    version = data.get("format_version")
    if version not in SUPPORTED_FORMATS:
        sys.exit(f"{path}: format_version {version} isn't supported (expected {sorted(SUPPORTED_FORMATS)}). "
                 f"Re-run `make clean-data`.")

    program = data["program"]
    ptype = program["type"]
    prompt_ids = dict(db.execute(
        "SELECT number, prompt_id FROM prompts WHERE program_type = ?", (ptype,)
    ).fetchall())
    if not prompt_ids:
        sys.exit(f"{path}: program type '{ptype}' has no questions in the database. Run `make db`.")

    stats = Counter()
    with db:  # one transaction: a failure leaves the program as it was
        stats["vectors deleted"] = delete_program(db, program["slug"])
        db.execute(
            "INSERT INTO programs (program_slug, program_id, name, program_type, scraped_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (program["slug"], program.get("id"), program.get("name"), ptype, program.get("scraped_at")),
        )
        for p in data["portfolios"]:
            db.execute(
                "INSERT INTO portfolios (portfolio_id, submission_id, submitter_id, submitted_at, "
                "program_slug, title, full_url) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (p["portfolio_id"], p["submission_id"], p.get("submitter_id"), p.get("submitted_at"),
                 program["slug"], p.get("title"), p.get("full_url")),
            )
            stats["portfolios"] += 1
            for m in p["modules"]:
                question = m.get("question")
                if question is not None and question not in prompt_ids:
                    sys.exit(f"{path}: module {m['module_id']} has question {question}, "
                             f"which type '{ptype}' doesn't have.")
                db.execute(
                    "INSERT INTO modules (module_id, portfolio_id, position, page, raw_text, prompt_id, "
                    "answer, match, status, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (m["module_id"], p["portfolio_id"], m["position"], m.get("page"), m["raw_text"],
                     prompt_ids.get(question), m.get("answer"), m.get("match"), m["status"], m.get("note")),
                )
                stats[f"modules {m['status']}"] += 1
                if m["status"] != "answered":
                    continue
                pieces = split_text(m["answer"])
                if len(pieces) > 1:
                    stats["answers split"] += 1
                db.executemany(
                    "INSERT INTO chunks (module_id, chunk_index, text, text_hash) VALUES (?, ?, ?, ?)",
                    [(m["module_id"], i, t, _hash(t)) for i, t in enumerate(pieces)],
                )
                stats["chunks"] += len(pieces)
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m rag.ingest", description=__doc__.split("\n")[0])
    parser.add_argument("programs", nargs="*", help="program slugs (default: every folder in output-to-ingest/)")
    args = parser.parse_args()

    if not config.DB_PATH.exists():
        sys.exit(f"No database at {config.DB_PATH}. Run `make db` first.")
    if args.programs:
        files = [config.INGEST_DIR / s / "cleaned.json" for s in args.programs]
    else:
        files = sorted(config.INGEST_DIR.glob("*/cleaned.json"))
    if not files:
        sys.exit(f"No */cleaned.json in {config.INGEST_DIR}. Run `make clean-data` first.")
    missing = [f for f in files if not f.exists()]
    if missing:
        sys.exit("Not found: " + ", ".join(map(str, missing)))

    db = rag_db.connect()
    rag_db.check_version(db)
    for f in files:
        print(f.parent.name)
        stats = ingest_file(db, f)
        modules = ", ".join(f"{stats[k]} {k.split()[1]}" for k in sorted(stats) if k.startswith("modules "))
        print(f"  {stats['portfolios']} portfolios, modules: {modules}")
        print(f"  {stats['chunks']} chunks ({stats['answers split']} answers split to fit the model)")
        if stats["vectors deleted"]:
            print(f"  replaced an earlier ingest: {stats['vectors deleted']} old chunks removed, "
                  f"run `make embed` to re-embed")
    db.close()


if __name__ == "__main__":
    main()

"""Turn raw scraper output into the ingestible format.

    python -m rag.clean                 # every program in output/
    python -m rag.clean <program-slug>  # one program

Reads  output/<program-slug>/submissions.json + modules/*.json  (the scraper's format)
Writes output-to-ingest/<program-slug>/cleaned.json             (what ingest reads)

Rules, from docs/ingest-design.md ("Assumptions ingest will make"):
 1. Keep only the latest portfolio per submission (highest portfolioId).
 2. Modules are in question order.
 3. A module that starts with a known wording of a question (optionally after one short heading
    line) is that question; the wording is stripped and the rest is the answer. A question that
    appears out of order is still assigned, with a note.
 4. Unmatched one-line modules under 40 characters are titles or placeholders and are skipped.
    Then an unmatched module between two matched ones is assigned only when the gap is
    unambiguous: as many unmatched modules as questions missing in that gap.
 5. Otherwise the module is unassigned (question: null), but still kept.
 6. A stop marker (FYA: Academic Planning) and every module after it are skipped, as are modules
    after the last question, and repeats of a question already seen (duplicated content).
 7. A module with nothing left after stripping the question is "empty".
"""

import argparse
import difflib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from rag import config
from rag.program_types import ProgramType, Question, detect_program_type

FORMAT_VERSION = 1

# Curly quotes become straight ones before matching. One character for one, so positions in the
# normalized text are positions in the original text.
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})

FUZZY_LINE_RATIO = 0.85  # first line this similar to a wording counts as that question
PREFIX_WORDS = 8  # first line starting with this many words of a wording counts too
HEADING_MAX_CHARS = 100  # a line this short before the question counts as a heading
TITLE_MAX_CHARS = 40  # an unmatched one-line module this short is a title or placeholder


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.translate(_QUOTES)).strip().lower()


def _wording_regex(wording: str) -> re.Pattern:
    """Matches the wording at the start of a text, whatever the whitespace or case."""
    words = wording.translate(_QUOTES).split()
    return re.compile(r"\A\s*" + r"\s+".join(map(re.escape, words)), re.IGNORECASE)


MATCH_MODES = ("exact", "fuzzy_line", "prefix")  # tried in this order, strictest first


def _starts_with(text: str, wording: str, mode: str) -> tuple[bool, str | None]:
    """Does `text` open with `wording` under `mode`? Returns (matched, answer or None if not stripped)."""
    first_line, _, rest = text.partition("\n")
    if mode == "exact":  # the wording itself: strip exactly that span
        m = _wording_regex(wording).match(text.translate(_QUOTES))
        return (True, text[m.end():].strip()) if m else (False, None)
    if mode == "fuzzy_line":  # lightly edited wording on its own line: strip the line
        ratio = difflib.SequenceMatcher(None, _norm(first_line), _norm(wording)).ratio()
        return (True, rest.strip()) if ratio >= FUZZY_LINE_RATIO else (False, None)
    # prefix: wording edited further; where it ends is unclear, so don't strip anything
    head = " ".join(_norm(wording).split()[:PREFIX_WORDS])
    return (True, None) if _norm(first_line).startswith(head) else (False, None)


def match_question(text: str, ptype: ProgramType) -> tuple[Question | None, str | None, str]:
    """Which question does this module open with? Returns (question, answer, mode).

    The question may also follow one short heading line the student added; the heading is
    kept at the start of the answer, and mode gets a "heading+" prefix.
    """
    starts = [("", text)]
    first_line, _, rest = text.partition("\n")
    if rest and len(first_line) <= HEADING_MAX_CHARS:
        starts.append((first_line.strip(), rest))
    for heading, body in starts:
        for mode in MATCH_MODES:
            for q in ptype.questions:
                if not q.prompt_in_text:
                    continue
                for wording in q.wordings:
                    matched, answer = _starts_with(body, wording, mode)
                    if matched:
                        if heading and answer is not None:
                            answer = f"{heading}\n{answer}".strip()
                        return q, answer, ("heading+" if heading else "") + mode
    return None, None, ""


def is_stop_marker(text: str, ptype: ProgramType) -> bool:
    return any(_starts_with(text, marker, mode)[0] for mode in MATCH_MODES for marker in ptype.stop_markers)


def assign_questions(raw_modules: list[dict], ptype: ProgramType) -> list[dict]:
    """Apply rules 2-7 to one portfolio's modules, in order."""
    last_q = ptype.questions[-1].number
    out = []
    for pos, m in enumerate(raw_modules, start=1):
        out.append({
            "module_id": m["moduleId"],
            "position": pos,
            "page": m.get("page"),
            "raw_text": m["text"],
            "question": None,
            "answer": None,
            "match": None,
            "status": None,
            "note": None,
        })

    # Rule 6: a stop marker ends the portfolio.
    stop = next((i for i, m in enumerate(out) if is_stop_marker(m["raw_text"], ptype)), len(out))
    for i, m in enumerate(out[stop:], start=stop):
        m["status"] = "skipped"
        m["note"] = "academic planning" if i == stop else "after academic planning"

    # Rule 3. Order (rule 2) is the norm, but a student can move a question: an unseen question
    # that comes after a higher one is still assigned (noted), it just isn't used as a gap end.
    # A question that was already assigned is a repeat.
    seen, assigned, in_order = 0, set(), set()
    for i, m in enumerate(out[:stop]):
        q, answer, how = match_question(m["raw_text"], ptype)
        if q is None:
            continue
        if q.number in assigned:
            m.update(status="skipped", note=f"repeat of question {q.number}")
            continue
        assigned.add(q.number)
        notes = []
        if q.number < seen:
            notes.append("out of order")
        else:
            seen = q.number
            in_order.add(i)
        if how.startswith("heading+"):
            notes.append("heading before question kept in answer")
        m.update(question=q.number, match="text")
        if how.endswith("prefix"):
            m["answer"] = m["raw_text"].strip()
            notes.append("question wording edited; not stripped")
        else:
            m["answer"] = answer
            if how.endswith("fuzzy_line"):
                notes.append("question wording slightly edited")
        m["note"] = "; ".join(notes) or None

    # Short one-line modules that match no question are titles or placeholders (a name,
    # "Add A Title or Your Name Here"). Skipping them first keeps them out of the gaps.
    for m in out[:stop]:
        text = m["raw_text"].strip()
        if m["status"] is None and m["question"] is None and "\n" not in text and len(text) < TITLE_MAX_CHARS:
            m.update(status="skipped", note="title or placeholder")

    # Rule 4: fill unambiguous gaps between matched modules (and before the first one).
    # A gap needs a known end: a matched module, or a stop marker. Without a stop marker, the
    # last modules could be an Academic Planning module whose instructions were deleted, so
    # the gap after the last matched module is left alone (and a portfolio where no module
    # matched stays unassigned). Questions assigned out of order don't count as missing.
    has_stop = stop < len(out)
    anchors = [(-1, 0)] + [(i, out[i]["question"]) for i in sorted(in_order)]
    for (i0, q0), (i1, q1) in zip(anchors, anchors[1:] + [(stop, None)]):
        unmatched = [m for m in out[i0 + 1:i1] if m["status"] is None and m["question"] is None]
        if q1 is None:  # after the last matched module
            if q0 == last_q:  # nothing left to answer
                for m in unmatched:
                    m.update(status="skipped", note="after the last question")
                continue
            if not has_stop:
                continue
            missing = [n for n in range(q0 + 1, last_q + 1) if n not in assigned]
        else:
            missing = [n for n in range(q0 + 1, q1) if n not in assigned]
        if unmatched and len(unmatched) == len(missing):
            for m, qn in zip(unmatched, missing):
                m.update(question=qn, match="position", answer=m["raw_text"].strip())

    # Rules 5 and 7.
    for m in out:
        if m["status"] == "skipped":
            continue
        if m["question"] is None:
            m.update(match="none", answer=m["raw_text"].strip())
        m["status"] = "answered" if m["answer"] else "empty"
        if m["status"] == "empty":
            m["answer"] = None
    return out


def clean_program(program_dir: Path) -> dict:
    slug = program_dir.name
    ptype = detect_program_type(slug)
    raw = json.loads((program_dir / "submissions.json").read_text())

    module_files = {}
    for f in sorted((program_dir / "modules").glob("*.json")):
        d = json.loads(f.read_text())
        module_files[d["portfolioId"]] = d

    portfolios, dropped = [], []
    for sub in raw["submissions"]:
        candidates = [p for p in sub["portfolios"] if p.get("portfolioId") is not None]
        if not candidates:
            continue
        latest = max(candidates, key=lambda p: p["portfolioId"])  # rule 1
        dropped += [p["portfolioId"] for p in candidates if p is not latest]
        scraped = module_files.get(latest["portfolioId"], {})
        portfolios.append({
            "portfolio_id": latest["portfolioId"],
            "submission_id": sub["submissionId"],
            "submitter_id": latest.get("submitterId"),
            "submitted_at": latest.get("submittedAt"),
            "title": latest.get("title"),
            "full_url": latest.get("fullUrl"),
            "scrape_error": scraped.get("error") if scraped else "no modules file",
            "modules": assign_questions(scraped.get("modules", []), ptype),
        })

    return {
        "format_version": FORMAT_VERSION,
        "program": {
            "slug": slug,
            "id": raw["program"].get("id"),
            "name": raw["program"].get("name"),
            "type": ptype.slug,
            "scraped_at": raw.get("scrapedAt"),
        },
        "questions": [
            {"number": q.number, "section": q.section, "text": q.text} for q in ptype.questions
        ],
        "dropped_portfolio_ids": sorted(dropped),
        "portfolios": portfolios,
    }


def print_summary(cleaned: dict) -> None:
    mods = [m for p in cleaned["portfolios"] for m in p["modules"]]
    print(f"  {len(cleaned['portfolios'])} portfolios kept, "
          f"{len(cleaned['dropped_portfolio_ids'])} older ones dropped, {len(mods)} modules")
    print(f"  {'question':<10} {'by text':>8} {'by position':>12} {'empty':>6}")
    for q in cleaned["questions"]:
        n = q["number"]
        by = Counter((m["match"], m["status"]) for m in mods if m["question"] == n)
        text = by[("text", "answered")]
        pos = by[("position", "answered")]
        empty = by[("text", "empty")] + by[("position", "empty")]
        print(f"  Q{n:<9} {text:>8} {pos:>12} {empty:>6}")
    unassigned = sum(1 for m in mods if m["match"] == "none" and m["status"] == "answered")
    skipped = Counter(m["note"].split(" of question")[0] for m in mods if m["status"] == "skipped")
    noted = Counter(m["note"] for m in mods if m["status"] != "skipped" and m["note"])
    print(f"  unassigned (answered, no question): {unassigned}")
    print("  skipped: " + (", ".join(f"{n} {k}" for k, n in skipped.most_common()) or "none"))
    if noted:
        print("  notes: " + ", ".join(f"{n} {k}" for k, n in noted.most_common()))
    errors = sum(1 for p in cleaned["portfolios"] if p["scrape_error"])
    if errors:
        print(f"  portfolios with a scrape error: {errors}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m rag.clean", description=__doc__.split("\n")[0])
    parser.add_argument("programs", nargs="*", help="program slugs (default: every folder in output/)")
    args = parser.parse_args()

    if args.programs:
        dirs = [config.OUTPUT_DIR / s for s in args.programs]
    else:
        dirs = sorted(d for d in config.OUTPUT_DIR.iterdir() if (d / "submissions.json").exists())
    if not dirs:
        sys.exit(f"No program folders with submissions.json in {config.OUTPUT_DIR}")

    for d in dirs:
        if not (d / "submissions.json").exists():
            sys.exit(f"{d} has no submissions.json; expected the scraper's output/<program-slug>/ layout")
        print(f"{d.name}")
        cleaned = clean_program(d)
        out_dir = config.INGEST_DIR / d.name
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "cleaned.json"
        out_file.write_text(json.dumps(cleaned, indent=2, ensure_ascii=False) + "\n")
        print_summary(cleaned)
        print(f"  → {out_file}\n")


if __name__ == "__main__":
    main()

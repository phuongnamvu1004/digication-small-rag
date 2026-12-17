# Cleaned format (what ingest reads)

Status: format_version 1, 2026-12-17. Produced by `make clean-data` ([`rag/clean.py`](../rag/clean.py)) from raw scraper output; synthetic data should be written in the same format.

```
output/<program-slug>/                       raw scrape (submissions.json + modules/*.json), never modified
   │  make clean-data   (PROGRAM=<slug> for one program)
   ▼
output-to-ingest/<program-slug>/cleaned.json  one self-contained file per program (gitignored: student text)
   │  make ingest  (to be built)
   ▼
data/rag.db
```

## Structure

```json
{
  "format_version": 1,
  "program": { "slug": "...", "id": "...", "name": "...", "type": "fya", "scraped_at": "..." },
  "questions": [ { "number": 1, "section": "About Me", "text": "..." } ],
  "dropped_portfolio_ids": [ 123 ],
  "portfolios": [
    {
      "portfolio_id": 456, "submission_id": 789,
      "submitter_id": "...", "submitted_at": "...",
      "title": "...", "full_url": "...",
      "scrape_error": null,
      "modules": [
        {
          "module_id": "...", "position": 1, "page": "...",
          "raw_text": "<question>\n<answer>",
          "question": 1, "answer": "<answer>",
          "match": "text", "status": "answered", "note": null
        }
      ]
    }
  ]
}
```

## Fields

**Top level**

| Field | Meaning |
|---|---|
| `format_version` | Ingest should refuse versions it doesn't know |
| `program.type` | Program type slug from [`rag/program_types.py`](../rag/program_types.py), detected from the program slug |
| `questions` | The type's question list (canonical wording). `module.question` refers to `number` here. |
| `dropped_portfolio_ids` | Older portfolios left out by the one-portfolio-per-submission rule |
| `portfolios` | One per submission: the latest portfolio (highest `portfolio_id`) |

**Portfolio**: `portfolio_id`, `submission_id`, `submitter_id`, `submitted_at`, `title`, `full_url` come from `submissions.json`. `scrape_error` is the scraper's error message, `"no modules file"`, or `null`.

**Module**

| Field | Values |
|---|---|
| `module_id`, `page` | From the scrape. `page` contains the student's name. |
| `position` | 1-based order in the portfolio |
| `raw_text` | The scraped text, unchanged, so every split can be checked |
| `question` | Question number, or `null` when unassigned or skipped |
| `answer` | Text with the question stripped; `null` when `empty` or `skipped` |
| `match` | `text`: opens with a known wording of the question. `position`: filled from an unambiguous gap. `none`: kept but unassigned. `null` for skipped modules. |
| `status` | `answered`, `empty` (nothing left after stripping), or `skipped` |
| `note` | Why, when there's something to say (several are joined with `; `): `academic planning`, `after academic planning`, `after the last question`, `repeat of question N`, `title or placeholder`, `out of order`, `heading before question kept in answer`, `question wording slightly edited`, `question wording edited; not stripped` |

**What ingest should load:** modules with `status = "answered"`. Those with a `question` go into per-question queries and reports; those with `question = null` are searchable only.

## Rules applied

See the docstring of `rag/clean.py` and assumptions 1–7 in [ingest-design.md](ingest-design.md). In short: latest portfolio only → match question wordings (exact, then a lightly edited first line, then the first 8 words; also after one short heading line) → skip short one-line titles and placeholders → fill gaps only when the count of modules equals the count of missing questions and both ends are known → stop at Academic Planning → mark empty answers.

## Results on the current scrape

FYA summer 2025: 47 portfolios kept (4 older dropped), 443 modules.

| | Q1 | Q2 | Q3 | Q4 | Q5 | Q6 | Q7 | Q8 | Q9 |
|---|---|---|---|---|---|---|---|---|---|
| Answered | 45 | 45 | 41 | 42 | 45 | 18 | 44 | 44 | 45 |
| Empty | 0 | 0 | 2 | 3 | 0 | 0 | 1 | 1 | 0 |

- Unassigned but kept: 9 modules, all from the one portfolio where every question was deleted.
- Skipped: 45 Academic Planning modules, 9 modules after them (one student's duplicated content), 4 titles or placeholders.
- One Q2 answer appears after Q5 with a heading line; it's assigned and noted `out of order`.
- Two short Q6 modules (an uploaded work's title, and gibberish) are skipped as titles. Q6 isn't queried, so that's accepted.

Checks run on this output (counts only): no stripped answer still starts with a question; every empty module is exactly its question; no repeated boilerplate lines; no identical answers across portfolios; every portfolio has title, URL and submitter.

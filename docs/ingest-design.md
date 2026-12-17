# Ingest design: splitting prompts from answers

Status: open, 2026-12-01. To be worked through in the next sessions. The questions come from [use-cases-for-rag.md](use-cases-for-rag.md); the stack and current schema from [tech-stack.md](tech-stack.md).

The goal: every student answer in the database is tied to the question it answers. Ingest has to recover that from scraped HTML text that students formatted freely. This doc lists what the data looks like, the assumptions ingest will make, the schema changes that follow, and a todo list.

## Why answers must be tied to questions

Two of the FYA use cases, and both micro-internship ones, depend on it:

| Use case | Needs |
|---|---|
| Query portfolios for responses to prompts | Filter answers by question (`prompt_id`) |
| Summary report on students' responses for each question | Group answers by question, **exactly one answer per student** |
| Connect student plans to college resources (Term Objective prompts, About Me prompt 1) | Retrieve answers to specific questions |
| Micro-internships: NACE competency counts and narratives; connections at Oberlin (prompt 2) | Same mechanism, different prompt set |

Searching the text alone isn't enough. A summary of "what students want from Oberlin" has to read every student's answer to Q1, and only that answer.

## Decision: one portfolio per submission

**Each submission keeps only its latest portfolio, the one with the highest `portfolioId`.** A per-question summary must count each student once.

Checked against the current scrape (FYA summer 2025):
- 47 submissions, 51 portfolios, 47 distinct submitters. Every submission belongs to one student.
- 3 submissions have several portfolios (2, 3 and 2). In all 3, the highest `portfolioId` is also the latest `submittedAt`, and every portfolio in a submission has the same submitter.
- After the rule: **47 portfolios, one per student.**

Schema consequence: `portfolios.submission_id` becomes `UNIQUE`. Ingest picks the latest portfolio before inserting, and logs the dropped ones.

## What the modules look like

Ingest matched each module's opening against the 9 FYA questions. Below, a number means the module starts with that question's text, `.` means no recognisable question text, and `R` is the Academic Planning instructions module ("Please refer to the FYA Digital Portfolio resource page…"). These are the 47 kept portfolios:

```
 20x  1 2 3 4 5 7 8 9 R        no module for Q6 (upload)
 19x  1 2 3 4 5 . 7 8 9 R      Q6 present, prompt text not scraped (text around a PDF/video)
  2x  1 2 4 5 7 8 9 R          no module for Q3
  1x  1 2 3 4 5 7 8 9 .        last module has no recognisable text (probably Academic Planning)
  1x  1 2 3 4 5 7 8 9 R 1 2 3 4 5 7 8 9 R   18 modules: whole portfolio appears twice
  1x  1 3 4 5 . . 7 8 9 R      Q2 missing, two modules with no question text
  1x  . . 2 3 4 5 7 8 9 R      two modules with no question text where Q1 should be
  1x  . . . . . . . . .        every question deleted, answers only
  1x  .                        a single module
```

What this tells us:
- **Order holds.** Wherever question text is present, modules follow the question order.
- **Position alone is not reliable.** Q6 has a module in only about half the portfolios, and some portfolios lack Q2 or Q3, so "module N = question N" breaks.
- **Question text, where present, is the reliable anchor.** In 43 of 47 portfolios every question except Q6 is recognisable by its text.

### Question wording varies

The text in the portfolios doesn't always match `use-cases-for-rag.md`. Each question needs all its known wordings, both to recognise it and to strip it from the answer:

| Question | Wording in the data |
|---|---|
| Q3 challenging experience | Also "(in or out of class, **musically or not**)": music students, ~6 portfolios |
| Q4 time outside classes | Also "outside of classes, **practice, or rehearsals**": music students, ~7 |
| Q5 things your advisor should know | Data says "your **academic** advisor" |
| Q9 three goals | Mostly "…**write** three goals…" (~42). The doc's "…**elaborate on** three goals…" appears in ~7 |
| Q6 upload | Prompt text never appears; only text around an embedded file |

## Assumptions ingest will make

Each assumption is a proposal to confirm or change.

1. **Latest portfolio only.** One portfolio per submission: the highest `portfolioId` (see above).
2. **Modules are in question order.** The scraper's module order is the portfolio's order.
3. **Text match first.** A module whose opening matches a known wording of a question (whitespace and case ignored) is assigned to that question. The matched wording is stripped, and the rest is the answer.
4. **Then fill gaps by position.** An unmatched module between two matched ones is assigned only if the gap is unambiguous: the number of unmatched modules equals the number of questions missing between them. Example: one `.` between Q5 and Q7 is Q6.
5. **Otherwise, leave it unassigned.** An ambiguous module gets no question (`prompt_id` NULL). It's kept and searchable, but excluded from per-question reports.
6. **Skip Academic Planning.** The `R` module, and any module after Q9, is skipped.
7. **Skip empty answers.** A module whose text is only the prompt (nothing left after stripping) is recorded as `empty` and gets no chunk.
8. **Q6 is low priority.** Its text is whatever surrounds an uploaded file. It's assigned and stored, but not expected to be useful.
9. **The program type comes from the program slug.** `first-year-advising-…` means FYA. A program that matches no type stops ingest with an error, rather than guessing.

## Open decisions

- [ ] **Duplicated portfolio (18 modules, two full copies):** keep only the first copy of each question? Proposal: yes. The first time a question is matched wins, and later repeats are `skipped`.
- [ ] **Answers-only portfolio (9 modules, no question text):** nothing shows whether it includes Q6 or Academic Planning. Proposal: leave all 9 unassigned. Alternative: assume the most common layout (1–5, 7, 8, 9, Academic Planning).
- [ ] **Single-module portfolio:** store it unassigned, or skip the portfolio?
- [ ] **Two unmatched modules where Q1 should be** (`. . 2 3 …`): the gap before Q2 has one missing question but two modules. Proposal: unassigned under assumption 4. Alternative: treat the last module before Q2 as Q1.
- [ ] **Q9 canonical wording:** should `use-cases-for-rag.md` use "write three goals", the majority wording?
- [ ] **Minimum answer length:** treat very short answers (e.g. under 20 characters) as `empty`?

## Outlook: more FYA programs, more edge cases

Hand-labelling stops scaling once more programs are ingested. The plan is to build the simple version first (assumptions 3–5: text match, gap fill, unassigned) and replace the gap fill later with the steps below. The `modules` table already records the method used per module, so the schema doesn't change.

### 1. Scraper keeps the structure it currently drops

`scraper/portfolio.js` keeps only each Draft.js block's plain text and joins the blocks with `\n`. That loses each block's type (heading, paragraph, list item) and formatting (bold or italic), which may be exactly what marks a template question. If the scraper also saved `blocks: [{ type, bold, text }]` per module, ingest could separate question from answer by structure, whatever the wording.

**Division of work:** the scraper captures the page faithfully, structure included. Ingest interprets it. Program-specific logic (question lists, latest-portfolio rule, skip rules) stays in this repo, because:
- The scraper can't recover deleted questions, missing modules or duplicated content: that's about meaning, not formatting. The 18-module portfolio has 18 distinct module IDs, so the student really duplicated it; it isn't a scraper bug.
- Re-scraping needs SSO and minutes per program. Re-ingesting takes under a second, so interpretation should live where iterating is cheap.
- Decisions will change. `output/` should stay a faithful copy of the page, so changing a decision never requires a re-scrape.
- `digication-web-scraper` is a reusable repo, separate from this project's question sets.

### 2. One alignment instead of rules

> A learned version of steps 2, 3 and 5 (classifier trained on text-matched answers + an order-respecting hidden Markov model), with its costs, is in [ml-module-question-pairing.md](ml-module-question-pairing.md).

Treat each portfolio as aligning its modules, in order, to the program's question slots. Each module/question pair gets a score:
- question text or structure match: near-certain
- answer/question embedding similarity
- known traits, e.g. Q6 being unlike every question

Dynamic programming then finds the best order-respecting assignment. Missing questions, extra modules, duplicates and deleted questions are all handled by the same method. Each module gets a confidence score: the gap between the best and second-best assignment.

### 3. Every ingest measures its own accuracy

Modules that kept their question text are a free labelled set in every program. Hide their labels, run the alignment, and compare, to get a per-program accuracy figure. Ingest's summary reports this plus counts per question (by text, by alignment, low-confidence), and warns when accuracy or the unassigned rate crosses a threshold.

### 4. Catch new question wordings

Keep shared-opening detection as a check: if 5 or more modules share an opening that matches no known wording, warn about a possible new wording. Confirm it, add it to `rag/program_types.py`, and re-run.

### 5. Review queue for low-confidence modules

Modules below a confidence threshold go to review:
- Few: label them by hand in an overrides file, e.g. `overrides/<program>.json` mapping `module_id` to a question. Recorded as `prompt_match = 'manual'`.
- Many: ask the local LLM, giving it the answer plus only the 2–3 questions the order allows. Recorded as `prompt_match = 'llm'` for review.

`prompt_match` values over time: `text`, `position`, `similarity`, `llm`, `manual`, `none`.

## Proposed schema changes

```
program_types 1 ──< prompts 1 ──< prompt_variants
      │                │
programs 1 ──< portfolios 1 ──< modules 1 ──< chunks ── chunks_fts / chunk_vec
                                   └── prompt_id (nullable)
```

| Table | Change | Holds |
|---|---|---|
| `program_types` | new | `type_slug` (`fya`, `microinternship`), `name` |
| `prompts` | redesigned: fixed per type instead of detected from data | `program_type`, `position` (1–9 for FYA), `section` (About Me / Term Objective), canonical `text`. Unique on (`program_type`, `position`). |
| `prompt_variants` | new | other wordings of each prompt, used for matching and stripping |
| `programs` | add `program_type` | foreign key to `program_types` |
| `portfolios` | `submission_id` becomes `UNIQUE` | one portfolio per submission (the latest) |
| `modules` | new | every scraped module of a kept portfolio: `position`, `raw_text`, `prompt_id`, `prompt_match` (`text` / `position` / `none`), `answer`, `status` (`answered` / `empty` / `skipped`) |
| `chunks` | slimmer | `module_id`, `chunk_index`, `text`: answered modules only, split for embedding |

`modules` keeps every decision visible: filter `prompt_match = 'none'` or `status = 'skipped'` in PyCharm to see exactly what ingest couldn't place, and why.

The prompt sets live in the repo in `rag/program_types.py`: each type's prompts, their wordings, the slug rule, and what to skip. Ingest loads them into `program_types`, `prompts` and `prompt_variants`. This replaces the `PROMPT_MIN_SHARED` detection in the current schema.

## Todo

**First: check the HTML**
- [ ] In the browser devtools, compare a template question block with an answer block in a few portfolios: element/block type, bold/italic, class names.
- [ ] If they differ: update `scraper/portfolio.js` to also save `blocks: [{ type, bold, text }]` per module (keep `text` as is), re-scrape, and `git subtree push` the change to the scraper repo.
- [ ] Adjust the matching in this doc to use block structure first, then text.

**Schema (done 2026-12-17: schema_version 2, see [schema.md](schema.md))**
- [x] Add `program_types` and `modules`. Redesign `prompts`, slim `chunks`, add `programs.program_type`, make `portfolios.submission_id` unique. `prompt_variants` dropped to keep it simple: wordings stay in `rag/program_types.py`, only the cleaner needs them.
- [x] Remove `PROMPT_MIN_SHARED` from `rag/config.py` and `.env.example`.
- [x] Bump `SCHEMA_VERSION`. Rebuild with `make reset-db && make db`.
- [x] Point the schema section in `tech-stack.md` to `schema.md`.

**Prompt sets**
- [ ] Create `rag/program_types.py` with the FYA type: 9 prompts in order, sections, all wordings from the table above, slug rule `first-year-advising-*`, and the Academic Planning skip rule.
- [ ] Decide the Q9 canonical wording, and update `use-cases-for-rag.md` if needed.
- [ ] Add the micro-internship type (4 prompts) once a micro-internship program is scraped and its wordings are checked.

**Cleaning (`make clean-data`, done 2026-12-17: `rag/clean.py`, format in [cleaned-format.md](cleaned-format.md))**
- [x] Choose the latest portfolio per submission, and log the dropped ones.
- [x] Match modules to prompts: text match (assumption 3), then gap fill (assumption 4), else unassigned.
- [x] Strip matched prompt text, and mark `empty` and `skipped` modules.
- [x] FYA prompt list with wordings in `rag/program_types.py` (micro-internship drafted, unverified).
- Open decisions resolved by the implementation: duplicated portfolio → second copy skipped (it follows the Academic Planning module); answers-only and single-module portfolios → unassigned; `. . 2 3 …` → unassigned. Still open: Q9 canonical wording in `use-cases-for-rag.md`, minimum answer length.

**Ingest (`make ingest`, reads `output-to-ingest/`)**
- [ ] Write `programs`, `portfolios`, `modules` and `chunks`. The keyword index fills itself via triggers.
- [ ] Make re-runs safe: re-ingesting a program replaces its rows, and deletes the `chunk_vec` rows of removed chunks.
- [ ] Print a summary at the end: per question, how many answers were matched by text, matched by position, empty, plus how many modules were unassigned.

**Check the result**
- [ ] On the current scrape, expect 47 portfolios. Q1–Q5 and Q7–Q9 should be close to 47 answers each, Q6 ~19, plus a handful unassigned.
- [ ] Spot-check the unassigned and gap-filled modules in PyCharm.
- [ ] Resolve the open decisions above, then re-run.

**Then**
- [ ] `make embed`, and `make all` (db → ingest → embed).

**Later (outlook, before the next FYA program)**
- [ ] Accuracy test: on text-matched modules, hide labels and measure how well similarity recovers them, with and without the order constraint.
- [ ] Replace gap fill with the order-respecting alignment, and add a confidence score per module.
- [ ] Per-program accuracy report and warning thresholds in the ingest summary.
- [ ] New-wording detection warning.
- [ ] Overrides file for manual labels; optional LLM pass on low-confidence modules.

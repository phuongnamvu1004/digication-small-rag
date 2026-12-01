# Benchmarks

A record of the run-time optimizations. Add a new section for each one.

## Common setup

- **Machine:** Apple M1 Pro, 8 cores, 16 GB RAM, macOS 26.6.2 (also running other apps during tests)
- **Runtime:** Node v20.19.3, Playwright 1.64.1 (headless Chromium)
- **Program:** `first-year-advising-portfolio-summer-2025`: 47 submissions, 51 portfolios
- **Timings come from the run log:**
  - **Steps 4–5:** the `Looked up N submissions in Xs` line (logged from section 2 onwards).
  - **Step 6:** the `Saved N files ... in Xs` line, covering opening every portfolio and saving its modules.
  - **Total:** the `Total time` line, covering login check, API steps 1–5, and step 6.

Pipeline steps, for reference:

| Step | What | How |
|---|---|---|
| 1–3 | List programs, look up the program, list submission IDs | A few GraphQL calls |
| 4–5 | Get each submission's portfolio(s) and `fullUrl` | 2 GraphQL calls per submission, with a 200 ms pause before each (one after another until section 2) |
| 6 | Open each portfolio and extract module text | Headless browser page load per portfolio |

---

## 1. Parallel workers for step 6 (2026-11-12)

**Change:** step 6 used to open portfolios one at a time in a single tab. It now runs a pool of N tabs (`--workers`, default 5). The tabs share one logged-in browser context and take portfolios from a shared queue. Steps 1–5 are unchanged.

**Baseline:** commit `679f64d`, with step 6 effectively at 1 worker.

**Method:**
- One run per worker count, back to back, with the same program and session.
- `npm start -- -w <n>`

**Results:**

| Workers | Step 6 | Speed-up (step 6) | Total run | Speed-up (total) | Errors |
|---|---|---|---|---|---|
| 1 (baseline) | 138.2 s | 1.0× | 176.9 s | 1.0× | 0 |
| 3 | 45.5 s | 3.0× | 84.9 s | 2.1× | 0 |
| 5 | 28.4 s | 4.9× | 67.4 s | 2.6× | 0 |
| 8 | 19.0 s | 7.3× | 56.8 s | 3.1× | 0 |

**Correctness:** the `modules/` output is byte-for-byte identical for 1, 5 and 8 workers (`diff -rq`).

**Observations:**
- **Step 6 scales almost linearly up to 8 workers.**
  - About 2.7 s per portfolio at 1 worker.
  - About 0.37 s per portfolio at 8 workers.
  - No plateau yet, so step 6 is dominated by waiting (network and page load), not by local CPU or server throughput.
- **Steps 1–5 take a constant ~38 s** (total minus step 6), which matches about 94 sequential API calls with a 200 ms pause each.
  - At 8 workers this is about 67% of the total run, so it's now the main cost.
- **The total speed-up is capped by steps 1–5.** At 8 workers, even an instant step 6 would leave the run at about 38 s.
- **Default kept at 5 workers.** 5 → 8 saves only about 9 s, and 5 puts less load on Digication's server.

**Caveats:**
- Single runs only, so expect a few seconds of variation from network speed.
- Worker counts above 8 weren't tested.
- Every run loads each portfolio once, so the 4 runs added about 200 page views to students' portfolios.

### Big programs run results
- ic-digital-portfolio-review: 113 submissions, 199 portfolios, 8 workers
  - Step 6: 459.9s = 7 mins 40 s
  - Total: 588.6s = 9 mins 49 s
- ic-digital-portfolio-review: 113 submissions, 199 portfolios, 16 workers
  - Step 6: 357.0s = 5 mins 57 s
  - Total: 480.0s = 8 mins 0 s

---

## 2. Parallel workers for steps 4–5, shared pool (2026-11-17)

**Change:**
- Steps 4–5 used to look up submissions one at a time. They now run on the same worker pool as step 6.
- The pool is a reusable `runPool` in `pool.js`. Both steps use it with the same `--workers` value.
- **One job = one submission.** Its 2 calls still run in order, and each worker keeps the 200 ms pause before each call.
- An expired session (HTTP 401/403) now stops all workers at once.
- The `--workers` maximum is lowered from 16 to 10.

**Baseline:** commit `89c608e` (section 1). The 1-worker run below matches its behavior for steps 4–5.

**Method:** same as section 1. One run per worker count, back to back, with `npm start -- -w <n>`.

**Results:**

| Workers | Steps 4–5 | Speed-up (4–5) | Step 6 | Total run | Speed-up (total) | Errors |
|---|---|---|---|---|---|---|
| 1 | 38.1 s | 1.0× | 154.0 s | 193.3 s | 1.0× | 0 |
| 3 | 12.5 s | 3.0× | 49.3 s | 62.8 s | 3.1× | 0 |
| 5 | 7.5 s | 5.1× | 29.9 s | 38.4 s | 5.0× | 0 |
| 8 | 4.9 s | 7.8× | 21.0 s | 27.1 s | 7.1× | 0 |

Compared with section 1 at the same worker count, the total run went:
- **5 workers:** 67.4 s → 38.4 s (1.8× faster)
- **8 workers:** 56.8 s → 27.1 s (2.1× faster)

**Correctness:** for 3, 5 and 8 workers, the outputs match the 1-worker run exactly:
- `submission-ids.json`
- `submissions.json` (ignoring `scrapedAt`), in the same submission order
- every file in `modules/`

**Observations:**
- **Steps 4–5 scale almost linearly up to 8 workers.**
  - About 0.8 s per submission at 1 worker (2 calls of ~0.4 s each, half of which is the 200 ms pause).
  - About 0.1 s per submission at 8 workers.
- **Step 6 is now about 75–80% of the run again,** and steps 1–3 take only about 1 s. Further gains have to come from step 6 itself, not from more parallelism elsewhere.
- **The total speed-up now tracks the worker count.** With both slow steps parallel, the total sped up 7.1× at 8 workers, against 3.1× in section 1.
- **Projection for `ic-digital-portfolio-review`:** steps 1–5 took about 125 s there (total minus step 6). At 5–8 workers that should drop to roughly 15–25 s. Not measured yet.

**Caveats:**
- Single runs only. The 1-worker step 6 time (154.0 s, against 138.2 s in section 1) shows about 10% run-to-run variation.
- All 4 runs include step 6, so they added about 200 more page views to students' portfolios.

---

## Next candidates

- **Shorten the per-page wait in step 6:** stop waiting up to 10 s for the network to go quiet once the module count is stable.
- **Block unneeded resources in step 6:** images, fonts, media, analytics, and optionally `TrackPortfolioPageView`. Also lowers memory per tab, which matters at high worker counts.
- **Reuse unchanged portfolios** from the previous run folder, using the portfolio's `updatedAt`.
- **Batch API lookups with GraphQL aliases** (several submissions per request), if steps 4–5 ever matter again on very large programs.

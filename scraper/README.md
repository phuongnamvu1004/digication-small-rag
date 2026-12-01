# Digication Web Scraper

Collects submissions, portfolio URLs and portfolio module text from an Oberlin Digication program. It uses Digication's GraphQL API with a session from a manual SSO login.

## Setup

```bash
npm install
npx playwright install chromium
cp .env.example .env    # optional: only needed to change settings such as OUTPUT_DIR
```

## Usage

```bash
npm start                                    # default program: first-year-advising-portfolio-summer-2025
npm start -- --program <slug-or-url>         # another program (short: -p)
npm start -- --login                         # log in via SSO again first (short: -l)
npm start -- -l -p <slug-or-url>             # both
npm start -- --workers 8                     # parallel workers for lookups and scraping (short: -w, default 5, max 10)
npm start -- --help                          # list options
```

Options must come after `--`; otherwise npm treats them as its own options. A bare slug also works without `--`: `npm start <slug>`.

**Logging in:** on the first run, or with `--login`, a browser opens. Complete the Oberlin SSO login (including Duo), then press Enter in the terminal. The session is saved to `auth/state.json` and reused until it expires.

Steps:

1. `ListMyPrograms`: lists the programs that are currently active.
2. `GetProgramByURL`: looks up the program ID from its slug.
3. `ListProgramSubmissions`: gets every submission ID, a page at a time.
4. `ListUserAssignmentSubmissionsForProgramSubmission`: gets the portfolio ID(s) for each submission.
5. `GetPortfolio`: gets each portfolio's `fullUrl`.
6. Opens each portfolio in a headless browser and saves the text of every module (`div[id^="module-"]`).

Each program is saved to one folder, `<OUTPUT_DIR>/<program-slug>/`, and every run replaces it. `OUTPUT_DIR` defaults to `output/` (see [Configuration](#configuration)). A run writes into a hidden `.<program-slug>.partial/` folder and swaps it in only when it finishes, so a failed run leaves the previous scrape untouched (the partial folder is cleared on the next run). Each program folder contains:

- `submission-ids.json`: the list of submission IDs.
- `submissions.json`: each submission with its portfolio ID, title, and `fullUrl`.
- `modules/<submissionId>.json`: one file per student, with `modules: [{ page, moduleId, text }]`.
  `text` is the whole module (prompt and answer together), with one line per paragraph.
  A submission with several portfolios gets `<submissionId>-<portfolioId>.json`.

## Configuration

Settings are read from `.env` in the `web-scraper` folder. Copy `.env.example` to start. `.env` is not committed, and it's optional.

| Variable | Default | Meaning |
|---|---|---|
| `OUTPUT_DIR` | `output` | Where program folders are saved. Absolute, or relative to the `web-scraper` folder. |

- A variable set in the shell takes precedence over `.env`, which is handy for a one-off run: `OUTPUT_DIR=/tmp/test npm start`.
- All paths (`OUTPUT_DIR`, `auth/`, `.env`) are resolved from the `web-scraper` folder, not from the folder you run the command in.
- **Safety check:** the output contains student records. If `OUTPUT_DIR` is inside a git repository that doesn't ignore it, the scraper stops before writing anything. The check runs in whichever repository contains the folder, so it also covers a parent repo.
- Avoid cloud-synced or shared folders (iCloud, Dropbox, shared drives) for `OUTPUT_DIR`.

### Using this repo as a git subtree

When this repo lives inside a bigger one (e.g. `bigger-repo/web-scraper`):

- This repo's `.gitignore` still applies inside `web-scraper/`, so `web-scraper/output/`, `auth/` and `.env` stay ignored.
- `OUTPUT_DIR` can point outside `web-scraper/`, e.g. `OUTPUT_DIR=../scrapes` for `bigger-repo/scrapes`. If that folder is inside the bigger repo, **add it to the bigger repo's `.gitignore`**, or the scraper will refuse to write there.
- Ignored files (`output/`, `auth/`, `.env`) are never part of commits, so `git subtree push`/`pull` doesn't move them.
- The scraper reads only `web-scraper/.env`, so a `.env` at the bigger repo's root doesn't affect it.

## Code layout

- `index.js`: login, the API calls in order, and writing the output files.
- `queries.js`: the GraphQL queries.
- `portfolio.js`: opens portfolio pages and extracts module text.
- `pool.js`: `runPool`, the worker pool used by steps 4–5 and step 6.

## Notes

- `auth/` holds your session cookies and the output folder contains student data. Both are gitignored by default, so keep it that way.
- Digication logs each portfolio visit as a page view.
- If requests start failing or redirecting to login, run `npm start -- --login`.

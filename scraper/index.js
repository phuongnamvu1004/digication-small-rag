import { chromium, request } from "playwright";
import { spawnSync } from "node:child_process";
import { existsSync, realpathSync } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import readline from "node:readline/promises";
import { parseArgs } from "node:util";
import * as queries from "./queries.js";
import { scrapePortfolio } from "./portfolio.js";
import { runPool } from "./pool.js";

const BASE = "https://oberlin.digication.com";
const KAMS_API = `${BASE}/srvs/kams-api/graphql`; // programs & submissions
const CAMPUS_API = `${BASE}/srvs/campus-api/graphql`; // portfolios
// Paths are resolved from this script's folder, not the shell's current folder, so they stay
// the same however the script is started (e.g. from a parent repo that includes it as a subtree).
const SCRIPT_DIR = import.meta.dirname;

// Optional settings from .env (see .env.example). Variables already set in the shell take precedence.
try {
  process.loadEnvFile(path.join(SCRIPT_DIR, ".env"));
} catch (err) {
  if (err.code !== "ENOENT") throw err;
}

const AUTH_FILE = path.join(SCRIPT_DIR, "auth/state.json");
// OUTPUT_DIR may be absolute or relative to this script's folder; defaults to ./output.
const OUT_DIR = path.resolve(SCRIPT_DIR, process.env.OUTPUT_DIR || "output");
const PAGE_SIZE = 50;
const DELAY_MS = 200; // pause before each API call, per worker, to go easy on the server

const DEFAULT_PROGRAM = "first-year-advising-portfolio-summer-2025";
const DEFAULT_WORKERS = 5;
const MAX_WORKERS = 10;
const USAGE = `Usage: npm start -- [options] [program-slug-or-url]

Options:
  -p, --program <slug-or-url>  program to scrape (default: ${DEFAULT_PROGRAM})
  -l, --login                  log in via SSO again before scraping
  -w, --workers <n>            parallel workers for submission lookups and portfolio
                               scraping, 1-${MAX_WORKERS} (default: ${DEFAULT_WORKERS})
  -h, --help                   show this help

Note: npm needs "--" before options, e.g. npm start -- --login -p <slug>`;

let options;
try {
  options = parseArgs({
    options: {
      program: { type: "string", short: "p" },
      login: { type: "boolean", short: "l", default: false },
      workers: { type: "string", short: "w", default: String(DEFAULT_WORKERS) },
      help: { type: "boolean", short: "h", default: false },
    },
    allowPositionals: true, // a bare slug also works: npm start <slug>
  });
} catch (err) {
  console.error(`${err.message}\n\n${USAGE}`);
  process.exit(1);
}
if (options.values.help) {
  console.log(USAGE);
  process.exit(0);
}

const FORCE_LOGIN = options.values.login;
const WORKERS = Number(options.values.workers);
if (!Number.isInteger(WORKERS) || WORKERS < 1 || WORKERS > MAX_WORKERS) {
  console.error(`--workers must be a whole number from 1 to ${MAX_WORKERS}, got "${options.values.workers}"\n\n${USAGE}`);
  process.exit(1);
}
const programArg = options.values.program ?? options.positionals[0] ?? DEFAULT_PROGRAM;
// Accept either the slug or a full /app/p/<slug>/... URL.
const PROGRAM_SLUG = programArg.match(/\/app\/p\/([^/]+)/)?.[1] ?? programArg;

// Each program has one folder, replaced by every run. A run writes into a hidden ".partial" folder
// and swaps it in only after it finishes, so a failed run leaves the previous scrape untouched
// and files from the previous scrape (e.g. a removed portfolio) never linger.
const START = new Date();
const PROGRAM_DIR = path.join(OUT_DIR, PROGRAM_SLUG);
const RUN_DIR = path.join(OUT_DIR, `.${PROGRAM_SLUG}.partial`);
const OLD_DIR = path.join(OUT_DIR, `.${PROGRAM_SLUG}.old`);
// Shorter paths in the log when the output folder is inside this project.
const label = (dir) => (dir.startsWith(SCRIPT_DIR + path.sep) ? path.relative(SCRIPT_DIR, dir) : dir);
const RUN_LABEL = label(RUN_DIR);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const secondsSince = (t) => ((Date.now() - t) / 1000).toFixed(1);

async function login() {
  const browser = await chromium.launch({ headless: false });
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto(`${BASE}/app/p/${PROGRAM_SLUG}`);

  const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
  await rl.question(
    "\n>>> Complete the Oberlin SSO login in the browser window.\n" +
      ">>> When you can see the program page, press Enter here... "
  );
  rl.close();

  await fs.mkdir(path.dirname(AUTH_FILE), { recursive: true });
  await context.storageState({ path: AUTH_FILE });
  await browser.close();
  console.log(`Session saved to ${AUTH_FILE}\n`);
}

async function createClient() {
  const api = await request.newContext({
    storageState: AUTH_FILE,
    extraHTTPHeaders: {
      accept: "application/graphql-response+json,application/json;q=0.9",
      "apollo-require-preflight": "true",
      origin: BASE,
    },
  });

  async function gql(endpoint, query, variables) {
    const operationName = query.match(/query (\w+)/)[1];
    await sleep(DELAY_MS);
    const res = await api.post(endpoint, { data: { operationName, query, variables } });
    const json = await res.json().catch(() => null);
    // Digication reports an expired session as HTTP 200 with an UNAUTHENTICATED error, not as 401/403.
    const unauthenticated = json?.errors?.some((e) => e.extensions?.code === "UNAUTHENTICATED");
    if (res.status() === 401 || res.status() === 403 || unauthenticated) {
      // Fatal: stops every worker instead of failing each remaining submission one by one.
      throw Object.assign(
        new Error(`${operationName}: not logged in (session expired?). Run: npm start -- --login`),
        { fatal: true }
      );
    }
    if (!res.ok() || !json || json.errors) {
      throw new Error(`${operationName}: HTTP ${res.status()} ${JSON.stringify(json?.errors ?? json).slice(0, 300)}`);
    }
    return json.data;
  }

  return { gql, dispose: () => api.dispose() };
}

// Scraped data contains student records, so refuse to write it anywhere git could commit it.
// `git check-ignore` is run from the output folder's own location, so it checks whichever repo
// contains that folder: this one, a parent repo that includes this one as a subtree, or none.
function assertOutputIgnoredByGit(dir) {
  let existing = dir; // the folder may not exist yet; start from its nearest existing parent
  while (!existsSync(existing)) existing = path.dirname(existing);
  const realExisting = realpathSync(existing);
  const target = path.join(realExisting, path.relative(existing, dir)) + path.sep;

  const { status, error } = spawnSync("git", ["-C", realExisting, "check-ignore", "-q", target]);
  if (error || status === 0 || status === 128) return; // git not installed, ignored, or not inside a repo
  throw new Error(
    `Output folder ${dir} is inside a git repository but not ignored by its .gitignore.\n` +
      `Add it to that repository's .gitignore, or set OUTPUT_DIR in .env to another folder.`
  );
}

async function main() {
  assertOutputIgnoredByGit(OUT_DIR);

  const haveSession = await fs.access(AUTH_FILE).then(() => true, () => false);
  if (FORCE_LOGIN || !haveSession) await login();

  // Clear leftovers from an earlier run that failed or was interrupted.
  await fs.rm(RUN_DIR, { recursive: true, force: true });
  await fs.rm(OLD_DIR, { recursive: true, force: true });
  await fs.mkdir(RUN_DIR, { recursive: true });
  console.log(`Saving this run to ${RUN_DIR}/ (moved to ${PROGRAM_DIR}/ when it finishes)`);

  const { gql, dispose } = await createClient();
  try {
    // 1. Programs currently active for this user (for reference).
    const now = new Date().toISOString();
    const { listMyPrograms } = await gql(KAMS_API, queries.listMyPrograms, {
      limit: 100,
      offset: 0,
      filter: [{ strategy: "ALL_OF", filter: { startDate: { lte: now }, endDate: { gte: now } } }],
    });
    console.log(`Current programs: ${listMyPrograms.totalCount}`);

    // 2. Resolve the program slug to its ID.
    const { getProgramByURL: program } = await gql(KAMS_API, queries.getProgramByURL, { url: PROGRAM_SLUG });
    if (!program) throw new Error(`No program found for "${PROGRAM_SLUG}"`);
    console.log(`Program: ${program.name} (${program.id}), ${program.numSubmissions} submissions`);

    // 3. Page through all program submission IDs.
    const submissionIds = [];
    for (let offset = 0; ; offset += PAGE_SIZE) {
      const { listProgramSubmissions: page } = await gql(KAMS_API, queries.listProgramSubmissions, {
        programId: program.id,
        limit: PAGE_SIZE,
        offset,
      });
      submissionIds.push(...page.nodes.map((n) => n.id));
      if (!page.pageInfo.hasNextPage || page.nodes.length === 0) break;
    }
    await fs.writeFile(path.join(RUN_DIR, "submission-ids.json"), JSON.stringify(submissionIds, null, 2));
    console.log(`Saved ${submissionIds.length} submission IDs to ${RUN_LABEL}/submission-ids.json`);

    // 4 + 5. For each submission: find its portfolio(s), then fetch each portfolio's URL.
    console.log(`\nLooking up ${submissionIds.length} submissions with ${Math.min(WORKERS, submissionIds.length)} workers`);
    const lookupStart = Date.now();
    const submissions = await runPool(submissionIds, {
      workers: WORKERS,
      handle: (submissionId) => lookUpSubmission(gql, submissionId),
      describe: (submissionId, r) =>
        `${submissionId}: ${r.error ?? `${r.portfolios.length} portfolio${r.portfolios.length === 1 ? "" : "s"}`}`,
    });
    console.log(`Looked up ${submissions.length} submissions in ${secondsSince(lookupStart)}s`);

    const output = {
      scrapedAt: new Date().toISOString(),
      program,
      currentPrograms: listMyPrograms.nodes,
      submissions,
    };
    await fs.writeFile(path.join(RUN_DIR, "submissions.json"), JSON.stringify(output, null, 2));
    console.log(`\nSaved ${RUN_LABEL}/submissions.json`);

    await saveAllModules(submissions);
  } finally {
    await dispose();
  }
  await replaceProgramDir();
  console.log(`Total time: ${secondsSince(START.getTime())}s`);
}

// Swap the finished run in for the previous scrape. The old folder is moved aside first rather
// than deleted, so if the second rename fails the previous scrape can still be recovered.
async function replaceProgramDir() {
  const hadPrevious = existsSync(PROGRAM_DIR);
  if (hadPrevious) await fs.rename(PROGRAM_DIR, OLD_DIR);
  await fs.rename(RUN_DIR, PROGRAM_DIR);
  if (hadPrevious) await fs.rm(OLD_DIR, { recursive: true, force: true });
  console.log(`\n${hadPrevious ? "Replaced" : "Saved"} ${label(PROGRAM_DIR)}/`);
}

// 4 + 5 for one submission. Non-fatal errors are recorded on the entry so one bad
// submission doesn't stop the run; fatal ones (expired session) propagate and stop the pool.
async function lookUpSubmission(gql, submissionId) {
  const entry = { submissionId, portfolios: [] };
  try {
    const { listUserAssignmentSubmissionsForProgramSubmission: items } = await gql(
      KAMS_API,
      queries.listAssignmentSubmissions,
      { programSubmissionId: submissionId }
    );
    for (const item of items) {
      if (item.__typename !== "PortfolioSubmission") continue;
      const { getPortfolio: portfolio } = await gql(CAMPUS_API, queries.getPortfolio, { id: item.portfolioId });
      entry.portfolios.push({
        assignmentSubmissionId: item.id,
        submitterId: item.submitterId,
        submittedAt: item.createdAt,
        portfolioId: item.portfolioId,
        title: portfolio?.title ?? null,
        fullUrl: portfolio?.fullUrl ?? null,
      });
    }
  } catch (err) {
    if (err.fatal) throw err;
    entry.error = err.message;
  }
  return entry;
}

// 6. Open each portfolio and save its module texts, one file per portfolio.
// Each worker has its own tab; all tabs share one logged-in browser context.
async function saveAllModules(submissions) {
  const modulesDir = path.join(RUN_DIR, "modules");
  await fs.mkdir(modulesDir, { recursive: true });

  const jobs = submissions.flatMap(({ submissionId, portfolios }) =>
    portfolios
      .filter((p) => p.fullUrl)
      // A submission with several portfolios gets one file per portfolio.
      .map((portfolio) => ({ submissionId, portfolio, multiple: portfolios.length > 1 }))
  );
  console.log(`\nScraping ${jobs.length} portfolios with ${Math.min(WORKERS, jobs.length)} workers`);
  const stepStart = Date.now();

  const browser = await chromium.launch();
  const context = await browser.newContext({ storageState: AUTH_FILE });
  try {
    await runPool(jobs, {
      workers: WORKERS,
      setup: async () => ({ page: await context.newPage() }),
      teardown: (ctx) => ctx.page.close().catch(() => {}),
      handle: async ({ submissionId, portfolio, multiple }, ctx) => {
        const result = {
          submissionId,
          portfolioId: portfolio.portfolioId,
          title: portfolio.title,
          fullUrl: portfolio.fullUrl,
          modules: [],
        };
        try {
          result.modules = await scrapePortfolio(ctx.page, portfolio.fullUrl);
        } catch (err) {
          result.error = err.message.split("\n")[0];
          // Start this worker's next job on a fresh tab in case this one is stuck or crashed.
          await ctx.page.close().catch(() => {});
          ctx.page = await context.newPage();
        }
        const name = multiple ? `${submissionId}-${portfolio.portfolioId}` : `${submissionId}`;
        await fs.writeFile(path.join(modulesDir, `${name}.json`), JSON.stringify(result, null, 2));
        return result;
      },
      describe: ({ submissionId, portfolio, multiple }, r) =>
        `${multiple ? `${submissionId} (portfolio ${portfolio.portfolioId})` : submissionId}: ` +
        (r.error ?? `${r.modules.length} modules`),
    });
  } finally {
    await browser.close();
  }
  console.log(`Saved ${jobs.length} files to ${RUN_LABEL}/modules/ in ${secondsSince(stepStart)}s`);
}

main().catch((err) => {
  console.error(err.message);
  process.exit(1);
});

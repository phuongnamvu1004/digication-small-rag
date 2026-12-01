// Runs `handle` over `items` with a fixed number of concurrent workers.
//
// Workers take the next item from a shared queue, so a slow item only holds up its own worker.
// JavaScript runs one callback at a time, so the shared counters need no locks.
//
// - setup():         per-worker resources (e.g. a browser tab), passed to handle as `ctx`
// - handle(item, ctx): does the work for one item and returns its result
// - teardown(ctx):   releases the worker's resources, even after an error
// - describe(item, result): text for the progress line, printed as "[done/total] text"
//
// Results are returned in the same order as `items`, whatever order they finish in.
// A thrown error is stored as { error } for that item, unless it has `fatal: true`
// (e.g. an expired session): then all workers stop taking new items and runPool rethrows it.
export async function runPool(items, { workers, handle, setup, teardown, describe }) {
  const results = new Array(items.length);
  let next = 0;
  let done = 0;
  let fatalError = null;

  async function worker() {
    const ctx = setup ? await setup() : {};
    try {
      while (next < items.length && !fatalError) {
        const i = next++;
        try {
          results[i] = await handle(items[i], ctx);
        } catch (err) {
          if (err.fatal) {
            fatalError = err;
            break;
          }
          results[i] = { error: err.message.split("\n")[0] };
        }
        console.log(`[${++done}/${items.length}] ${describe(items[i], results[i])}`);
      }
    } finally {
      if (teardown) await teardown(ctx);
    }
  }

  await Promise.all(Array.from({ length: Math.min(workers, items.length) }, worker));
  if (fatalError) throw fatalError;
  return results;
}

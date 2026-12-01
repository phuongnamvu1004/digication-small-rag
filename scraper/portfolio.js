// Extracts the text of every module from rendered Digication portfolio pages.

// Navigates and waits for the portfolio's modules to render. "networkidle" alone can hang
// on pages with long-lived requests, so wait for the modules themselves instead.
async function openPage(page, url) {
  await page.goto(url, { waitUntil: "domcontentloaded", timeout: 60_000 });
  await page.waitForSelector('div[id^="module-"]', { timeout: 30_000 }).catch(() => {});
  await page.waitForLoadState("networkidle", { timeout: 10_000 }).catch(() => {});
}

// Loads a portfolio (all of its pages) and returns [{ page, moduleId, text }] for every text module.
export async function scrapePortfolio(page, url) {
  await openPage(page, url);

  // fullUrl redirects to the first page; other pages are linked as /<portfolio-slug>/<page>.
  const pageUrls = await page.evaluate(() => {
    const slug = location.pathname.split("/")[1];
    const links = [...document.querySelectorAll(`a[href^="/${slug}/"]`)].map((a) => new URL(a.href).href);
    return [...new Set([location.href, ...links])];
  });

  const modules = [];
  for (const [i, pageUrl] of pageUrls.entries()) {
    if (i > 0) await openPage(page, pageUrl);
    const pageModules = await page.evaluate(() =>
      [...document.querySelectorAll('div[id^="module-"]')]
        .map((module) => ({
          moduleId: module.id.replace("module-", ""),
          // Each Draft.js block is one paragraph; its text spans are joined in place so a
          // sentence with a bold/italic word isn't split across lines. Empty paragraphs are dropped.
          text: [...module.querySelectorAll('[data-block="true"]')]
            .map((block) => block.textContent.trim())
            .filter(Boolean)
            .join("\n"),
        }))
        .filter((m) => m.text)
    );
    const pagePath = new URL(pageUrl).pathname;
    modules.push(...pageModules.map((m) => ({ page: pagePath, ...m })));
  }
  return modules;
}

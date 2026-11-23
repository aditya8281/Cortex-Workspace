// Browser check of the new Memory page: render, search, delete.
const { chromium } = require("/home/adi/.npm/_npx/9833c18b2d85bc59/node_modules/playwright");

const BASE = "http://localhost:3000";
const USER = "e2e_qa_20261123";
const PASS = "QaTest!20261123x";

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: "/home/adi/.cache/puppeteer/chrome/linux-150.0.7871.24/chrome-linux64/chrome",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  const errors = [];
  page.on("console", (m) => m.type() === "error" && errors.push(m.text().slice(0, 200)));
  page.on("response", (r) => r.status() >= 400 && errors.push(`HTTP ${r.status()} ${r.url().replace(BASE, "")}`));

  await page.goto(`${BASE}/auth`, { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1200);
  await page.fill('input[name="username"], input[type="text"]', USER);
  await page.fill('input[name="password"], input[type="password"]', PASS);
  await Promise.all([page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}), page.click('button[type="submit"]')]);
  await page.waitForTimeout(1500);

  // ── Memory page ────────────────────────────────────────────────
  await page.goto(`${BASE}/memory`, { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const memText = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("MEMORY PAGE:", memText.slice(0, 700));
  console.log("has 'Coming soon':", memText.includes("Coming soon"));
  console.log("has learned entries:", /roses|lilies|postgres|rust|cats|bullet/i.test(memText));
  console.log("errors:", errors.slice(0, 5));

  // ── delete the first memory row ────────────────────────────────
  const before = errors.length;
  const del = await page.$("button[aria-label^='Delete']");
  if (del) {
    await del.click();
    await page.waitForTimeout(2500);
    const after = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("after delete, page still renders:", after.slice(0, 120));
  } else {
    console.log("no delete button found");
  }
  console.log("delete-time errors:", errors.slice(before, before + 5));

  // ── search ─────────────────────────────────────────────────────
  const input = await page.$("input[placeholder*='Search memory']");
  if (input) {
    await input.fill("roses");
    await page.press("input[placeholder*='Search memory']", "Enter");
    await page.waitForTimeout(2500);
    const res = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("SEARCH 'roses' shows:", res.includes("rose") || res.includes("Rose"));
  }

  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

// Browser-driven frontend validation: login, navigate every route, collect errors.
const path = "/home/adi/.npm/_npx/9833c18b2d85bc59/node_modules/playwright";
const { chromium } = require(path);

const BASE = "http://localhost:3000";
const USER = "e2e_qa_20261123";
const PASS = "QaTest!20261123x";

const ROUTES = [
  "/", "/chat", "/agents", "/memory", "/knowledge", "/models", "/execution",
  "/awareness", "/cognition", "/intelligence", "/developer", "/privacy",
  "/settings", "/system", "/tasks", "/scheduler", "/notifications", "/search",
  "/vault", "/notes", "/docs", "/compare", "/apps", "/marketplace",
];

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: "/home/adi/.cache/puppeteer/chrome/linux-150.0.7871.24/chrome-linux64/chrome",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();

  const consoleErrors = [];
  const netFails = [];
  page.on("console", (m) => {
    if (m.type() === "error") consoleErrors.push(m.text().slice(0, 220));
  });
  page.on("response", (r) => {
    if (r.status() >= 400) netFails.push(`${r.status()} ${r.url().replace(BASE, "")}`);
  });

  // ── login through the real UI ───────────────────────────────────
  await page.goto(`${BASE}/auth`, { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1500);
  const inputs = await page.$$("input");
  console.log(`AUTH PAGE: ${inputs.length} inputs`);
  await page.fill('input[name="username"], input[type="text"]', USER);
  await page.fill('input[name="password"], input[type="password"]', PASS);
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(2500);
  console.log(`AFTER LOGIN url=${page.url()}`);
  const bodyText = await page.textContent("body").catch(() => "");
  console.log(`LOGIN VISIBLE: ${bodyText.slice(0, 160).replace(/\s+/g, " ")}`);

  // ── walk every route ────────────────────────────────────────────
  const results = [];
  for (const route of ROUTES) {
    consoleErrors.length = 0;
    netFails.length = 0;
    let status = "?";
    try {
      const resp = await page.goto(`${BASE}${route}`, { waitUntil: "domcontentloaded", timeout: 90000 });
      status = resp ? resp.status() : "null";
    } catch (e) {
      status = "ERR";
    }
    await page.waitForTimeout(2200);
    const text = (await page.textContent("body").catch(() => "")) || "";
    const meaningful = text.replace(/\s+/g, " ").trim();
    results.push({
      route,
      status,
      len: meaningful.length,
      errors: consoleErrors.slice(0, 2),
      net: netFails.slice(0, 3),
      snippet: meaningful.slice(0, 90),
    });
    console.log(
      `${route.padEnd(16)} status=${status} len=${String(meaningful.length).padEnd(6)} ` +
      `net=${JSON.stringify(netFails.slice(0, 2))} console=${JSON.stringify(consoleErrors.slice(0, 1))}`
    );
  }

  console.log("\n=== PAGE SNIPPETS ===");
  for (const r of results) console.log(`${r.route}: ${r.snippet}`);

  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

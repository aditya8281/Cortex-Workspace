// Measure the cost of switching tabs: wall time per switch and the number of
// API calls each switch triggers.
const { chromium } = require("/home/adi/.npm/_npx/9833c18b2d85bc59/node_modules/playwright");
const BASE = process.env.CORTEX_E2E_BASE || "http://localhost:3001";
const USER = process.env.CORTEX_E2E_USER || "e2e_qa_20261124";
const PASS = process.env.CORTEX_E2E_PASS || "QaTest!20261124x";

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: "/home/adi/.cache/puppeteer/chrome/linux-150.0.7871.24/chrome-linux64/chrome",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();

  let calls = [];
  page.on("request", (r) => {
    if (r.url().includes("/api/")) calls.push({ url: r.url().replace(BASE, ""), t: Date.now() });
  });
  const failed = [];
  page.on("response", (r) => {
    if (r.url().includes("/api/") && r.status() >= 400) failed.push(`${r.status()} ${r.url().replace(BASE, "")}`);
  });

  await page.goto(BASE + "/auth", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1500);
  await page.fill('input[name="username"], input[type="text"]', USER);
  await page.fill('input[name="password"], input[type="password"]', PASS);
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(3000);

  const modes = ["search", "brain", "vault", "models", "code", "utility", "settings", "system", "agents", "memory"];
  console.log("mode        switch(ms)  api calls  slowest(ms)");
  for (const mode of modes) {
    const before = calls.length;
    const t0 = Date.now();
    await page.goto(`${BASE}/${mode}`, { waitUntil: "domcontentloaded", timeout: 60000 });
    // wait for the page to settle (network quiet)
    await page.waitForTimeout(1200);
    const t1 = Date.now();
    const mine = calls.slice(before);
    const slowest = mine.length
      ? Math.max(...mine.map((c) => c.t - t0))
      : 0;
    console.log(
      `${mode.padEnd(10)} ${String(t1 - t0).padStart(6)}   ${String(mine.length).padStart(6)}   ${String(slowest).padStart(8)}`,
    );
  }
  console.log("total api calls:", calls.length);
  console.log("failed calls:", failed.slice(0, 8));
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

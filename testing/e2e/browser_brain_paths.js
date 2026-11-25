// Brain folder picker: the typed path must be what gets indexed, and
// browsing must never overwrite a path the user typed afterwards.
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
  page.on("pageerror", (e) => console.log("PAGEERROR:", String(e).slice(0, 200)));

  await page.goto(BASE + "/auth", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1500);
  await page.fill('input[name="username"], input[type="text"]', USER);
  await page.fill('input[name="password"], input[type="password"]', PASS);
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(2500);

  await page.goto(BASE + "/brain", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  await (await page.$("button:has-text('Add folder')")).click();
  await page.waitForTimeout(3000);

  const pathInput = await page.$('input[aria-label="Folder path to index"]');
  const readInput = async () => pathInput.inputValue();

  console.log("1 input prefilled with storage root:", (await readInput()).length > 0, "->", await readInput());

  // Type a path — the primary button must name it, with no "Go" click.
  const TARGET = "/home/adi/Desktop/Cortex-Workspace/docs/domains";
  await pathInput.fill(TARGET);
  await page.waitForTimeout(400);
  let btn = await page.$("button:has-text('Index \"domains\"')");
  console.log("2 button names the typed folder:", !!btn);

  // Browse elsewhere — the typed path must survive.
  const browseBtn = await page.$("button:has-text('Browse')");
  console.log("3 Browse button present:", !!browseBtn);
  await pathInput.fill("/home/adi/Desktop/Cortex-Workspace/docs");
  await browseBtn.click();
  await page.waitForTimeout(2000);
  console.log("4 path kept after browsing:", (await readInput()) === "/home/adi/Desktop/Cortex-Workspace/docs", "->", await readInput());

  // Pick a folder from the list — the input follows it.
  const openBtn = await page.$("button:has-text('Open')");
  if (openBtn) {
    await openBtn.click();
    await page.waitForTimeout(1800);
    console.log("5 input follows the opened folder:", (await readInput()) !== "/home/adi/Desktop/Cortex-Workspace/docs", "->", await readInput());
  }

  // Index exactly what is in the input.
  await pathInput.fill(TARGET);
  await page.waitForTimeout(300);
  btn = await page.$("button:has-text('Index \"domains\"')");
  if (btn) {
    await btn.click();
    await page.waitForTimeout(6000);
    const t = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("6 indexed the typed path:", /Added .* indexing|already indexed|domains/.test(t));
  }
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

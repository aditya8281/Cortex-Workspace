// Browser check: URL-driven navigation, login landing, chat persistence, folder indexing.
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

  // ── login lands on the hub, not the last-used tab ───────────────────
  await page.goto(BASE + "/auth", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1500);
  await page.fill('input[name="username"], input[type="text"]', USER);
  await page.fill('input[name="password"], input[type="password"]', PASS);
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(2500);
  console.log("N1 login lands on:", page.url(), page.url() === BASE + "/" ? "(hub ✓)" : "(NOT hub ✗)");

  // ── the dock changes the URL ────────────────────────────────────────
  await page.goto(BASE + "/", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);
  const dockItems = await page.$$("[aria-label], button");
  let navTarget = null;
  for (const el of dockItems) {
    const label = (await el.getAttribute("aria-label")) || "";
    if (/setting/i.test(label)) {
      navTarget = el;
      break;
    }
  }
  if (navTarget) {
    await navTarget.click();
    await page.waitForTimeout(2500);
    console.log("N2 dock click → url:", page.url());
  } else {
    console.log("N2 dock item not found by aria-label");
  }

  // ── every page has navigation (the Dock) ────────────────────────────
  for (const route of ["/chat", "/search", "/brain", "/settings", "/memory"]) {
    await page.goto(BASE + route, { waitUntil: "domcontentloaded", timeout: 90000 });
    await page.waitForTimeout(2200);
    const hasDock = await page.$$eval("button[aria-label]", (els) =>
      els.some((e) => /mode|chat|search|brain|settings|nav/i.test(e.getAttribute("aria-label") || "")),
    );
    const text = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log(`N3 ${route.padEnd(10)} nav present: ${hasDock} | ${text.slice(0, 60)}`);
  }

  // ── switching away and back keeps the same conversation ─────────────
  await page.goto(BASE + "/chat", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const convs = await page.$$("article[aria-label='user message']");
  const sidebar = await page.$$eval("div.group", (els) =>
    els.map((e) => (e.textContent || "").replace(/\s+/g, " ").trim().slice(0, 40)),
  );
  console.log("N4 sidebar conversations:", sidebar.length, JSON.stringify(sidebar.slice(0, 3)));
  if (sidebar.length > 1) {
    await page.$$eval("div.group", (els) => {
      const target = els.find((e) => !/Rename|Delete/.test(e.textContent || ""));
      if (target) target.click();
    });
    await page.waitForTimeout(2500);
    const before = await page
      .textContent("body")
      .then((t) => (t.match(/Conversations(.{0,300})/s) || ["", ""])[1].replace(/\s+/g, " ").slice(0, 120));
    await page.goto(BASE + "/settings", { waitUntil: "domcontentloaded", timeout: 90000 });
    await page.waitForTimeout(2000);
    await page.goto(BASE + "/chat", { waitUntil: "domcontentloaded", timeout: 90000 });
    await page.waitForTimeout(3000);
    const after = await page
      .textContent("body")
      .then((t) => (t.match(/Conversations(.{0,300})/s) || ["", ""])[1].replace(/\s+/g, " ").slice(0, 120));
    console.log("N4 same conversation after tab switch:", before === after);
    console.log("   before:", before.slice(0, 90));
    console.log("   after :", after.slice(0, 90));
  }

  // ── index a folder from the Brain page, then find it in search ──────
  await page.goto(BASE + "/brain", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);
  const addBtn = await page.$("button:has-text('Add folder')");
  if (addBtn) {
    await addBtn.click();
    await page.waitForTimeout(2000);
    const openBtn = await page.$("button:has-text('Open')");
    if (openBtn) {
      await openBtn.click();
      await page.waitForTimeout(1500);
    }
    const indexBtn = await page.$("button:has-text('Index this folder')");
    if (indexBtn) {
      await indexBtn.click();
      await page.waitForTimeout(4000);
      const brainText = (await page.textContent("body")).replace(/\s+/g, " ");
      const added = /Added .* indexing/i.test(brainText);
      const listed = /Indexed folders/.test(brainText) && /e2e_docs|iso_docs|vault/i.test(brainText);
      console.log("N5 folder indexed from UI:", added || listed, added ? "(just added)" : "(already listed)");
    } else {
      console.log("N5 'Index this folder' button not found");
    }
  }
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

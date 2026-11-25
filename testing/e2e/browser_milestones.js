// Browser check of the three milestones: model picker, search, brain folder index.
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
  page.on("console", (m) => m.type() === "error" && errors.push(m.text().slice(0, 160)));
  page.on("response", (r) => r.status() >= 400 && errors.push(`HTTP ${r.status()} ${r.url().replace(BASE, "")}`));

  // login
  await page.goto(BASE + "/auth", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1500);
  await page.fill('input[name="username"], input[type="text"]', USER);
  await page.fill('input[name="password"], input[type="password"]', PASS);
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(2500);
  console.log("after login url:", page.url());

  // ── M1: chat model picker must not offer embedding models ──────────
  await page.goto(BASE + "/chat", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const options = await page.$$eval("select[aria-label='Select model'] option", (els) =>
    els.map((e) => ({ value: e.value, label: e.textContent.trim() })),
  );
  console.log("chat model options:", JSON.stringify(options));
  const embeddingInChat = options.filter((o) => /embed|nomic|bge/i.test(o.label + o.value));
  console.log("M1 embedding models in chat picker:", embeddingInChat.length);

  // ── M1b: settings has an embedding model picker ─────────────────────
  await page.goto(BASE + "/settings", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);
  const settingsText = (await page.textContent("body")).replace(/\s+/g, " ");
  const modelsTab = await page.$("button:has-text('Models')");
  if (modelsTab) {
    await modelsTab.click();
    await page.waitForTimeout(2000);
    const t = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("M1b settings Models tab shows embedding picker:", /Embedding Model/i.test(t));
    console.log("M1b embedding model listed:", /nomic/i.test(t));
  } else {
    console.log("M1b Models tab NOT found");
  }

  // ── M2: search ─────────────────────────────────────────────────────
  await page.goto(BASE + "/search", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);
  const searchText = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("M2 search has scope chips:", /Documents/.test(searchText) && /Conversations/.test(searchText));
  console.log("M2 search mentions indexed folders:", /indexed folder/i.test(searchText));
  const chipLabels = await page.$$eval("button[aria-pressed]", (els) => els.map((e) => e.textContent.trim()));
  console.log("M2 chips:", JSON.stringify(chipLabels));

  const input = await page.$("input[type=text]");
  await input.fill("ORION");
  await page.keyboard.press("Enter");
  await page.waitForTimeout(6000);
  const afterSearch = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("M2 results rendered:", /\d+ results? for/i.test(afterSearch));

  // ── M3: brain folder selection ─────────────────────────────────────
  await page.goto(BASE + "/brain", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const brainText = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("M3 brain shows folder section:", /Indexed folders/i.test(brainText));
  const addBtn = await page.$("button:has-text('Add folder')");
  if (addBtn) {
    await addBtn.click();
    await page.waitForTimeout(2500);
    const modal = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("M3 browse modal opened:", /Choose a folder to index/i.test(modal));
    console.log("M3 modal lists folders:", /e2e_docs|iso_docs|vault/i.test(modal));
    const cancel = await page.$("button:has-text('Cancel')");
    if (cancel) await cancel.click();
  } else {
    console.log("M3 'Add folder' button NOT found");
  }

  console.log("errors:", errors.slice(0, 6));
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

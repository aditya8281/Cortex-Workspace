// Browser check of the user-reported breakage:
//   1. Systems page renders
//   2. Vault upload encrypts and confirms
//   3. Brain indexes a folder outside the storage root
//   4. Indexed content is searchable
const { chromium } = require("/home/adi/.npm/_npx/9833c18b2d85bc59/node_modules/playwright");
const fs = require("fs");
const BASE = process.env.CORTEX_E2E_BASE || "http://localhost:3001";
const USER = process.env.CORTEX_E2E_USER || "e2e_qa_20261124";
const PASS = process.env.CORTEX_E2E_PASS || "QaTest!20261124x";
const VAULT = process.env.CORTEX_E2E_VAULT || "QaVault!20261124x";
const OUTSIDE = "/home/adi/Desktop/Cortex-Workspace/docs/domains";
const PROBE = "/tmp/vault_user_report_probe.txt";

(async () => {
  fs.writeFileSync(PROBE, "vault user report probe\n");
  const browser = await chromium.launch({
    headless: true,
    executablePath: "/home/adi/.cache/puppeteer/chrome/linux-150.0.7871.24/chrome-linux64/chrome",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  const errs = [];
  page.on("response", (r) => {
    if (r.url().includes("/api/") && r.status() >= 400) {
      errs.push(`${r.status()} ${r.url().replace(BASE, "").slice(0, 80)}`);
    }
  });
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
  console.log("1 LOGIN lands on hub:", page.url() === BASE + "/");

  // ── Systems ────────────────────────────────────────────────────────
  await page.goto(BASE + "/system", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(4000);
  let t = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("2 SYSTEMS: cpu", /CPU/.test(t), "| probes", /Liveness/.test(t) && /Readiness/.test(t));

  // ── Vault upload ───────────────────────────────────────────────────
  await page.goto(BASE + "/vault", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const pw = await page.$('input[type="password"]');
  if (pw) {
    await pw.fill(VAULT);
    await (await page.$("button:has-text('Unlock Vault')")).click();
    await page.waitForTimeout(2500);
  }
  const upBtn = await page.$("button:has-text('Upload')");
  if (upBtn) {
    await upBtn.click();
    await page.waitForTimeout(1000);
    const fileInputs = await page.$$('input[type="file"]');
    await fileInputs[0].setInputFiles(PROBE);
    await page.waitForTimeout(600);
    await (await page.$("button:has-text('Upload & Encrypt')")).click();
    await page.waitForTimeout(3500);
    t = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("3 VAULT upload confirmed:", /Uploaded .* encrypted/.test(t));
  } else {
    console.log("3 VAULT upload button missing (vault still locked?)");
  }

  // ── Brain: any folder on the machine ───────────────────────────────
  await page.goto(BASE + "/brain", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  await (await page.$("button:has-text('Add folder')")).click();
  await page.waitForTimeout(1200);
  await (await page.$('input[placeholder*="/home/you/Documents"]')).fill(OUTSIDE);
  await (await page.$("button:has-text('Browse')")).click();
  await page.waitForTimeout(2000);
  t = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("4 BRAIN outside path rejected:", /outside your storage root|Path does not exist/i.test(t));
  const indexBtn = await page.$("button:has-text('Index \"domains\"')");
  if (indexBtn) {
    await indexBtn.click();
  } else {
    await (await page.$("button:has-text('Index this folder')")).click();
  }
  await page.waitForTimeout(9000);
  t = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("5 BRAIN folder added:", /Added .* indexing|domains/.test(t));

  // ── Search the indexed content ─────────────────────────────────────
  await page.goto(BASE + "/search", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);
  const input = await page.$("input[type=text]");
  await input.fill("governance");
  await page.keyboard.press("Enter");
  await page.waitForTimeout(6000);
  t = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("6 SEARCH results:", (t.match(/\d+ results? for/) || ["none"])[0]);

  console.log("errors:", errs.filter((e) => !/auth\/(me|refresh)/.test(e)).slice(0, 6));
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

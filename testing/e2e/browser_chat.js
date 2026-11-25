// Browser end-to-end chat: send a message, watch the agent answer.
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
  page.on("console", (m) => m.type() === "error" && errors.push(m.text().slice(0, 180)));
  page.on("response", (r) => r.status() >= 400 && errors.push(`HTTP ${r.status()} ${r.url().replace(BASE, "")}`));

  await page.goto(`${BASE}/auth`, { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1200);
  await page.fill('input[name="username"], input[type="text"]', USER);
  await page.fill('input[name="password"], input[type="password"]', PASS);
  await Promise.all([page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}), page.click('button[type="submit"]')]);
  await page.waitForTimeout(1500);

  await page.goto(`${BASE}/chat`, { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);

  const before = errors.length;
  // Type a message that should pull in the learned preference (bullet points).
  const box = await page.$("textarea, input[placeholder*='ask' i], input[placeholder*='message' i]");
  if (!box) {
    console.log("NO CHAT INPUT FOUND");
    console.log("body:", (await page.textContent("body")).replace(/\s+/g, " ").slice(0, 400));
    await browser.close();
    return;
  }
  await box.fill("What database do I use for my work?");
  await page.keyboard.press("Enter");
  console.log("sent message, waiting for reply…");

  let text = "";
  for (let i = 0; i < 40; i++) {
    await page.waitForTimeout(2000);
    text = (await page.textContent("body")).replace(/\s+/g, " ");
    if (/postgres/i.test(text.slice(-2500))) break;
  }
  console.log("CHAT TAIL:", text.slice(-900));
  console.log("mentions PostgreSQL:", /postgres/i.test(text));
  console.log("errors during chat:", errors.slice(before, before + 6));

  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

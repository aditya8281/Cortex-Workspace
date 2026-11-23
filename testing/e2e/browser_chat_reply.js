// Extract the visible assistant reply from the chat DOM.
const { chromium } = require("/home/adi/.npm/_npx/9833c18b2d85bc59/node_modules/playwright");
const BASE = "http://localhost:3000";

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: "/home/adi/.cache/puppeteer/chrome/linux-150.0.7871.24/chrome-linux64/chrome",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  await page.goto(BASE + "/auth", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1200);
  await page.fill('input[name="username"], input[type="text"]', "e2e_qa_20261123");
  await page.fill('input[name="password"], input[type="password"]', "QaTest!20261123x");
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(1200);
  await page.goto(BASE + "/chat", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);

  const box = await page.$("textarea, input[placeholder*='ask' i], input[placeholder*='message' i]");
  await box.fill("What database do I use for my work?");
  await page.keyboard.press("Enter");

  let reply = "";
  for (let i = 0; i < 40; i++) {
    await page.waitForTimeout(2000);
    const bubbles = await page.$$('[role="article"][aria-label="assistant message"]');
    if (bubbles.length) {
      reply = (await bubbles[bubbles.length - 1].textContent()).replace(/\s+/g, " ");
    }
    if (/postgres/i.test(reply)) break;
  }
  console.log("VISIBLE ASSISTANT REPLY:", reply.slice(0, 700));
  console.log("mentions PostgreSQL:", /postgres/i.test(reply));
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

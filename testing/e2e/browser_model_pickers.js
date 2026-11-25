// Browser check: Settings → Models has default and background model pickers,
// and the choice reaches the backend.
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

  await page.goto(BASE + "/settings", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);
  const tab = await page.$("button:has-text('Models')");
  await tab.click();
  await page.waitForTimeout(2000);

  let t = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("1 default chat model picker:", /Default chat model/i.test(t));
  console.log("2 background model picker:", /Background model/i.test(t));
  console.log("3 chat models listed:", /qwen3/i.test(t));

  // Pick the fast model as the default — scoped to the default picker.
  const defaultPicker = await page.$('[data-testid="default-model-picker"]');
  const fast = defaultPicker && (await defaultPicker.$("button:has-text('Qwen3:1.7B')"));
  if (fast) {
    await fast.click();
    await page.waitForTimeout(2500);
    const t2 = await defaultPicker.textContent();
    console.log("4 default set to 1.7b:", /1\.7B[\s\S]*Active/.test(t2.replace(/\s+/g, " ")));
  } else {
    console.log("4 Qwen3:1.7B button not found in the default picker");
  }

  // Pick the small model for background work — scoped to that picker.
  const bgPicker = await page.$('[data-testid="background-model-picker"]');
  const small = bgPicker && (await bgPicker.$("button:has-text('Qwen3:1.7B')"));
  if (small) {
    await small.click();
    await page.waitForTimeout(2500);
    const t3 = await bgPicker.textContent();
    console.log("5 background set to 1.7b:", /1\.7B[\s\S]*Active/.test(t3.replace(/\s+/g, " ")));
  }

  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

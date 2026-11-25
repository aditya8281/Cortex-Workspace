// Browser check of the Notifications page: list, unread count, mark read.
const { chromium } = require("/home/adi/.npm/_npx/9833c18b2d85bc59/node_modules/playwright");
const BASE = "http://localhost:3000";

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

  await page.goto(BASE + "/auth", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1500);
  await page.fill('input[name="username"], input[type="text"]', "e2e_qa_20261123");
  await page.fill('input[name="password"], input[type="password"]', "QaTest!20261123x");
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(1500);

  await page.goto(BASE + "/notifications", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const text = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("PAGE:", text.slice(0, 420));
  console.log("shows notification:", /agent run finished|agent_completed/i.test(text));
  console.log("shows unread count:", /\d+ unread/i.test(text));

  const markRead = await page.$("button:has-text('Mark read')");
  if (markRead) {
    await markRead.click();
    await page.waitForTimeout(2500);
    const after = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("after mark read, unread line:", (after.match(/\d+ unread|All caught up/) || ["?"])[0]);
  } else {
    console.log("no 'Mark read' button found");
  }

  const markAll = await page.$("button:has-text('Mark all read')");
  if (markAll && (await markAll.isEnabled())) {
    await markAll.click();
    await page.waitForTimeout(2500);
    const after = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("after mark all, unread line:", (after.match(/\d+ unread|All caught up/) || ["?"])[0]);
  } else {
    console.log("mark-all button absent or disabled (nothing unread)");
  }

  console.log("errors:", errors.slice(0, 5));
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

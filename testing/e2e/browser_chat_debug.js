// Debug what happens when a chat message is sent from the UI.
const { chromium } = require("/home/adi/.npm/_npx/9833c18b2d85bc59/node_modules/playwright");
const BASE = "http://localhost:3000";

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath: "/home/adi/.cache/puppeteer/chrome/linux-150.0.7871.24/chrome-linux64/chrome",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  const calls = [];
  page.on("request", (r) => {
    const u = r.url();
    if (u.includes("/api/") || u.includes("/sse/")) calls.push(`${r.method()} ${u.replace(BASE, "")}`);
  });
  page.on("console", (m) => m.type() === "error" && calls.push(`CONSOLE-ERR ${m.text().slice(0, 160)}`));
  page.on("response", async (r) => {
    if (r.url().includes("/sse/")) {
      calls.push(`SSE ${r.status()} ${r.url().replace(BASE, "")}`);
      try {
        const t = await r.text();
        calls.push(`SSE-BODY(${t.length}): ${t.slice(0, 300).replace(/\s+/g, " ")}`);
      } catch (e) {
        calls.push(`SSE-BODY-ERR ${e.message}`);
      }
    }
  });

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

  const inputs = await page.$$("textarea, input");
  console.log("INPUTS:", inputs.length);
  for (const inp of inputs) {
    console.log(
      "  input type=",
      await inp.getAttribute("type"),
      "placeholder=",
      await inp.getAttribute("placeholder"),
      "aria=",
      await inp.getAttribute("aria-label"),
    );
  }
  const articles = await page.$$("article");
  console.log("ARTICLES before:", articles.length);

  const box = await page.$("textarea");
  if (box) {
    await box.fill("What database do I use for my work?");
    await page.keyboard.press("Enter");
  } else {
    const anyBox = await page.$("input[placeholder*='ask' i]");
    await anyBox.fill("What database do I use for my work?");
    await page.keyboard.press("Enter");
  }
  await page.waitForTimeout(30000);

  const articlesAfter = await page.$$("article");
  console.log("ARTICLES after:", articlesAfter.length);
  for (const a of articlesAfter) {
    console.log("  aria:", await a.getAttribute("aria-label"), "|", (await a.textContent()).replace(/\s+/g, " ").slice(0, 220));
  }
  const visible = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("user msg in DOM:", visible.includes("What database do I use"));
  console.log("thinking placeholder in DOM:", /Thinking/i.test(visible));
  console.log("empty-state in DOM:", visible.includes("Ask Cortex anything"));
  console.log("postgres in DOM:", /postgres/i.test(visible));
  const main = await page.$("main, [role=main]");
  if (main) console.log("MAIN SNIPPET:", (await main.textContent()).replace(/\s+/g, " ").slice(0, 400));
  const html = await page.content();
  const idx = html.search(/PostgreSQL/i);
  if (idx !== -1) {
    console.log("HTML AROUND POSTGRESQL:", html.slice(Math.max(0, idx - 700), idx + 120).replace(/\s+/g, " "));
  }
  console.log("API CALLS:");
  for (const c of calls.slice(-25)) console.log("  ", c);
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

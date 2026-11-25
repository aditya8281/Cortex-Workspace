// Browser check of the backend-without-frontend fixes:
// profile page (avatar + details), memory page (context preview, knowledge
// entries, preference edit), agents page (metrics), cognition (plan steps),
// notifications (dismiss), system (probes).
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
  page.on("console", (m) => m.type() === "error" && errors.push(m.text().slice(0, 200)));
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
  console.log("login url:", page.url());

  // ── Profile page ───────────────────────────────────────────────────
  await page.goto(BASE + "/profile", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const profText = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("P1 profile page loads:", /Profile/.test(profText));
  console.log("P1 has upload photo:", /Upload photo|Replace photo/i.test(profText));
  console.log("P1 has details form:", /Full name/.test(profText) && /Programming languages/.test(profText));
  console.log("P1 has save button:", /Save Profile/i.test(profText));

  // ── Memory page ─────────────────────────────────────────────────────
  await page.goto(BASE + "/memory", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const memText = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("M1 context preview card:", /Context preview/i.test(memText));
  console.log("M1 knowledge entries card:", /Knowledge entries/i.test(memText));

  // run the context preview
  const previewInput = await page.$('input[placeholder*="Ask something"]');
  if (previewInput) {
    await previewInput.fill("what do you know about my setup?");
    const previewBtn = await page.$("button:has-text('Preview')");
    if (previewBtn) {
      await previewBtn.click();
      await page.waitForTimeout(6000);
      const after = (await page.textContent("body")).replace(/\s+/g, " ");
      console.log("M2 preview returned tokens:", /\d+ tokens · \d+ blocks/.test(after));
      console.log("M2 preview shows system prompt toggle:", /assembled system prompt/i.test(after));
    }
  } else {
    console.log("M2 preview input NOT found");
  }

  // create a knowledge entry
  const titleInput = await page.$('input[placeholder="What this entry is about"]');
  if (titleInput) {
    await titleInput.fill("E2E knowledge probe");
    const area = await page.$('textarea[placeholder="The fact, note or snippet to remember"]');
    if (area) await area.fill("CORTEX knowledge entry created by the gap audit on 2026-11-24.");
    const addBtn = await page.$("button:has-text('Add entry')");
    if (addBtn) {
      await addBtn.click();
      await page.waitForTimeout(3500);
      const after = (await page.textContent("body")).replace(/\s+/g, " ");
      console.log("M3 knowledge entry created:", /Entry created/i.test(after));
      console.log("M3 entry listed:", /E2E knowledge probe/.test(after));
    }
    const reembed = await page.$("button:has-text('Re-embed all')");
    console.log("M3 re-embed button present:", !!reembed);
  } else {
    console.log("M3 knowledge entry form NOT found");
  }

  // ── Agents page metrics ─────────────────────────────────────────────
  await page.goto(BASE + "/agents", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const agentText = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("A1 metrics panel:", /Performance/.test(agentText) && /Success rate/.test(agentText));

  // ── Cognition plan steps ────────────────────────────────────────────
  await page.goto(BASE + "/cognition", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);
  const goalInput = await page.$('input[placeholder="Enter a goal to plan..."]');
  if (goalInput) {
    await goalInput.fill("audit backend frontend coverage");
    const create = await page.$("button:has-text('Create Plan')");
    if (create) {
      await create.click();
      await page.waitForTimeout(4000);
      const execBtn = await page.$("button:has-text('Execute')");
      const skipBtn = await page.$("button:has-text('Skip')");
      console.log("C1 plan step Execute button:", !!execBtn, "| Skip button:", !!skipBtn);
      if (execBtn) {
        await execBtn.click();
        await page.waitForTimeout(2500);
        const after = (await page.textContent("body")).replace(/\s+/g, " ");
        console.log("C2 step executed:", /completed/i.test(after));
      }
    }
  } else {
    console.log("C1 plan input NOT found");
  }

  // ── Notifications dismiss ───────────────────────────────────────────
  await page.goto(BASE + "/notifications", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(2500);
  const notifText = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("N1 dismiss button present:", /Dismiss/.test(notifText));
  const dismissBtn = await page.$("button:has-text('Dismiss')");
  if (dismissBtn) {
    await dismissBtn.click();
    await page.waitForTimeout(2500);
    const after = (await page.textContent("body")).replace(/\s+/g, " ");
    console.log("N2 notification dismissed:", !/Dismiss/.test(after));
  }

  // ── System probes ───────────────────────────────────────────────────
  await page.goto(BASE + "/system", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const sysText = (await page.textContent("body")).replace(/\s+/g, " ");
  console.log("S1 liveness probe:", /Liveness/.test(sysText));
  console.log("S1 readiness probe:", /Readiness/.test(sysText));

  console.log("errors:", errors.slice(0, 10));
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

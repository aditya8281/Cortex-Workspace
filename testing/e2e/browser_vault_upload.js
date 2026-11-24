// Debug the vault upload modal: file input, button state, response.
const { chromium } = require("/home/adi/.npm/_npx/9833c18b2d85bc59/node_modules/playwright");
const fs = require("fs");
const BASE = "http://localhost:3000";
const PROBE = "/tmp/vault_modal_probe.txt";

(async () => {
  fs.writeFileSync(PROBE, "vault modal probe\n");
  const browser = await chromium.launch({
    headless: true,
    executablePath: "/home/adi/.cache/puppeteer/chrome/linux-150.0.7871.24/chrome-linux64/chrome",
    args: ["--no-sandbox", "--disable-dev-shm-usage"],
  });
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  page.on("response", async (r) => {
    if (r.url().includes("/vault/")) {
      console.log("RESP", r.status(), r.url().replace(BASE, ""), (await r.text().catch(() => "")).slice(0, 140));
    }
  });
  page.on("pageerror", (e) => console.log("PAGEERROR:", String(e).slice(0, 200)));

  await page.goto(BASE + "/auth", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(1500);
  await page.fill('input[name="username"], input[type="text"]', "e2e_qa_20261124");
  await page.fill('input[name="password"], input[type="password"]', "QaTest!20261124x");
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout: 90000 }).catch(() => {}),
    page.click('button[type="submit"]'),
  ]);
  await page.waitForTimeout(2500);

  await page.goto(BASE + "/vault", { waitUntil: "domcontentloaded", timeout: 90000 });
  await page.waitForTimeout(3000);
  const pw = await page.$('input[type="password"]');
  await pw.fill("QaVault!20261124x");
  await (await page.$("button:has-text('Unlock Vault')")).click();
  await page.waitForTimeout(2500);

  const buttons = await page.$$eval("button", (els) =>
    els.map((e) => e.textContent.trim()).filter(Boolean),
  );
  console.log("buttons:", JSON.stringify(buttons.slice(0, 12)));

  const upBtn = await page.$("button:has-text('Upload')");
  console.log("upload btn found:", !!upBtn);
  await upBtn.click();
  await page.waitForTimeout(1200);

  const fileInputs = await page.$$('input[type="file"]');
  console.log("file inputs:", fileInputs.length);
  await fileInputs[0].setInputFiles(PROBE);
  await page.waitForTimeout(800);

  const encBtn = await page.$("button:has-text('Upload & Encrypt')");
  console.log("enc btn:", !!encBtn, "disabled:", encBtn ? await encBtn.isDisabled() : null);
  await encBtn.click();
  await page.waitForTimeout(4000);

  const t = (await page.textContent("body")).replace(/\s+/g, " ");
  const i = t.indexOf("Upload to Vault");
  console.log("modal text:", t.slice(i, i + 260));
  await browser.close();
})().catch((e) => {
  console.error("FATAL", e.message);
  process.exit(1);
});

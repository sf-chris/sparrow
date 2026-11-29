/* For you on Find: picks, shelves, Seen it → Liked it?, and thumbs on a title.
   Use the isolated fixture server after check.cjs. */
const { chromium } = require(
  process.env.SPARROW_PLAYWRIGHT ||
    require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }),
);
const fs = require("node:fs");
const assert = require("node:assert/strict");
const base = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const out = process.env.SPARROW_VISUAL_OUT || "tests/browser/artifacts/for-you";
fs.mkdirSync(out, { recursive: true });
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.SPARROW_CHROME || "/usr/bin/google-chrome",
    headless: true,
    args: ["--no-sandbox"],
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    reducedMotion: "reduce",
    serviceWorkers: "block",
  });
  const login = await context.request.post(base + "/api/v1/auth/login", {
    headers: { "X-Sparrow-Request": "1" },
    data: { username: "owner", password: "fixture-password-123" },
  });
  assert.equal(login.status(), 200);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto(base + "/discover");
  await page.locator(".for-you-picks .pick").first().waitFor({ timeout: 30000 });
  // Shelves under the picks, each title once on the page.
  const shelf = page.locator(".for-you .shelf").first();
  await shelf.waitFor();
  assert.ok((await shelf.locator("h3").innerText()).trim());
  const keys = await page.$$eval(".for-you .pick a.cover-card", (links) =>
    links.map((link) => link.getAttribute("href")),
  );
  assert.equal(keys.length, new Set(keys).size, "a title shows once on the page");
  // The shelf scrolls sideways with its arrows; the page itself doesn't.
  const more = shelf.locator(".shelf-arrow").last();
  if (await more.isVisible()) {
    await more.click();
    await page.waitForFunction(
      () => document.querySelector(".for-you .shelf-row").scrollLeft > 0,
    );
  }
  assert.equal(
    await page.evaluate(() => document.documentElement.scrollWidth > innerWidth),
    false,
  );

  // Seen it asks whether they liked it; answering takes the pick away.
  const first = page.locator(".for-you-picks .pick").first();
  const title = (await first.locator(".cover-title").innerText()).trim();
  const href = await first.locator("a.cover-card").getAttribute("href");
  await first.hover();
  await first.getByRole("button", { name: `Seen ${title}` }).click();
  await first.getByText("Liked it?").waitFor();
  await page.screenshot({ path: `${out}/asking.png` });
  await first.getByRole("button", { name: `Liked ${title}` }).click();
  await page.waitForFunction(
    (gone) => ![...document.querySelectorAll(".for-you .pick a.cover-card")]
      .some((link) => link.getAttribute("href") === gone),
    href,
  );
  const [, kind, id] = href.match(/\/title\/(movie|tv)\/(\d+)/);
  const verdict = await context.request.get(
    `${base}/api/v1/recommendations/verdict/${kind}/${id}`,
    { headers: { "X-Sparrow-Request": "1" } },
  );
  assert.deepEqual(await verdict.json(), { verdict: "liked" });

  // On a title: thumbs that remember.
  await page.goto(base + "/title/tv/101");
  const down = page.locator(".hero-icons button.liked").nth(1);
  await down.waitFor();
  assert.equal(await down.getAttribute("aria-pressed"), "false");
  await down.click();
  await page.waitForTimeout(300);
  await page.reload();
  await page.locator(".hero-icons button.liked").nth(1).waitFor();
  assert.equal(
    await page.locator(".hero-icons button.liked").nth(1).getAttribute("aria-pressed"),
    "true",
  );
  await page.locator(".hero-icons button.liked").nth(1).click(); // pressed again: forgotten
  await page.waitForTimeout(300);
  const cleared = await context.request.get(`${base}/api/v1/recommendations/verdict/tv/101`, {
    headers: { "X-Sparrow-Request": "1" },
  });
  assert.deepEqual(await cleared.json(), { verdict: "" });

  assert.deepEqual(errors, []);
  await browser.close();
  console.log(JSON.stringify({ passed: true, shelves: true, liked: true }));
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

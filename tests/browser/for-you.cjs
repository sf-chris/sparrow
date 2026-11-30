/* For you on Find: picks, shelves, Seen it → Liked it?, Not for me → why,
   your taste in words, a shelf's theme page with its sliders, and thumbs on
   a title. Use the isolated fixture server after check.cjs. */
const { chromium } = require(
  process.env.SPARROW_PLAYWRIGHT ||
    require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }),
);
const fs = require("node:fs");
const assert = require("node:assert/strict");
const base = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const out = process.env.SPARROW_VISUAL_OUT || "tests/browser/artifacts/for-you";
fs.mkdirSync(out, { recursive: true });
const headers = { "X-Sparrow-Request": "1" };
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
    headers,
    data: { username: "owner", password: "fixture-password-123" },
  });
  assert.equal(login.status(), 200);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const wide = () =>
    page.evaluate(() => document.documentElement.scrollWidth > innerWidth);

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
  // Their moods in a few words, when what they watched shows any.
  const first_view = await (await context.request.get(`${base}/api/v1/recommendations`, { headers })).json();
  if (first_view.tone && first_view.tone.length)
    await page.locator(".tone-words li").first().waitFor({ timeout: 30000 });
  // The shelf scrolls sideways with its arrows; the page itself doesn't.
  const more = shelf.locator(".shelf-arrow").last();
  if (await more.isVisible()) {
    await more.click();
    await page.waitForFunction(
      () => document.querySelector(".for-you .shelf-row").scrollLeft > 0,
    );
  }
  assert.equal(await wide(), false);

  // Seen it asks whether they liked it; answering takes the pick away.
  const first = page.locator(".for-you-picks .pick").first();
  const title = (await first.locator(".cover-title").innerText()).trim();
  const href = await first.locator("a.cover-card").getAttribute("href");
  await first.hover();
  await first.getByRole("button", { name: `Seen ${title}` }).click();
  await first.getByText("Liked it?").waitFor();
  await page.screenshot({ path: `${out}/asking.png` });
  await first.getByRole("button", { name: `Liked ${title}` }).click();
  const gone = (link) =>
    page.waitForFunction(
      (h) => ![...document.querySelectorAll(".for-you .pick a.cover-card")]
        .some((a) => a.getAttribute("href") === h),
      link,
    );
  await gone(href);
  const verdictOf = async (link) => {
    const [, kind, id] = link.match(/\/title\/(movie|tv)\/(\d+)/);
    const answer = await context.request.get(
      `${base}/api/v1/recommendations/verdict/${kind}/${id}`, { headers });
    return answer.json();
  };
  assert.deepEqual(await verdictOf(href), { verdict: "liked", reason: "" });

  // Not for me asks why, in a tap; the answer is kept with it.
  const next = page.locator(".for-you-picks .pick").first();
  const nextTitle = (await next.locator(".cover-title").innerText()).trim();
  const nextHref = await next.locator("a.cover-card").getAttribute("href");
  await next.hover();
  await next.getByRole("button", { name: `Not for me: ${nextTitle}` }).click();
  await next.getByText("Not for you because…").waitFor();
  await page.screenshot({ path: `${out}/why-not.png` });
  await next.getByRole("button", { name: "Too dark" }).click();
  await gone(nextHref);
  assert.deepEqual(await verdictOf(nextHref), { verdict: "dismiss", reason: "dark" });

  // Your taste: in your own words, kept.
  await page.getByRole("button", { name: "Your taste" }).click();
  const words = `More lighthouses, fewer storms (${Date.now() % 1000}).`; // fresh, so Save is live on a reused state
  await page.getByLabel("In your words").fill(words);
  await page.locator(".taste-panel").getByRole("button", { name: "Save" }).click();
  await page.waitForFunction(() =>
    document.querySelector(".taste-panel .btn[type=submit]")?.disabled === true);
  await page.screenshot({ path: `${out}/taste.png` });
  const view = await (await context.request.get(`${base}/api/v1/recommendations`, { headers })).json();
  assert.equal(view.note, words);
  await page.getByRole("button", { name: "Your taste" }).click();

  // A shelf with a theme page: See all opens it, read not made, fast.
  await page.reload();
  const all = page.locator(".for-you .shelf-all").first();
  await all.waitFor({ timeout: 60000 });
  const started = Date.now();
  await all.click();
  await page.locator(".theme-head h1").waitFor();
  await page.locator(".theme-top .pick").first().waitFor();
  const opened = Date.now() - started;
  assert.ok(opened < 3000, `theme page opened in ${opened} ms`);
  const themeKeys = await page.$$eval(".theme-page .pick a.cover-card", (links) =>
    links.map((link) => link.getAttribute("href")),
  );
  assert.equal(themeKeys.length, new Set(themeKeys).size, "a title once on a theme page");
  assert.ok(themeKeys.length >= 6, `${themeKeys.length} titles on the theme page`); // a row of top picks at least
  await page.screenshot({ path: `${out}/theme.png`, fullPage: true });
  // Darker re-sorts the top picks in the browser.
  const before = await page.$$eval(".theme-top .pick a.cover-card", (l) => l.map((a) => a.getAttribute("href")));
  const slider = page.getByRole("slider", { name: /Mood/ });
  await slider.focus();
  await page.keyboard.press("End");
  const after = await page.$$eval(".theme-top .pick a.cover-card", (l) => l.map((a) => a.getAttribute("href")));
  assert.notDeepEqual(after, before, "the mood slider re-sorts the picks");
  assert.deepEqual([...after].sort(), [...before].sort());
  assert.equal(await wide(), false);
  const themeUrl = page.url();
  for (const [width, height] of [[1024, 768], [768, 1024], [390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.goto(themeUrl);
    await page.locator(".theme-top .pick").first().waitFor();
    assert.equal(await wide(), false, `no sideways page scroll at ${width}`);
    await page.screenshot({ path: `${out}/theme-${width}.png` });
  }
  await page.setViewportSize({ width: 1440, height: 900 });

  // Rows seen and opened were counted for this person.
  await page.goto(base + "/discover");
  await page.locator(".for-you .shelf").first().waitFor();
  await page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
  await page.waitForTimeout(500);

  // On a title: thumbs that remember; a thumbs-down asks why.
  await page.goto(base + "/title/tv/101");
  const down = page.locator(".hero-icons button.liked").nth(1);
  await down.waitFor();
  assert.equal(await down.getAttribute("aria-pressed"), "false");
  await down.click();
  await page.locator(".hero-why").getByRole("button", { name: "Too slow" }).click();
  await page.waitForTimeout(300);
  const said = await context.request.get(`${base}/api/v1/recommendations/verdict/tv/101`, { headers });
  assert.deepEqual(await said.json(), { verdict: "disliked", reason: "slow" });
  await page.reload();
  await page.locator(".hero-icons button.liked").nth(1).waitFor();
  assert.equal(
    await page.locator(".hero-icons button.liked").nth(1).getAttribute("aria-pressed"),
    "true",
  );
  await page.locator(".hero-icons button.liked").nth(1).click(); // pressed again: forgotten
  await page.waitForTimeout(300);
  const cleared = await context.request.get(`${base}/api/v1/recommendations/verdict/tv/101`, { headers });
  assert.deepEqual(await cleared.json(), { verdict: "", reason: "" });

  assert.deepEqual(errors, []);
  await browser.close();
  console.log(JSON.stringify({ passed: true, shelves: true, liked: true, why: true, theme: true, opened_ms: opened }));
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

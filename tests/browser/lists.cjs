/* Each person's own list, apart from the household's collection: a child who
   can only watch gets For you from what's here on the Guide and asks for the
   rest; a parent sees the ask under Asked for and answers it; their titles
   (the Library's Yours) are theirs alone, each title's status changed where
   it is. Run after for-you.cjs
   on the isolated fixture server. */
const { chromium } = require(
  process.env.SPARROW_PLAYWRIGHT ||
    require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }),
);
const AxeBuilder = require(require.resolve("@axe-core/playwright", { paths: [process.cwd() + "/frontend"] })).default;
const fs = require("node:fs");
const assert = require("node:assert/strict");
const base = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const out = process.env.SPARROW_VISUAL_OUT || "tests/browser/artifacts/lists";
fs.mkdirSync(out, { recursive: true });
const headers = { "X-Sparrow-Request": "1" };

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.SPARROW_CHROME || "/usr/bin/google-chrome",
    headless: true,
    args: ["--no-sandbox"],
  });
  const errors = [];
  const audits = [];
  async function context(username) {
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 710 }, reducedMotion: "reduce", serviceWorkers: "block" });
    const login = await ctx.request.post(base + "/api/v1/auth/login", { headers, data: { username, password: "fixture-password-123" } });
    assert.equal(login.status(), 200, await login.text());
    const page = await ctx.newPage();
    page.on("pageerror", (error) => errors.push(error.message));
    return { ctx, page };
  }
  async function audit(page, name) {
    const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    audits.push({ name, violations: result.violations.map((v) => ({ id: v.id, nodes: v.nodes.map((n) => n.target) })) });
  }
  const wide = (page) => page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
  const hrefsOfShelf = (titles) => titles.map((t) => `/title/${t.key.replace(":", "/")}`);

  const parent = await context("owner");
  // Server setup set aside, so the Guide opens (as later in the suite).
  await parent.ctx.request.patch(base + "/api/v1/admin/onboarding", { headers, data: { deferred: true } });
  // A child's account: watch only.
  const invite = await (await parent.ctx.request.post(base + "/api/v1/admin/invitations", { headers, data: { role: "viewer" } })).json();
  const childName = "kid" + Date.now();
  const kidCtx = await browser.newContext({ viewport: { width: 1440, height: 710 }, reducedMotion: "reduce", serviceWorkers: "block" });
  const joined = await kidCtx.request.post(base + "/api/v1/auth/join", {
    headers,
    data: { invitation: invite.path.split("#")[1], name: "Robin", username: childName, password: "fixture-password-123" },
  });
  assert.equal(joined.status(), 200, await joined.text());
  await kidCtx.request.patch(base + "/api/v1/preferences", { headers, data: { values: {} } });
  const kid = { ctx: kidCtx, page: await kidCtx.newPage() };
  kid.page.on("pageerror", (error) => errors.push(error.message));
  const say = (who, media_type, tmdb_id, verdict) =>
    who.ctx.request.post(base + "/api/v1/recommendations/feedback", { headers, data: { media_type, tmdb_id, verdict, reason: "" } });
  // What Robin watched and thought, on their own account.
  await say(kid, "movie", 102, "liked");
  await say(kid, "movie", 103, "seen");
  await say(kid, "tv", 104, "seen");

  // Home: For you is what's here, best first; nothing from the wider catalogue.
  await kid.page.goto(base + "/");
  const row = kid.page.locator("section:has(#for-you-here)");
  await row.locator("a.cover-card").first().waitFor({ timeout: 30000 });
  const hrefs = await row.locator("a.cover-card").evaluateAll((links) => links.map((a) => a.getAttribute("href")));
  const here = await (await kid.ctx.request.get(base + "/api/v1/catalogue")).json();
  const stored = new Set(here.map((i) => `/title/${i.media_type}/${i.tmdb_id}`));
  const picks = (await (await kid.ctx.request.get(base + "/api/v1/recommendations/here")).json()).titles
    .map((t) => `/title/${t.media_type}/${t.tmdb_id}`);
  assert.ok(picks.length >= 3, "picks from what's here");
  assert.deepEqual(hrefs.slice(0, picks.length), picks, "the picks come first");
  assert.ok(hrefs.every((h) => stored.has(h)), "everything in the row is here");
  for (const watched of ["/title/movie/102", "/title/movie/103", "/title/tv/104"])
    assert.ok(!picks.includes(watched), "no pick they've watched");
  assert.equal(await kid.page.locator(".for-you").count(), 0, "no picks from beyond the collection");
  await kid.page.screenshot({ path: `${out}/guide-watch-only.png` });
  await audit(kid.page, "guide-watch-only");
  // For you starts on the first screen.
  const top = await row.evaluate((section) => section.getBoundingClientRect().top);
  assert.ok(top <= 710, `For you starts on the first screen (${Math.round(top)})`);
  await kid.page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await wide(kid.page), false, "Guide with For you: no sideways scroll at 390");
  await kid.page.screenshot({ path: `${out}/guide-watch-only-390.png` });
  await kid.page.setViewportSize({ width: 1440, height: 710 });
  // Search: a title that isn't here can be asked for.
  await kid.page.goto(base + "/");
  await kid.page.getByRole("searchbox", { name: "Find a film or series" }).waitFor();
  assert.equal(await kid.page.locator(".for-you").count(), 0, "no For you on Find for someone who can only watch");
  await kid.page.getByRole("searchbox", { name: "Find a film or series" }).fill("Dust");
  const dust = kid.page.locator(".results li", { hasText: "Dust and Lanterns" });
  await dust.waitFor();
  await dust.getByRole("button", { name: "Ask for Dust and Lanterns" }).click();
  await dust.getByRole("button", { name: "Asked for Dust and Lanterns" }).waitFor();
  assert.equal(await dust.getByRole("button", { name: /^Save/ }).count(), 0);
  await kid.page.screenshot({ path: `${out}/find-ask.png` });
  await audit(kid.page, "find-ask");
  await kid.page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await wide(kid.page), false, "Find with Ask: no sideways scroll at 390");
  await kid.page.screenshot({ path: `${out}/find-ask-390.png` });
  await kid.page.setViewportSize({ width: 1440, height: 710 });
  // The title page says so.
  await kid.page.goto(base + "/title/movie/242");
  const asked = kid.page.getByRole("button", { name: "Asked", exact: true });
  await asked.waitFor();
  assert.equal(await asked.getAttribute("aria-pressed"), "true");
  await kid.page.screenshot({ path: `${out}/title-asked.png` });

  // The parent: under Asked for on Home, Request or Not now.
  await parent.page.goto(base + "/");
  const ask = parent.page.locator(".ask-slot", { hasText: "Dust and Lanterns" });
  await ask.waitFor({ timeout: 15000 });
  assert.match(await ask.innerText(), /Robin asked for it/);
  await parent.page.screenshot({ path: `${out}/guide-ask.png` });
  await audit(parent.page, "guide-ask");
  await parent.page.goto(base + "/title/movie/242");
  await parent.page.getByText("Robin asked for this.").waitFor();
  await parent.page.goto(base + "/");
  await ask.getByRole("button", { name: "Not now" }).click();
  await ask.waitFor({ state: "detached" });
  // Robin sees it.
  await kid.page.goto(base + "/title/movie/242");
  await kid.page.getByText("Not now.").waitFor();
  await kid.page.getByRole("button", { name: "Ask again" }).click();
  await kid.page.getByRole("button", { name: "Asked", exact: true }).waitFor();
  // Request opens straight from the ask.
  await parent.page.goto(base + "/");
  await parent.page.locator(".ask-slot", { hasText: "Dust and Lanterns" }).getByRole("link", { name: "Request" }).click();
  await parent.page.getByRole("dialog").waitFor();
  await parent.page.screenshot({ path: `${out}/request-from-ask.png` });
  await parent.page.keyboard.press("Escape");

  // Robin's titles (the Library's Yours): theirs, each status changeable; the parent's doesn't have it.
  await kid.page.goto(base + "/library?from=yours&view=covers");
  const card = (title) => kid.page.locator(".lib-covers .lib-card", { hasText: title });
  await card("Dust and Lanterns").waitFor();
  assert.equal(await card("Dust and Lanterns").locator(".lib-status").getAttribute("data-value"), "want");
  assert.match(await card("Dust and Lanterns").innerText(), /Waiting for OK/);
  const loved = await (await kid.ctx.request.get(base + "/api/v1/recommendations/list")).json();
  const named = Object.fromEntries(loved.titles.map((t) => [t.tmdb_id, t]));
  assert.equal(named[102].rating, "loved");
  assert.equal(named[103].status, "watched");
  await kid.page.screenshot({ path: `${out}/library-yours-child.png`, fullPage: true });
  await audit(kid.page, "library-yours-child");
  // The shared dropdown: open the card's status, pick from the listbox.
  const pick = async (title, option) => {
    await card(title).locator(".lib-status").click();
    await kid.page
      .getByRole("listbox")
      .getByRole("option")
      .filter({ has: kid.page.locator(".dd-text > span", { hasText: option }) })
      .click();
  };
  await pick(named[103].title, /^Dropped$/);
  for (let i = 0; i < 20; i++) {
    const now = await (await kid.ctx.request.get(base + "/api/v1/recommendations/list")).json();
    if (now.titles.find((t) => t.tmdb_id === 103)?.status === "dropped") break;
    await kid.page.waitForTimeout(150);
  }
  assert.equal((await (await kid.ctx.request.get(base + "/api/v1/recommendations/list")).json()).titles.find((t) => t.tmdb_id === 103).status, "dropped");
  await pick(named[104].title, /^Take off your list$/);
  await card(named[104].title).waitFor({ state: "detached" });
  const after = await (await kid.ctx.request.get(base + "/api/v1/recommendations/list")).json();
  assert.ok(!after.titles.some((t) => t.tmdb_id === 104), "taken off");
  await kid.page.setViewportSize({ width: 390, height: 844 });
  await kid.page.reload();
  await card("Dust and Lanterns").waitFor();
  assert.equal(await wide(kid.page), false, "Library, Yours: no sideways scroll at 390");
  await kid.page.screenshot({ path: `${out}/library-yours-child-390.png` });
  const theirs = await (await parent.ctx.request.get(base + "/api/v1/recommendations/list")).json();
  assert.ok(!theirs.titles.some((t) => [102, 103].includes(t.tmdb_id) && t.verdict === null && !t.seen_here), "Robin's marks aren't the parent's");
  assert.ok(!theirs.titles.some((t) => t.tmdb_id === 242 && t.content === "asked"));

  // The parent's Library: the home library (a house on each), then their own titles in grey.
  // An address from before (?show=here) opens Home library.
  await parent.page.goto(base + "/library?view=covers&show=here");
  await parent.page.locator(".lib-covers .cover-card").first().waitFor();
  for (const name of ["Everything", "Home library", "Yours"])
    await parent.page.getByRole("group", { name: "Show" }).getByRole("button", { name: new RegExp(`^${name} `) }).waitFor();
  await parent.page.getByRole("group", { name: "Show" }).getByRole("button", { name: /^Home library /, pressed: true }).waitFor();
  const coming = new Set(
    hrefsOfShelf((await (await parent.ctx.request.get(base + "/api/v1/shelf")).json()).coming),
  );
  const guideHrefs = await parent.page.locator(".lib-covers a.cover-card").evaluateAll((links) => links.map((a) => a.getAttribute("href")));
  assert.ok(guideHrefs.length && guideHrefs.every((h) => stored.has(h) || coming.has(h)), "Home library is what's stored or coming");
  await parent.page.screenshot({ path: `${out}/guide-collection.png` });
  // Not here in the parent's Library: their own list or the household's kept
  // titles, never Robin's list.
  const hrefsOf = (titles) => titles.map((t) => `/title/${t.media_type}/${t.tmdb_id}`);
  const parentOwn = new Set([
    ...hrefsOf((await (await parent.ctx.request.get(base + "/api/v1/recommendations/list")).json()).titles),
    ...hrefsOf((await (await parent.ctx.request.get(base + "/api/v1/shelf")).json()).not_stored),
  ]);
  await parent.page.goto(base + "/library?view=covers");
  await parent.page.getByRole("group", { name: "Show" }).waitFor();
  await parent.page.waitForTimeout(300);
  const parentNotHere = await parent.page.locator(".lib-card.not_here a.cover-card").evaluateAll((links) => links.map((a) => a.getAttribute("href")));
  assert.ok(parentNotHere.every((h) => parentOwn.has(h)), "the parent's Library: their own list, not Robin's");
  // Someone who can only watch: their own list, never the household's kept titles.
  const mineHrefs = new Set(
    (await (await kid.ctx.request.get(base + "/api/v1/recommendations/list")).json()).titles.map(
      (t) => `/title/${t.media_type}/${t.tmdb_id}`,
    ),
  );
  await kid.page.setViewportSize({ width: 1440, height: 710 });
  await kid.page.goto(base + "/library?view=covers");
  await kid.page.getByRole("group", { name: "Show" }).waitFor();
  await kid.page.waitForTimeout(300);
  const kidNotHere = await kid.page.locator(".lib-card.not_here a.cover-card").evaluateAll((links) => links.map((a) => a.getAttribute("href")));
  assert.ok(kidNotHere.every((h) => mineHrefs.has(h)), "someone who can only watch: no kept titles");

  // Taking the heart off a title whose heart was all there was: it stays on
  // their list (Watched), and Undo shows for five seconds.
  const kidList = async () => (await (await kid.ctx.request.get(base + "/api/v1/recommendations/list")).json()).titles;
  const lovedOne = async () => (await kidList()).find((t) => t.tmdb_id === 102);
  const lovedTitle = named[102].title;
  await kid.page.goto(base + "/library?view=list");
  const heart = (pressed) => kid.page.getByRole("button", { name: `Loved: ${lovedTitle}`, exact: true, pressed });
  await heart(true).waitFor();
  await heart(true).click();
  const undo = kid.page.getByRole("status").getByRole("button", { name: "Undo" });
  await undo.waitFor();
  await heart(false).waitFor();
  await kid.page.screenshot({ path: `${out}/library-undo.png` });
  await audit(kid.page, "library-undo");
  await undo.click();
  await heart(true).waitFor();
  for (let i = 0; i < 30 && (await lovedOne())?.rating !== "loved"; i++) await kid.page.waitForTimeout(150);
  assert.equal((await lovedOne())?.rating, "loved", "Undo puts the heart back");
  await heart(true).click();
  await undo.waitFor();
  for (let i = 0; i < 30 && (await lovedOne())?.rating; i++) await kid.page.waitForTimeout(150);
  const kept = await lovedOne();
  assert.ok(kept, "the heart off: still on their list");
  assert.deepEqual([kept.status, kept.rating], ["watched", null]);
  await kid.page.getByRole("status").waitFor({ state: "detached", timeout: 8000 });

  fs.writeFileSync(`${out}/lists-results.json`, JSON.stringify({ errors, audits }, null, 2));
  await browser.close();
  if (errors.length || audits.some((a) => a.violations.length))
    throw new Error("List checks failed: " + JSON.stringify({ errors, audits }));
  console.log(JSON.stringify({ passed: true, picks: hrefs.length }));
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

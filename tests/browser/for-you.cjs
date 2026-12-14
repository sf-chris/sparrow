/* For you on Home: picks, shelves, Seen it → Liked it?, Not for me → why,
   Your taste (set by hand, and talked through), a shelf's theme page with its moods, thumbs on
   a title, the Library's Yours and Home library, and saved titles in the guide. Use the isolated fixture server after check.cjs. */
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
  // Home showed popular picks before anything was watched; looking again
  // now makes them theirs.
  for (let i = 0; i < 120; i++) {
    const now = await (await context.request.get(`${base}/api/v1/recommendations`, { headers })).json();
    if (now.state !== "running" && !now.cold) break;
    await new Promise((done) => setTimeout(done, 500));
  }
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const wide = () =>
    page.evaluate(() => document.documentElement.scrollWidth > innerWidth);

  await page.goto(base + "/");
  await page.locator(".for-you-row .pick").first().waitFor({ timeout: 30000 });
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
      () => document.querySelector(".for-you .shelf .shelf-row").scrollLeft > 0,
    );
  }
  assert.equal(await wide(), false);

  // More at the bottom of Tonight adds rows each press, named unlike any row
  // already on the page, without moving the page.
  const shelfNames = () => page.$$eval(".home-main .shelf h3", (h) => h.map((x) => x.textContent.trim()));
  const onPage = await shelfNames();
  const moreButton = page.locator(".more-button");
  await moreButton.scrollIntoViewIfNeeded();
  const scrolledTo = await page.evaluate(() => scrollY);
  await moreButton.click();
  await page.locator(".more-rows .shelf").first().waitFor({ timeout: 30000 });
  const moreNames = await page.$$eval(".more-rows .shelf h3", (h) => h.map((x) => x.textContent.trim()));
  assert.ok(moreNames.length >= 1, "More adds rows");
  for (const name of moreNames) assert.ok(!onPage.includes(name), `${name} was already on the page`);
  assert.equal(new Set(moreNames).size, moreNames.length);
  const morePresses = [moreNames];
  assert.ok(Math.abs((await page.evaluate(() => scrollY)) - scrolledTo) < 4, "the page stays put");
  await page.locator(".more-rows .shelf .pick").first().waitFor();
  await page.screenshot({ path: `${out}/more.png` });
  // Again: more new rows, or an honest word that there's nothing else.
  if (await moreButton.isVisible()) {
    await moreButton.click();
    await page.waitForFunction(
      (n) => document.querySelectorAll(".more-rows .shelf").length > n || document.querySelector(".more-note"),
      moreNames.length,
    );
    const moreAgain = await page.$$eval(".more-rows .shelf h3", (h) => h.map((x) => x.textContent.trim()));
    assert.equal(new Set(moreAgain).size, moreAgain.length, "no row twice");
    for (const name of moreAgain) assert.ok(!onPage.includes(name), `${name} was already on the page`);
    morePresses.push(moreAgain.slice(moreNames.length));
  }
  assert.equal(await wide(), false);
  await page.locator(".more-end, .more-note").last().scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${out}/more-again.png` });
  // Open a title from a More row and come back: the rows More added are still there.
  const moreShown = await page.locator(".more-rows .shelf").count();
  await page.locator(".more-rows .shelf .pick a.cover-card").first().click();
  await page.waitForURL((url) => url.pathname !== "/");
  await page.goBack();
  await page.locator(".more-rows .shelf").nth(moreShown - 1).waitFor({ timeout: 5000 });
  assert.equal(await page.locator(".more-rows .shelf").count(), moreShown, "More rows kept on return");
  // A phone shows Tonight in one column: More and its rows stay at the bottom.
  const wideSize = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 844 });
  const moreGap = await page.evaluate(() => {
    const more = document.querySelector(".more-rows");
    const others = [...document.querySelectorAll(".home-columns section")].filter(
      (s) => !more.contains(s) && s.offsetParent,
    );
    return more.getBoundingClientRect().top - Math.max(...others.map((s) => s.getBoundingClientRect().bottom));
  });
  assert.ok(moreGap >= 0, `More sits below Tonight's other rows on a phone (${moreGap})`);
  await page.setViewportSize(wideSize);

  // A shelf with a theme page: See all opens it, read not made, fast. Theme
  // pages are written just after a set; this set's, before the answers and
  // the taste below narrow the fixture's small catalogue.
  const themed = async () =>
    ((await (await context.request.get(`${base}/api/v1/recommendations`, { headers })).json()).shelves || [])
      .some((row) => row.theme);
  for (let i = 0; i < 120 && !(await themed()); i++) await new Promise((done) => setTimeout(done, 500));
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
  // Moods the page's titles differ on; one re-picks the top row from the page.
  const before = await page.$$eval(".theme-top .pick a.cover-card", (l) => l.map((a) => a.getAttribute("href")));
  const themeMoods = page.getByRole("radiogroup", { name: "In the mood for" });
  assert.equal(await themeMoods.getByRole("radio", { name: "Any" }).getAttribute("aria-checked"), "true");
  const offered = (await themeMoods.getByRole("radio").allTextContents()).map((t) => t.trim());
  const moodRadio = (name) => themeMoods.getByRole("radio", { name: new RegExp(`^${name}(,|$)`) });
  assert.ok(offered.length >= 2 && offered.length <= 6, `moods offered: ${offered}`);
  let changed = false;
  for (const name of offered.slice(1)) {
    await moodRadio(name).click();
    const after = await page.$$eval(".theme-top .pick a.cover-card", (l) => l.map((a) => a.getAttribute("href")));
    changed ||= JSON.stringify(after) !== JSON.stringify(before);
    const onPage = await page.$$eval(".theme-page .pick a.cover-card", (l) => l.map((a) => a.getAttribute("href")));
    assert.equal(onPage.length, new Set(onPage).size, "still a title once on the page");
  }
  assert.ok(changed, "a mood changes the top picks");
  await moodRadio(offered[1]).click();
  await page.screenshot({ path: `${out}/theme-mood.png` });
  await themeMoods.getByRole("radio", { name: "Any" }).click();
  assert.deepEqual(
    await page.$$eval(".theme-top .pick a.cover-card", (l) => l.map((a) => a.getAttribute("href"))),
    before,
    "Any puts it back",
  );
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
  await page.goto(base + "/");
  await page.locator(".for-you-row .pick").first().waitFor({ timeout: 30000 });

  // A pick has the Library's status menu and heart: Watched, then Loved.
  // Marked, it stays where it is.
  const choose = async (card, option) => {
    await card.locator(".pick-marks .dd-pill").click();
    await page
      .getByRole("listbox")
      .getByRole("option")
      .filter({ has: page.locator(".dd-text > span", { hasText: option }) })
      .click();
  };
  const first = page.locator(".for-you-row .pick").first();
  const title = (await first.locator(".cover-title").innerText()).trim();
  const href = await first.locator("a.cover-card").getAttribute("href");
  await choose(first, /^Watched$/);
  await first.getByRole("button", { name: `Loved: ${title}` }).click();
  await first.getByRole("button", { name: `Loved: ${title}`, pressed: true }).waitFor();
  assert.equal(await first.locator(".pick-marks .dd-pill").getAttribute("data-value"), "watched");
  await page.screenshot({ path: `${out}/pick-marked.png` });
  const gone = (link) =>
    page.waitForFunction(
      (h) => ![...document.querySelectorAll(".for-you .pick a.cover-card")]
        .some((a) => a.getAttribute("href") === h),
      link,
    );
  const verdictOf = async (link) => {
    const [, kind, id] = link.match(/\/title\/(movie|tv)\/(\d+)/);
    const answer = await context.request.get(
      `${base}/api/v1/recommendations/verdict/${kind}/${id}`, { headers });
    return answer.json();
  };
  for (let i = 0; i < 20 && (await verdictOf(href)).rating !== "liked"; i++) await page.waitForTimeout(150);
  assert.deepEqual(await verdictOf(href), { verdict: "seen", rating: "liked", reason: "" });
  assert.equal(
    await page.locator(`.for-you-row .pick:has(a.cover-card[href='${href}'])`).count(),
    1,
    "a marked pick stays where it is",
  );

  // Not for me asks why, in a tap; the answer is kept with it and the pick goes.
  const next = page.locator(".for-you-row .pick:has(.dd-empty)").first();
  const nextTitle = (await next.locator(".cover-title").innerText()).trim();
  const nextHref = await next.locator("a.cover-card").getAttribute("href");
  await choose(next, /^Not for me$/);
  await page.locator(".for-you-row .pick", { hasText: nextTitle }).getByText("Not for you because…").waitFor();
  await page.screenshot({ path: `${out}/why-not.png` });
  await page.locator(".for-you-row .pick", { hasText: nextTitle }).getByRole("button", { name: "Too dark" }).click();
  await gone(nextHref);
  assert.deepEqual(await verdictOf(nextHref), { verdict: "dismiss", rating: "", reason: "dark" });

  // Your taste, set by hand: genres to see more of or keep out, moods in
  // plain words, their own words; one Save keeps it.
  await context.request.put(`${base}/api/v1/recommendations/taste`, {
    headers, data: { more: [], out: [], moods: [] }, // from scratch on a reused state
  });
  await context.request.delete(`${base}/api/v1/recommendations/guide`, { headers });
  await page.reload();
  await page.getByRole("button", { name: "Your taste" }).click();
  const sheet = page.getByRole("dialog", { name: "Your taste" });
  await sheet.waitFor();
  // It opens on talking it through.
  assert.equal(await sheet.getByRole("tab", { name: "Talk it through" }).getAttribute("aria-selected"), "true");
  await sheet.getByRole("tab", { name: "Set it yourself" }).click();
  const words = `More lighthouses, fewer storms (${Date.now() % 1000}).`;
  const genres = sheet.getByRole("group", { name: "Genres" });
  const keepOut = sheet.getByRole("group", { name: "Keep out" });
  const moods = sheet.getByRole("group", { name: "Moods" });
  // A genre: tap once for more of it, again to keep it out, again for neither.
  await genres.getByRole("button", { name: "Mystery", exact: true }).click();
  await genres.getByRole("button", { name: "Western", exact: true }).click();
  await genres.getByRole("button", { name: "Western: more of" }).click();
  await genres.getByRole("button", { name: "Drama", exact: true }).click();
  await genres.getByRole("button", { name: "Drama: more of" }).click();
  await genres.getByRole("button", { name: "Drama: keep out" }).click();
  await genres.getByRole("button", { name: "Drama", exact: true }).waitFor();
  await keepOut.getByRole("button", { name: "Gore" }).click();
  // Moods: one per dial, so Light-hearted replaces Dark.
  await moods.getByRole("button", { name: "Dark", exact: true }).click();
  await moods.getByRole("button", { name: "Light-hearted" }).click();
  assert.equal(await moods.getByRole("button", { name: "Dark", exact: true }).getAttribute("aria-pressed"), "false");
  await sheet.getByRole("textbox", { name: "In your words" }).fill(words);
  await page.screenshot({ path: `${out}/taste.png` });
  await sheet.getByRole("button", { name: "Save" }).click();
  await sheet.waitFor({ state: "hidden" });
  let view = await (await context.request.get(`${base}/api/v1/recommendations`, { headers })).json();
  assert.equal(view.note, words);
  assert.deepEqual(view.stated, { more: ["Mystery"], out: ["Western", "gore"], moods: ["Light-hearted"] });
  // Opened again, it shows what was kept.
  await page.getByRole("button", { name: "Your taste" }).click();
  await sheet.getByRole("tab", { name: "Set it yourself" }).click();
  await genres.getByRole("button", { name: "Mystery: more of" }).waitFor();
  await genres.getByRole("button", { name: "Western: keep out" }).waitFor();
  assert.equal(await moods.getByRole("button", { name: "Light-hearted" }).getAttribute("aria-pressed"), "true");

  // Talked through: titles to tap, a choice, then the changes to save.
  await sheet.getByRole("tab", { name: "Talk it through" }).click();
  const talk = sheet.getByRole("log", { name: "Talking it through" });
  await talk.getByText("What are you after lately?").waitFor();
  await page.screenshot({ path: `${out}/talk-start.png` });
  await sheet.getByRole("textbox", { name: "Tell Sparrow" }).fill("I want to get into island mysteries");
  await sheet.getByRole("button", { name: "Send" }).click();
  await talk.getByText("I want to get into island mysteries").waitFor();
  const fog = talk.getByRole("button", { name: /Fogbound/ });
  await fog.waitFor({ timeout: 15000 });
  await page.screenshot({ path: `${out}/talk-titles.png` });
  await fog.click();
  await talk.getByRole("button", { name: /Saltmarsh/ }).click();
  assert.equal(await fog.getAttribute("aria-pressed"), "true");
  await page.screenshot({ path: `${out}/talk-picked.png` });
  await talk.getByRole("button", { name: "These 2" }).click();
  await talk.getByRole("button", { name: "Films", exact: true }).click({ timeout: 15000 });
  const proposal = talk.locator(".talk-proposal");
  await proposal.waitFor({ timeout: 15000 });
  await page.screenshot({ path: `${out}/talk-proposal.png` });
  // What they already have isn't proposed again (Mystery, gore); leave one out.
  assert.equal(await proposal.getByRole("checkbox").count(), 4);
  await proposal.getByRole("checkbox", { name: /To your list\s*Saltmarsh/ }).uncheck();
  await proposal.getByRole("button", { name: "Save" }).click();
  await talk.getByText("Saved. Your next picks will follow.").waitFor();
  view = await (await context.request.get(`${base}/api/v1/recommendations`, { headers })).json();
  assert.deepEqual(view.stated.moods, ["Light-hearted", "Gripping"]);
  assert.ok(view.prompts.some((p) => p.text === "Island mysteries with a slow burn"), "the shelf it proposed");
  const saved = await (await context.request.get(`${base}/api/v1/recommendations/list`, { headers })).json();
  assert.ok(JSON.stringify(saved).includes("Fogbound"), "titles picked go to their list");
  assert.ok(!JSON.stringify(saved).includes("Saltmarsh"), "one left out stays off it");
  // The settings show what the conversation saved.
  await sheet.getByRole("tab", { name: "Set it yourself" }).click();
  assert.equal(await moods.getByRole("button", { name: "Gripping" }).getAttribute("aria-pressed"), "true");
  await sheet.getByRole("tab", { name: "Talk it through" }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForFunction(() => {
    const box = document.querySelector("dialog[open]").getBoundingClientRect();
    return box.width >= innerWidth - 1 && box.height >= innerHeight - 1;
  }, null, { timeout: 5000 }); // a screen of its own on a phone
  await page.screenshot({ path: `${out}/talk-390.png` });
  await sheet.getByRole("tab", { name: "Set it yourself" }).click();
  await page.screenshot({ path: `${out}/taste-390.png` });
  await page.setViewportSize({ width: 1440, height: 900 });
  await sheet.getByRole("button", { name: "Cancel" }).click();
  await sheet.waitFor({ state: "hidden" });


  // Rows seen and opened were counted for this person.
  await page.goto(base + "/");
  await page.locator(".for-you .shelf").first().waitFor();
  await page.evaluate(() => window.dispatchEvent(new Event("pagehide")));
  await page.waitForTimeout(500);

  // On a title: thumbs that remember; a thumbs-down asks why.
  await page.goto(base + "/title/tv/101");
  const down = page.locator(".hero-icons button.liked").nth(2);
  await down.waitFor();
  assert.equal(await down.getAttribute("aria-pressed"), "false");
  await down.click();
  await page.locator(".hero-why").getByRole("button", { name: "Too slow" }).click();
  await page.waitForTimeout(300);
  const said = await context.request.get(`${base}/api/v1/recommendations/verdict/tv/101`, { headers });
  assert.deepEqual(await said.json(), { verdict: "", rating: "disliked", reason: "slow" });
  await page.reload();
  await page.locator(".hero-icons button.liked").nth(2).waitFor();
  assert.equal(
    await page.locator(".hero-icons button.liked").nth(2).getAttribute("aria-pressed"),
    "true",
  );
  await page.locator(".hero-icons button.liked").nth(2).click(); // pressed again: forgotten
  await page.waitForTimeout(300);
  const cleared = await context.request.get(`${base}/api/v1/recommendations/verdict/tv/101`, { headers });
  assert.deepEqual(await cleared.json(), { verdict: "", rating: "", reason: "" });

  // Save to your list from a title page (one not in the library): nothing
  // downloads; it's on Your list.
  await page.goto(base + "/title/movie/202");
  const save = page.locator(".hero-icons button.liked").nth(0);
  await save.waitFor();
  assert.match(await save.getAttribute("aria-label"), /to your list/);
  await save.click();
  await page.waitForTimeout(300);
  const wanted = await context.request.get(`${base}/api/v1/recommendations/verdict/movie/202`, { headers });
  assert.equal((await wanted.json()).verdict, "want");
  // Your list is the Library's Yours now: the old address lands there.
  await page.goto(base + "/your-list");
  await page.waitForURL((url) => url.pathname === "/library" && url.searchParams.get("from") === "yours");
  await page.getByRole("button", { name: "Covers", exact: true }).click();
  const yours = (title) => page.locator(".lib-covers .lib-card", { hasText: title });
  await yours("The Glass Orchard").waitFor();
  const status = (title) => yours(title).locator(".lib-status").getAttribute("data-value");
  assert.equal(await status("The Glass Orchard"), "want");
  // Yours: only titles they've marked (each has a status of theirs).
  const yourStatuses = await page.locator(".lib-covers .lib-card .lib-status").evaluateAll((menus) =>
    menus.map((m) => m.getAttribute("data-value")),
  );
  assert.ok(yourStatuses.length && yourStatuses.every(Boolean), "Yours: only what they've marked");
  // Not in the home library: a grey cover, no house, no words for it.
  const orchard = yours("The Glass Orchard");
  assert.match(await orchard.getAttribute("class"), /\bnot_here\b/);
  assert.equal(await orchard.locator(".home-badge").count(), 0);
  assert.match(
    await orchard.locator(".cover img, .cover-empty").first().evaluate((el) => getComputedStyle(el).filter),
    /grayscale/,
  );
  assert.doesNotMatch(await orchard.innerText(), /not (stored|here)/i);
  // Where they are with it and what they thought are apart: Loved and To
  // watch together (a rewatch).
  await orchard.getByRole("button", { name: "Loved: The Glass Orchard" }).click();
  await orchard.getByRole("button", { name: "Loved: The Glass Orchard", pressed: true }).waitFor();
  assert.equal(await status("The Glass Orchard"), "want");
  const orchardMarks = async () =>
    (await context.request.get(`${base}/api/v1/recommendations/verdict/movie/202`, { headers })).json();
  for (let i = 0; i < 20 && (await orchardMarks()).rating !== "liked"; i++) await page.waitForTimeout(150);
  assert.deepEqual(await orchardMarks(), { verdict: "want", rating: "liked", reason: "" });
  await page.reload();
  await orchard.getByRole("button", { name: "Loved: The Glass Orchard", pressed: true }).waitFor();
  assert.equal(await status("The Glass Orchard"), "want");
  // The broken heart sits beside it, off.
  await orchard.getByRole("button", { name: "Didn’t like: The Glass Orchard", pressed: false }).waitFor();
  // Bring a list over from the Library: pasted titles, marked Loved; matched in the background.
  await page.getByRole("button", { name: "Bring your list" }).click();
  await page.locator("#bring-text").fill("Salt and Iron\nNot A Real Title At All");
  await page.getByRole("button", { name: "Add to your list", exact: true }).click();
  await page.getByText(/Added 1 of 2/).waitFor({ timeout: 15000 });
  await page.getByText("Couldn’t find: Not A Real Title At All").waitFor();
  await yours("Salt and Iron").waitFor();
  assert.equal(await status("Salt and Iron"), "watched");
  await yours("Salt and Iron").getByRole("button", { name: "Loved: Salt and Iron", pressed: true }).waitFor();
  const jobs = await context.request.get(`${base}/api/jobs`, { headers });
  const requested = (await jobs.json()).filter?.((job) => /Salt and Iron/.test(job.title || "")) || [];
  assert.equal(requested.length, 0, "a list brought over downloads nothing");
  await page.screenshot({ path: `${out}/library-yours.png`, fullPage: true });
  for (const width of [390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.reload();
    await yours("The Glass Orchard").waitFor();
    assert.equal(await wide(), false, `Library, Yours: no sideways page scroll at ${width}`);
    await page.screenshot({ path: `${out}/library-yours-${width}.png` });
  }
  await page.setViewportSize({ width: 1440, height: 710 });

  // Saving is personal: their Library holds the home library plus their own
  // titles; what they saved that isn't here is grey, with no house on it.
  await page.goto(base + "/library?view=covers");
  await page.locator(".lib-covers .cover-card").first().waitFor();
  await page.locator(".lib-card.not_here .cover-card[href='/title/movie/202']").waitFor();
  assert.equal(await page.locator(".lib-card.here .cover-card[href='/title/movie/202']").count(), 0);
  assert.doesNotMatch(await page.locator(".lib-card.here").allInnerTexts().then((t) => t.join("\n")), /Glass Orchard/);
  // Every stored title carries the house; none of theirs alone does.
  const hereCards = await page.locator(".lib-card.here").count();
  assert.ok(hereCards > 0);
  assert.equal(await page.locator(".lib-card.here .home-badge[aria-label='In the home library']").count(), hereCards);
  assert.equal(await page.locator(".lib-card.not_here .home-badge").count(), 0);
  // Home library: only what's stored or coming, each with its house.
  await page.getByRole("group", { name: "Show" }).getByRole("button", { name: /^Home library/ }).click();
  await page.waitForURL((url) => url.searchParams.get("from") === "home");
  await page.waitForFunction(() => !document.querySelector(".lib-card.not_here"));
  const homeClasses = await page.locator(".lib-card").evaluateAll((cards) => cards.map((c) => c.className));
  assert.ok(homeClasses.length && homeClasses.every((c) => /\b(here|coming)\b/.test(c)), "Home library: stored or coming");
  assert.equal(await page.locator(".lib-card .home-badge").count(), homeClasses.length);
  await page.screenshot({ path: `${out}/library-home.png`, fullPage: true });
  // Tonight's To watch row: See all opens the Library at To watch.
  await page.goto(base + "/");
  await page.locator('section[aria-labelledby="to-watch"]').getByRole("link", { name: "See all" }).click();
  await page.waitForURL((url) => url.pathname === "/library" && url.searchParams.get("status") === "want");
  await page.locator(".lib-card, .lib-entry", { hasText: "The Glass Orchard" }).first().waitFor();

  // Save from anywhere: To watch in a For you cover's menu, a bookmark on a
  // search result; saved stays put. Titles in the collection have none.
  await page.goto(base + "/");
  const firstPick = page.locator(".for-you-row .pick:has(.dd-empty)").first();
  await firstPick.waitFor({ timeout: 30000 });
  const pickHref = await firstPick.locator("a.cover-card").getAttribute("href");
  await choose(firstPick, /^To watch$/);
  const pickedMenu = page.locator(`.for-you-row .pick:has(a.cover-card[href='${pickHref}']) .pick-marks .dd-pill`);
  assert.equal(await pickedMenu.getAttribute("data-value"), "want");
  await page.mouse.move(0, 0);
  await page.screenshot({ path: `${out}/save-pick.png` });
  const listed = async () => (await (await context.request.get(`${base}/api/v1/recommendations/list`, { headers })).json())
    .titles.filter((t) => t.verdict === "want").map((t) => `/title/${t.media_type}/${t.tmdb_id}`);
  for (let i = 0; i < 20 && !(await listed()).includes(pickHref); i++) await page.waitForTimeout(150);
  assert.ok((await listed()).includes(pickHref), "the pick is on their list");
  await page.reload();
  const again = page.locator(`.for-you-row .pick:has(a.cover-card[href='${pickHref}'])`);
  await again.waitFor({ timeout: 30000 }); // still on the page
  // Shown once the list arrives (it loads beside the picks).
  await again.locator(".pick-marks .dd-pill[data-value='want']").waitFor({ timeout: 10000 });
  const finder = page.getByRole("searchbox", { name: "Find a film or series" });
  await finder.fill("Dust");
  const dust = page.locator(".results li", { hasText: "Dust and Lanterns" });
  await dust.waitFor();
  await page.screenshot({ path: `${out}/save-search-unsaved.png` });
  await dust.getByRole("button", { name: "Save Dust and Lanterns to your list" }).click();
  assert.equal(await dust.getByRole("button", { name: /Save/ }).getAttribute("aria-pressed"), "true");
  await page.screenshot({ path: `${out}/save-search.png` });
  for (let i = 0; i < 20 && !(await listed()).includes("/title/movie/242"); i++) await page.waitForTimeout(150);
  assert.ok((await listed()).includes("/title/movie/242"), "the search result is on their list");
  await finder.fill("Harbour");
  const owned = page.locator(".results li", { hasText: "Harbour Lights" });
  await owned.waitFor();
  assert.equal(await owned.getByRole("button", { name: /Save/ }).count(), 0, "in the collection: nothing to save");
  await page.screenshot({ path: `${out}/search-owned.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await finder.fill("Dust");
  await dust.waitFor();
  assert.equal(await wide(), false, "search with save: no sideways page scroll at 390");
  await page.screenshot({ path: `${out}/save-search-390.png` });
  await page.setViewportSize({ width: 1440, height: 710 });

  // Before keys: no catalogue shows the steps to connect it; no model, a note.
  const setup = async (catalogue, model) => {
    await page.route("**/api/v1/recommendations", async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      await route.fulfill({ response, json: { ...body, setup: { catalogue, model, admin: true } } });
    });
    await page.goto(base + "/");
  };
  await setup(false, false);
  await page.locator(".for-you-setup").waitFor();
  assert.ok((await page.locator(".for-you-setup").innerText()).includes("themoviedb.org"));
  assert.equal(await page.locator(".for-you-setup a[href='/settings/server']").count(), 1);
  await page.screenshot({ path: `${out}/setup-catalogue.png` });
  await page.unrouteAll();
  await page.evaluate(() => localStorage.removeItem("sparrow.for-you.model-note"));
  await setup(true, false);
  await page.locator(".for-you-model").waitFor();
  await page.locator(".for-you-model").getByRole("button", { name: "How" }).click();
  assert.ok((await page.locator(".for-you-model ol").innerText()).includes("API keys page"));
  await page.screenshot({ path: `${out}/setup-model.png` });
  await page.locator(".for-you-model").getByRole("button", { name: "Hide this" }).click();
  await page.reload();
  await page.locator(".for-you-row .pick").first().waitFor();
  assert.equal(await page.locator(".for-you-model").count(), 0, "hidden for good");
  await page.unrouteAll();

  assert.deepEqual(errors, []);
  await browser.close();
  console.log(JSON.stringify({ passed: true, shelves: true, liked: true, why: true, taste: true, talk: true, theme: true, save: true, list: true, guide: true, setup: true, opened_ms: opened, more: morePresses }));
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

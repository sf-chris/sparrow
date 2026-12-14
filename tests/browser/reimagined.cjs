/* The redesigned navigation, filters, artwork fallbacks and supporting dialogs. */
const { chromium } = require(
  process.env.SPARROW_PLAYWRIGHT ||
    require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }),
);
const AxeBuilder = require(
  require.resolve("@axe-core/playwright", {
    paths: [process.cwd() + "/frontend"],
  }),
).default;
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const base = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const out = process.env.SPARROW_VISUAL_OUT || "docs/reimagined-validation";
const { expect } = require(require.resolve("@playwright/test", { paths: [process.cwd() + "/frontend"] }));
fs.mkdirSync(out, { recursive: true });
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.SPARROW_CHROME || "/usr/bin/google-chrome",
    headless: true,
    args: ["--no-sandbox"],
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 1000 },
    reducedMotion: "reduce",
    serviceWorkers: "block",
  });
  const page = await context.newPage(),
    errors = [],
    results = [];
  page.on("pageerror", (error) => errors.push(error.message));
  async function snapshot(name, audit = false, widths = [390, 1440]) {
    for (const width of widths) {
      await page.setViewportSize({ width, height: width < 700 ? 844 : 1000 });
      // Media queries apply on the next frame after an emulated resize.
      await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
      await page.waitForTimeout(150);
      await page.evaluate(() => document.fonts.ready);
      // Covers on a shelf past the edge load only when scrolled to: wait a while, not for ever.
      await page.evaluate(() =>
        Promise.race([
          Promise.all(
            [...document.images].map((image) => image.decode().catch(() => {})),
          ),
          new Promise((done) => setTimeout(done, 5000)),
        ]),
      );
      const layout = await page.evaluate(() => ({
        overflow: document.documentElement.scrollWidth > innerWidth,
        // Broken: loaded with nothing to show, or still pending on screen.
        // Lazy images further down aren't requested yet (WebKit defers more).
        brokenImages: [...document.images].filter((image) => {
          const box = image.getBoundingClientRect();
          const onScreen = box.bottom > 0 && box.top < innerHeight;
          return image.complete ? !image.naturalWidth : onScreen;
        }).length,
        clipped: [
          ...document.querySelectorAll("input, select, textarea, button"),
        ]
          .filter((element) => {
            const rect = element.getBoundingClientRect();
            // A row that scrolls sideways (a shelf) holds controls past the
            // edge on purpose: they scroll into view.
            for (let up = element.parentElement; up; up = up.parentElement) {
              if (/auto|scroll/.test(getComputedStyle(up).overflowX) && up.scrollWidth > up.clientWidth) return false;
            }
            return (
              rect.width &&
              rect.height &&
              (rect.left < -1 || rect.right > innerWidth + 1)
            );
          })
          .map(
            (element) =>
              element.getAttribute("aria-label") || element.textContent.trim(),
          ),
      }));
      const violations = audit
        ? (
            await new AxeBuilder({ page })
              .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
              .analyze()
          ).violations.map((v) => ({
            id: v.id,
            targets: v.nodes.map((n) => n.target),
          }))
        : [];
      results.push({ name, width, ...layout, violations });
      assert(
        !layout.overflow &&
          !layout.brokenImages &&
          !layout.clipped.length &&
          !violations.length,
        JSON.stringify(results.at(-1)),
      );
      if (width === 390 || width === 1440)
        await page.screenshot({
          path: path.join(
            out,
            `tour-${name}-${width < 700 ? "mobile" : "desktop"}.png`,
          ),
          fullPage: width >= 700 && !(await page.getByRole("dialog").count()),
        });
    }
  }
  async function go(route) {
    await page.goto(base + route);
    await page.locator("h1").waitFor();
    await page.waitForTimeout(180);
  }
  async function closeDialog() {
    await page
      .getByRole("button", { name: "Close", exact: true })
      .last()
      .click();
  }
  await go("/");
  assert.equal(
    await page.getByLabel("Username", { exact: true }).count(),
    0,
    "The public home must introduce Sparrow before asking for credentials.",
  );
  await snapshot("landing", true, [360, 390, 768, 1440]);
  await page.getByRole("link", { name: "Sign in", exact: true }).click();
  await page.getByLabel("Username", { exact: true }).waitFor();
  await page.getByRole("link", { name: "Back", exact: true }).click();
  await page
    .getByRole("heading", { name: "Say what you want to watch." })
    .waitFor();
  await page.reload();
  assert.equal(await page.getByLabel("Username", { exact: true }).count(), 0);
  await page.getByRole("link", { name: "Sign in", exact: true }).click();
  await page.getByLabel("Username", { exact: true }).waitFor();
  await snapshot("sign-in", true);
  await page.getByLabel("Username", { exact: true }).fill("owner");
  await page
    .getByLabel("Password", { exact: true })
    .fill("fixture-password-123");
  const [login] = await Promise.all([
    page.waitForResponse(
      (response) =>
        response.url().endsWith("/api/v1/auth/login") &&
        response.request().method() === "POST",
    ),
    page.getByRole("button", { name: "Sign in", exact: true }).click(),
  ]);
  assert.equal(
    login.status(),
    200,
    "Run the existing viewing check first to create the isolated fixture account.",
  );
  for (const [route, name] of [
    ["/", "home"],
    ["/library", "library"],
    ["/discover", "discover"],
    ["/settings/following", "following"],
    ["/title/movie/102", "movie"],
    ["/title/tv/101", "series"],
    ["/settings", "preferences"],
    ["/settings/computers", "computers"],
    ["/settings/people", "people"],
    ["/settings/defaults", "defaults"],
    ["/settings/server", "server"],
  ]) {
    await go(route);
    await snapshot(name, true);
  }

  await go("/library");
  // A slow TV computer must show a choice at once and never drop typed letters.
  // Chromium only: other engines (WebKit for Safari) run the same steps unthrottled.
  const cpu = await page.context().newCDPSession(page).catch(() => null);
  await cpu?.send("Emulation.setCPUThrottlingRate", { rate: 6 });
  // The shared dropdown: a button, then a listbox of options.
  const choose = async (control, option) => {
    await page.getByRole("button", { name: control }).click();
    await page
      .getByRole("listbox")
      .getByRole("option")
      .filter({ has: page.locator(".dd-text > span", { hasText: option }) })
      .click();
    await expect(page.getByRole("listbox")).toHaveCount(0);
  };
  await choose(/^Type: /, /^Films$/);
  await choose(/^Sort: /, /^Newest first$/);
  await page
    .getByLabel("Search the library", { exact: true })
    .pressSequentially("quiet", { delay: 20 });
  assert.equal(new URL(page.url()).searchParams.get("sort"), "year");
  assert.equal(new URL(page.url()).searchParams.get("type"), "movie");
  await cpu?.send("Emulation.setCPUThrottlingRate", { rate: 1 });
  assert.equal(
    await page.getByLabel("Search the library").inputValue(),
    "quiet",
  );
  await expect(page.locator(".lib-entry")).toHaveCount(1);
  // Keyboard: the dropdown opens on Enter, arrows move, Escape closes it.
  await page.getByRole("button", { name: /^Status: / }).focus();
  await page.keyboard.press("Enter");
  await page.getByRole("listbox").waitFor();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  assert.equal(new URL(page.url()).searchParams.get("status"), null);
  await page
    .getByRole("link", { name: "Open The Quiet Planet", exact: true })
    .click();
  await page.getByRole("link", { name: "Back to Library", exact: true }).click();
  assert.equal(
    await page.getByLabel("Search the library").inputValue(),
    "quiet",
  );
  await page.getByRole("button", { name: "Type: Films", exact: true }).waitFor();
  await page.getByRole("button", { name: "Sort: Newest", exact: true }).waitFor();
  await page.reload();
  assert.equal(
    await page.getByLabel("Search the library").inputValue(),
    "quiet",
  );
  await snapshot("library-filtered", true, [360, 390, 768, 1440]);
  // Find's own matching, kept to the Library: a typo still finds it.
  await page.getByLabel("Search the library").fill("quiet plnet");
  await expect(page.locator(".lib-entry", { hasText: "The Quiet Planet" })).toHaveCount(1);
  await page.getByLabel("Search the library").fill("not in this collection");
  await page.getByRole("heading", { name: "Nothing in the library matches." }).waitFor();
  // Not here: a way to look for it among everything Sparrow can get.
  assert.equal(
    await page.locator(".lib-elsewhere").getAttribute("href"),
    "/?q=not%20in%20this%20collection",
  );
  await page
    .getByRole("button", { name: "Clear filters", exact: true })
    .click();
  const all = Number(
    (await page.getByRole("button", { name: /^Everything/ }).locator(".num").innerText()).replace(/\D/g, ""),
  );
  assert.ok(all >= 6, "everything here and on their list");
  await expect(page.locator(".lib-entry")).toHaveCount(all);
  // The home library's (here, or coming) say so; theirs alone are grey, with no words for it.
  await expect(page.locator(".lib-entry.here, .lib-entry.coming")).toHaveCount(
    Number((await page.getByRole("button", { name: /^Home library/ }).locator(".num").innerText()).replace(/\D/g, "")),
  );
  await expect(page.locator(".lib-entry.here .home-tag")).toHaveCount(await page.locator(".lib-entry.here").count());
  await expect(page.locator(".lib-entry.not_here .home-tag")).toHaveCount(0);
  assert.equal(await page.getByLabel("Search the library").inputValue(), "");
  const key = (title) => title.replace(/^(the|a|an)\s+/i, "");
  const names = await page.locator(".entry-title").allTextContents();
  await expect(page.locator(".entry-title")).toHaveText(
    [...names].sort((a, b) => key(a).localeCompare(key(b))),
  );
  // Remote-style arrow keys move between listed titles.
  await page.locator(".lib-link").first().focus();
  await page.keyboard.press("ArrowDown");
  assert.equal(
    await page.evaluate(() => document.activeElement.getAttribute("aria-label")),
    `Open ${names[1]}`,
  );
  await page.getByRole("button", { name: "Covers", exact: true }).click();
  await expect(page.locator(".cover-card")).toHaveCount(all);
  await snapshot("library-covers", true, [390, 1440]);
  // Each card's status and Request sit level across its row, however long the titles.
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 1000 });
    await page.waitForTimeout(150);
    const uneven = await page.$$eval(".lib-card", (cards) => {
      const rows = new Map();
      for (const card of cards) {
        const top = Math.round(card.getBoundingClientRect().top);
        const mine = card.querySelector(".lib-card-mine").getBoundingClientRect().top;
        rows.set(top, [...(rows.get(top) || []), mine]);
      }
      return [...rows.values()].filter((tops) => Math.max(...tops) - Math.min(...tops) > 1).length;
    });
    assert.equal(uneven, 0, `covers level across each row at ${width}`);
  }
  // The view is remembered.
  await go("/library");
  await expect(page.locator(".cover-card")).toHaveCount(all);
  await page.getByRole("button", { name: "List", exact: true }).click();
  await expect(page.locator(".lib-entry")).toHaveCount(all);

  // ⌘K: the Library's own search here; Tonight's everywhere else.
  await page.keyboard.press("Control+k");
  assert.equal(
    await page.evaluate(() => document.activeElement.getAttribute("aria-label")),
    "Search the library",
  );
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Tonight", exact: true })
    .click();
  await page.locator(".dayband").waitFor();
  await page.keyboard.press("Control+k");
  const finder = page.getByRole("searchbox", {
    name: "Find a film or series",
    exact: true,
  });
  await finder.waitFor();
  await finder.fill("A funny film under two hours");
  await page.reload();
  assert.equal(await finder.inputValue(), "A funny film under two hours");
  // Find is a title search only: no Ask Sparrow, and a description is never
  // handed to the agent while typing.
  await expect(page.getByRole("button", { name: "Ask Sparrow" })).toHaveCount(0);
  await snapshot("search-draft", true);
  await finder.fill("quiet");
  await page.locator(".results .entry").first().waitFor();
  await page.getByRole("heading", { name: "In the collection", exact: true }).waitFor();
  await snapshot("search-results");
  await page.locator(".results .entry").first().click();
  await page.getByRole("link", { name: "Back to Tonight", exact: true }).click();
  assert.equal(await finder.inputValue(), "quiet");
  await finder.fill("");
  await expect(page.getByRole("status")).toHaveCount(0);

  await go("/title/tv/101");
  // The whole season shows; the one episode here is playable.
  await expect(page.locator(".ep")).toHaveCount(3);
  await expect(page.locator(".ep.ready")).toHaveCount(1);
  // Status, length and air date read as one line under the name; the
  // buttons sit level with each other, centred on the row.
  const ready = page.locator(".ep.ready");
  const line = await ready.locator(".ep-state").innerText();
  assert.match(line, /Ready to watch|watched/);
  assert.match(line, /Aired \d/);
  await expect(ready.locator(".ep-head .meta")).toHaveCount(0);
  const middle = async (locator) => {
    const box = await locator.boundingBox();
    return box.y + box.height / 2;
  };
  const subtitles = await middle(ready.getByRole("button", { name: /Subtitles for/ }));
  const play = await middle(ready.locator(".episode-actions a.btn"));
  assert.ok(Math.abs(subtitles - play) < 2, `Subtitles ${subtitles} vs Play ${play}`);
  assert.ok(Math.abs(play - (await middle(ready))) < 3, "Play is centred on its row");
  for (const row of await page.locator(".ep").all()) {
    const text = await row.locator(".ep-state").innerText();
    assert.ok(!/Aired/.test(text) || !/Airs /.test(text), text);
  }
  await snapshot("season-list");
  await page
    .getByRole("button", { name: "Request episodes", exact: true })
    .click();
  await page.getByRole("dialog").waitFor();
  // Episode 1 is here already, so it comes ticked and can't be asked for again.
  assert.equal(await page.getByRole("checkbox").first().isDisabled(), true);
  await page.getByRole("checkbox", { disabled: false }).first().check();
  await snapshot("episode-request", true);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  assert.equal(
    await page
      .getByRole("button", { name: "Request episodes", exact: true })
      .evaluate((element) => document.activeElement === element),
    true,
  );

  await go("/settings/computers");
  await page.getByRole("button", { name: "Add a computer", exact: true }).click();
  await snapshot("storage-pair", true);
  await closeDialog();
  await page
    .getByRole("button", { name: /Change where this server keeps titles/ })
    .click();
  await page.locator("dialog[open] .picker-list li.selected").waitFor();
  await snapshot("storage-folders", true);
  await closeDialog();
  // The fixture's own sample video isn't a title Sparrow knows: Found asks about it.
  await page
    .locator("#device-local")
    .getByRole("button", { name: "Review", exact: true })
    .click({ timeout: 30000 });
  await page
    .getByRole("dialog", { name: "Found on this server", exact: true })
    .waitFor();
  await page.getByText("It's under a minute long.", { exact: false }).waitFor();
  await snapshot("found-review", true);
  await page
    .getByRole("button", { name: "Which title is this?", exact: true })
    .first()
    .click();
  await page.getByLabel("Film or series", { exact: true }).fill("quiet");
  await page
    .getByRole("button", { name: "Search", exact: true })
    .click();
  await page.getByRole("button", { name: /The Quiet Planet/ }).waitFor();
  await snapshot("found-match", true);
  await page.getByRole("button", { name: /The Quiet Planet/ }).click();
  await page
    .getByRole("button", { name: "Add 1 title to the collection", exact: true })
    .waitFor();
  await page.keyboard.press("Escape");

  await go("/settings/people");
  await page
    .getByRole("button", { name: "Invite someone", exact: true })
    .click();
  await snapshot("invite-person", true);
  await closeDialog();
  if (
    await page.getByRole("button", { name: "Edit access", exact: true }).count()
  ) {
    await page
      .getByRole("button", { name: "Edit access", exact: true })
      .first()
      .click();
    await snapshot("person-access", true);
    await closeDialog();
  }
  await go("/settings/security");
  await page.getByRole("button", { name: "Change password", exact: true }).click();
  await page
    .getByLabel("Current password", { exact: true })
    .scrollIntoViewIfNeeded();
  await snapshot("password-change", true, [390]);

  await page.route("**/api/v1/catalogue", (route) =>
    route.fulfill({ json: [] }),
  );
  await go("/");
  await snapshot("first-collection", true);
  await page.unroute("**/api/v1/catalogue");
  await page.route("**/art/**", (route) => route.abort());
  await go("/library");
  await page.waitForTimeout(300);
  await snapshot("artwork-fallback", true);
  await page.unroute("**/art/**");

  const result = {
    passed: true,
    errors,
    new_behaviors: [
      "public landing, optional sign-in and back navigation",
      "persistent library filters and sorting",
      "return to filtered collection",
      "return to discovery",
      "keyboard search shortcut and one search box",
      "arrow-key movement between listed titles",
      "list and covers views",
      "persistent search draft",
      "cleared search recovery",
      "season filtering",
      "dialog escape and focus restoration",
      "storage/import/matching/access forms",
      "missing artwork fallback",
    ],
    results,
  };
  fs.writeFileSync(
    path.join(out, "reimagined-results.json"),
    JSON.stringify(result, null, 2),
  );
  await browser.close();
  assert.deepEqual(errors, []);
  console.log(
    JSON.stringify({
      passed: true,
      layouts: results.length,
      behaviors: result.new_behaviors.length,
    }),
  );
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

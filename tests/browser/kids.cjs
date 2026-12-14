// People who see only the titles an administrator allows: a child invited
// that way sees nothing stored until it's allowed on the Family page, can then
// open and play it, loses it (and its stream) when it's taken away on the
// title page, and an ask for a hidden title is answered with Allow on Tonight.
const { chromium } = require(process.env.SPARROW_PLAYWRIGHT || require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }));
const AxeBuilder = require(require.resolve("@axe-core/playwright", { paths: [process.cwd() + "/frontend"] })).default;
const assert = require("node:assert/strict");
const fs = require("node:fs");
const out = process.env.SPARROW_VISUAL_OUT || "tests/browser/artifacts/kids";
fs.mkdirSync(out, { recursive: true });
const base = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const headers = { "X-Sparrow-Request": "1" };

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.SPARROW_CHROME || "/usr/bin/google-chrome", headless: true, args: ["--no-sandbox"] });
  const errors = [];
  const audits = [];
  const owner = await browser.newContext({ viewport: { width: 1440, height: 1000 }, reducedMotion: "reduce" });
  const login = await owner.request.post(base + "/api/v1/auth/login", { headers, data: { username: "owner", password: "fixture-password-123" } });
  assert.equal(login.status(), 200, await login.text());
  const page = await owner.newPage();
  page.on("pageerror", (e) => errors.push(e.message));
  async function audit(p, name) {
    await p.screenshot({ path: `${out}/${name}.png`, fullPage: true });
    const a = await new AxeBuilder({ page: p }).withTags(["wcag2a", "wcag2aa", "wcag21aa"]).analyze();
    audits.push({ name, violations: a.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.map((n) => n.target) })) });
  }

  // A fixture run on its own still shows setup; the suite has finished it.
  await page.goto(base + "/");
  await page.waitForLoadState("networkidle");
  if (new URL(page.url()).pathname === "/setup") {
    await page.getByRole("button", { name: "Finish later", exact: true }).click();
    await page.waitForURL((url) => url.pathname !== "/setup");
  }

  // Invited as someone who watches only and sees only the titles you allow.
  await page.goto(base + "/settings/people");
  await page.getByRole("button", { name: "Invite someone", exact: true }).click();
  await page.getByLabel("Role", { exact: true }).selectOption("viewer");
  await page.getByLabel("Sees", { exact: true }).selectOption("approved");
  await page.getByText("They see a title only once you allow it", { exact: false }).waitFor();
  await audit(page, "invite-sees");
  await page.getByRole("button", { name: "Create link", exact: true }).click();
  const invitation = await page.getByLabel("Invitation link", { exact: true }).inputValue();
  const kidContext = await browser.newContext({ viewport: { width: 390, height: 844 }, reducedMotion: "reduce", isMobile: true, hasTouch: true });
  const username = "kid" + Date.now();
  const joined = await kidContext.request.post(base + "/api/v1/auth/join", {
    headers, data: { username, password: "fixture-password-123", name: "Pip", invitation: invitation.split("#")[1] } });
  assert.equal(joined.status(), 200, await joined.text());
  await kidContext.request.patch(base + "/api/v1/preferences", { headers, data: { values: {} } });  // welcomed
  const kid = await kidContext.newPage();
  kid.on("pageerror", (e) => errors.push("kid: " + e.message));
  const seen = async () =>
    (await (await kidContext.request.get(base + "/api/v1/catalogue")).json()).map((i) => i.title).sort();
  const people = await (await owner.request.get(base + "/api/v1/admin/users")).json();
  const pip = people.find((u) => u.username === username);
  assert.ok(pip.approved_only, "the invitation made them approved-only");

  // Nothing stored is theirs yet: not in the Library, not playable.
  assert.deepEqual(await seen(), []);
  const everything = await (await owner.request.get(base + "/api/v1/catalogue")).json();
  const quiet = everything.find((i) => i.tmdb_id === 102);
  const refused = await kidContext.request.post(base + "/api/v1/playback", { headers, data: { asset_id: quiet.assets[0].id, supported_video: ["h264"] } });
  assert.equal(refused.status(), 404);
  await Promise.all([
    kid.waitForResponse((r) => new URL(r.url()).pathname === "/api/v1/catalogue" && r.ok()),
    kid.goto(base + "/library"),
  ]);
  await kid.waitForTimeout(400);
  assert.equal(await kid.getByText("The Quiet Planet", { exact: true }).count(), 0);

  // The Family page: allow The Quiet Planet.
  const stored = (await (await owner.request.get(base + "/api/v1/admin/family")).json()).titles.length;
  await page.goto(base + "/settings/family");
  await page.getByRole("heading", { name: "Family", exact: true }).waitFor();
  await page.getByText(`0 of ${stored} titles allowed`, { exact: true }).waitFor();
  await audit(page, "family-1440");
  await page.getByRole("button", { name: "Allow: The Quiet Planet", exact: true }).click();
  await page.getByRole("button", { name: "Allowed: The Quiet Planet", exact: true }).waitFor();
  await page.getByText(`1 of ${stored} titles allowed`, { exact: true }).waitFor();
  assert.deepEqual(await seen(), ["The Quiet Planet"]);

  // Theirs now: on its page with Play, and it plays.
  await kid.goto(base + "/title/movie/102");
  await kid.getByRole("link", { name: /^(Play|Resume)/ }).first().waitFor();
  const session = await kidContext.request.post(base + "/api/v1/playback", { headers, data: { asset_id: quiet.assets[0].id, supported_video: ["h264"] } });
  assert.equal(session.status(), 200, await session.text());
  const stream = (await session.json()).url;
  assert.ok((await kidContext.request.get(base + stream, { headers: { Range: "bytes=0-15" } })).ok());

  // Taken away on the title page: gone, and its stream with it.
  await page.goto(base + "/title/movie/102");
  const who = page.getByRole("group", { name: "Who can watch The Quiet Planet" });
  await who.waitFor();
  const toggle = who.getByRole("button", { name: "Pip", exact: true });
  assert.equal(await toggle.getAttribute("aria-pressed"), "true");
  await audit(page, "title-who-1440");
  await toggle.click();
  await page.waitForFunction(() => document.querySelector(".who-person")?.getAttribute("aria-pressed") === "false");
  assert.deepEqual(await seen(), []);
  assert.equal((await kidContext.request.get(base + stream, { headers: { Range: "bytes=0-15" } })).status(), 404);
  await kid.goto(base + "/title/movie/102");
  await kid.getByRole("button", { name: "Ask for it", exact: true }).waitFor();
  assert.equal(await kid.getByRole("link", { name: /^(Play|Resume)/ }).count(), 0);

  // An ask for a hidden title: Allow, on Tonight.
  await kid.goto(base + "/title/movie/103");
  await kid.getByRole("button", { name: "Ask for it", exact: true }).click();
  await kid.getByRole("button", { name: "Asked", exact: true }).waitFor();
  await page.goto(base + "/");
  // Other people's asks may wait here too: only Pip's for this title.
  const asked = page.locator("section[aria-labelledby='waiting'] li")
    .filter({ hasText: "A Long Way Home" }).filter({ hasText: "Pip asked for it" });
  await asked.getByRole("button", { name: "Allow", exact: true }).click();
  await asked.waitFor({ state: "detached" });
  assert.deepEqual(await seen(), ["A Long Way Home"]);

  // Several at once, then the phone view of the page.
  const phone = await browser.newContext({ viewport: { width: 390, height: 844 }, reducedMotion: "reduce", isMobile: true, hasTouch: true });
  await phone.request.post(base + "/api/v1/auth/login", { headers, data: { username: "owner", password: "fixture-password-123" } });
  const small = await phone.newPage();
  small.on("pageerror", (e) => errors.push("phone: " + e.message));
  await small.goto(base + "/settings/family");
  await small.getByText(`1 of ${stored} titles allowed`, { exact: true }).waitFor();
  await small.getByRole("group", { name: "Show" }).getByRole("button", { name: /^Not allowed/ }).click();
  await small.getByRole("button", { name: `Select all ${stored - 1} shown`, exact: true }).click();
  await audit(small, "family-390");
  assert.ok(!(await small.evaluate(() => document.documentElement.scrollWidth > innerWidth)), "no sideways scroll at 390");
  await small.getByRole("button", { name: "Allow selected", exact: true }).click();
  await small.getByText(`${stored} of ${stored} titles allowed`, { exact: true }).waitFor();
  assert.equal((await seen()).length, stored);
  await small.goto(base + "/title/movie/102");
  await small.getByRole("group", { name: "Who can watch The Quiet Planet" }).waitFor();
  await audit(small, "title-who-390");

  fs.writeFileSync(out + "/kids-results.json", JSON.stringify({ errors, audits }, null, 2));
  await browser.close();
  if (errors.length || audits.some((a) => a.violations.length)) throw new Error("Kids checks failed: " + JSON.stringify({ errors, audits }));
  console.log(JSON.stringify({ passed: true, invited_limited: true, hidden: true, allowed: true, stream_refused: true, ask_allowed: true, bulk: true }));
})().catch((e) => {
  console.error(e);
  process.exit(1);
});

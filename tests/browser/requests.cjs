/* Requests that wait for an administrator's OK, end to end: someone who can
   request asks for a film and an episode on a phone, sees them waiting; the
   administrator is told, declines one with a reason and approves the other;
   the person who asked sees both answers. Use the fixture server after check.cjs. */
const { chromium } = require(require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }));
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const base = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const out = process.env.SPARROW_VISUAL_OUT || "/tmp/sparrow-requests";
const headers = { "X-Sparrow-Request": "1" };

async function call(context, method, route, data) {
  const response = await context.request.fetch(base + "/api/v1" + route, { method, headers, data });
  assert(response.ok(), `${method} ${route} → ${response.status()} ${await response.text()}`);
  return response.json();
}

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch();
  const errors = [];
  try {
    const household = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    await call(household, "POST", "/auth/login", { username: "owner", password: "fixture-password-123" });
    const invitation = await call(household, "POST", "/admin/invitations", { role: "requester", library_scope: null });
    const phone = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
    await call(phone, "POST", "/auth/join", {
      name: "Alex", username: "alex", password: "fixture-password-456", setup_code: "",
      invitation: invitation.path.split("#")[1],
    });
    await call(phone, "PATCH", "/preferences", { values: {} });
    const page = await phone.newPage();
    page.on("pageerror", (e) => errors.push(e.message));

    // ── A film: asked for, waiting ──────────────────────────────────────────
    await page.goto(base + "/title/movie/555");
    await page.getByRole("button", { name: "Request", exact: true }).click();
    const sheet = page.getByRole("dialog");
    await sheet.getByText("An administrator approves your request before anything downloads.").waitFor();
    await sheet.getByRole("button", { name: "Request film" }).click();
    await page.getByText("Waiting for an administrator’s OK.").waitFor();
    await page.getByRole("button", { name: "Withdraw Catalogue Fixture" }).waitFor();
    assert.equal(await page.getByRole("button", { name: "Request", exact: true }).count(), 0, "one request per film");
    assert.equal(await page.getByRole("button", { name: /^Follow/ }).count(), 0, "a requester can't turn on following");
    await page.screenshot({ path: path.join(out, "asked-film.png") });

    // ── An episode, from its row ────────────────────────────────────────────
    await page.goto(base + "/title/tv/104");
    await page.getByRole("button", { name: "Request S1 E2", exact: true }).click();
    await page.getByText("Requested · waiting for approval").waitFor();
    await page.screenshot({ path: path.join(out, "asked-episode.png"), fullPage: true });

    // Their requests, in settings; no Following there.
    await page.goto(base + "/settings/requests");
    await page.getByRole("heading", { name: "Waiting for an OK" }).waitFor();
    assert.equal(await page.locator(".ask").count(), 2);
    assert.equal(await page.getByRole("link", { name: "Following" }).count(), 0);
    await page.screenshot({ path: path.join(out, "requester-list.png"), fullPage: true });

    // ── The administrator is told, and answers ──────────────────────────────
    const admin = await household.newPage();
    admin.on("pageerror", (e) => errors.push(e.message));
    await admin.goto(base + "/discover");
    const notice = admin.locator(".asks-notice");
    await notice.getByText("2 requests are waiting for your OK.").waitFor();
    await notice.getByRole("link", { name: "Review" }).click();
    await admin.getByRole("heading", { name: "Waiting for your OK" }).waitFor();
    assert.equal(await admin.locator(".asks-notice").count(), 0, "no notice on the Requests page itself");
    await admin.screenshot({ path: path.join(out, "admin-requests.png"), fullPage: true });
    await admin.getByRole("button", { name: "Decline Catalogue Fixture" }).click();
    await admin.getByRole("textbox", { name: /Why not Catalogue Fixture/ }).fill("We have it on disc.");
    await admin.getByRole("button", { name: "Decline", exact: true }).click();
    await admin.getByText(/Declined by Chris/).waitFor();
    const series = admin.locator(".ask", { hasText: "S1 E2" });
    assert.match(await series.innerText(), /Alex asked/);
    await series.getByRole("button", { name: /^Approve/ }).click();
    await admin.getByText(/Approved by Chris/).waitFor();
    await admin.locator(".ask", { hasText: "S1 E2" }).getByRole("link", { name: "Details" }).waitFor();
    await admin.setViewportSize({ width: 390, height: 844 });
    await admin.screenshot({ path: path.join(out, "admin-requests-answered-phone.png"), fullPage: true });
    // Nothing waiting: the notice goes.
    await admin.goto(base + "/discover");
    await admin.waitForTimeout(800);
    assert.equal(await admin.locator(".asks-notice").count(), 0);

    // ── The person who asked sees both answers ──────────────────────────────
    await page.goto(base + "/settings/requests");
    const film = page.locator(".ask", { hasText: "Catalogue Fixture" });
    await film.getByText("“We have it on disc.”").waitFor();
    assert.match(await page.locator(".ask", { hasText: "S1 E2" }).innerText(), /Approved by Chris/);
    await page.screenshot({ path: path.join(out, "requester-answered.png"), fullPage: true });

    assert.deepEqual(errors, [], "page errors");
    fs.writeFileSync(path.join(out, "requests-results.json"), JSON.stringify({ passed: true }));
    console.log("requests: passed");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

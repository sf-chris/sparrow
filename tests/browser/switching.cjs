// Watching on a phone, and changing what plays while it plays:
//   - the controls fit a phone, full screen included;
//   - a soundtrack switch keeps the picture going until the new stream is
//     ready, hands over at the place reached, and keeps the chosen subtitles;
//   - a stream this browser can't play is replaced by the next form by itself
//     (direct, then copied, then converted), remembered for the next play.
// Needs the fixture server (tests/browser/server.py) and Google Chrome.
const { chromium } = require(process.env.SPARROW_PLAYWRIGHT || require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }));
const fs = require("node:fs");
const path = require("node:path");
const out = path.resolve(process.env.SPARROW_VISUAL_OUT || "tests/browser/artifacts/switching");
fs.mkdirSync(out, { recursive: true });
const url = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const state = process.env.SPARROW_BROWSER_STATE || "/tmp/sparrow-browser-check";
const fail = (message) => {
  throw new Error(message);
};

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.SPARROW_CHROME || "/usr/bin/google-chrome",
    headless: true,
    args: ["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
  });
  const context = await browser.newContext({
    viewport: { width: 393, height: 852 },
    deviceScaleFactor: 2,
    isMobile: true,
    hasTouch: true,
  });
  const page = await context.newPage();
  globalThis.page = page;
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const headers = { "X-Sparrow-Request": "1" };
  // The owner exists once any journey (or an earlier run) has set up.
  const codeFile = path.join(state, "owner-setup-code");
  let signed = fs.existsSync(codeFile)
    ? await page.request.post(url + "/api/v1/auth/bootstrap", {
        headers,
        data: {
          setup_code: fs.readFileSync(codeFile, "utf8").trim(),
          username: "owner",
          password: "fixture-password-123",
          name: "Chris",
        },
      })
    : { ok: () => false };
  if (!signed.ok())
    signed = await page.request.post(url + "/api/v1/auth/login", {
      headers,
      data: { username: "owner", password: "fixture-password-123" },
    });
  if (!signed.ok()) fail("Sign-in failed: " + (await signed.text()));
  // A new owner is asked for household defaults first: leave setup for later.
  await page.goto(url);
  const defaults = page.getByRole("button", { name: "Continue setup", exact: true });
  if (await defaults.waitFor({ timeout: 5000 }).then(() => true, () => false)) {
    await defaults.click();
    await page.getByRole("button", { name: "Finish later", exact: true }).click();
  }
  const items = await (await page.request.get(url + "/api/v1/catalogue")).json();
  const asset = items.find((i) => i.title === "The Quiet Planet").assets[0];
  const started = [];
  page.on("response", async (r) => {
    if (r.ok() && r.request().method() === "POST" && new URL(r.url()).pathname === "/api/v1/playback")
      started.push(await r.json().catch(() => ({})));
  });
  const video = page.locator("video");
  const playing = () =>
    page.waitForFunction(() => {
      const v = document.querySelector("video");
      return v && v.readyState >= 3 && !v.paused && v.currentTime > 0;
    }, null, { timeout: 30000 });

  // ── A phone: every control on the screen ────────────────────────────────
  await page.goto(`${url}/watch/${asset.id}`);
  await playing();
  await video.evaluate((v) => v.pause());
  await page.getByRole("button", { name: "Play", exact: true }).waitFor();
  await page.screenshot({ path: path.join(out, "phone-player.png") });
  for (const name of ["Play", "Audio and subtitles", "Mute", "Full screen"]) {
    const box = await page.getByRole("button", { name, exact: true }).boundingBox();
    if (!box || box.x < 0 || box.x + box.width > 393 || box.y + box.height > 852)
      fail(`${name} is off a phone's screen: ${JSON.stringify(box)}`);
  }
  const scrubber = await page.getByRole("slider", { name: "Position" }).boundingBox();
  if (!scrubber || scrubber.width < 250) fail("The scrubber is too short on a phone: " + JSON.stringify(scrubber));

  // ── Switch soundtrack while playing ─────────────────────────────────────
  // The fixture is 24 s long: switch early in it.
  await video.evaluate((v) => {
    v.currentTime = 2;
    return v.play();
  });
  await page.waitForFunction(() => document.querySelector("video").currentTime > 2.5);
  await page.getByRole("button", { name: "Audio and subtitles", exact: true }).click();
  // Their preferences show English subtitles; they turn them off. The old
  // player put English back on with every new stream.
  const subtitles = page.getByRole("group", { name: "Subtitles", exact: true }).getByRole("radio");
  if (!(await subtitles.nth(1).isChecked())) fail("English subtitles weren't on from preferences");
  await subtitles.nth(0).check();
  const chosen = "Off";
  await page.waitForFunction(() => ![...document.querySelector("video").textTracks].some((t) => t.mode === "showing"));
  const before = await video.evaluate((v) => ({ time: v.currentTime, src: v.currentSrc }));
  const sessions = started.length;
  // Slow the preparation a little so the hand-over can be watched.
  await page.route("**/prepare", async (route) => {
    await new Promise((r) => setTimeout(r, 1500));
    await route.continue();
  });
  await page.getByRole("group", { name: "Audio", exact: true }).getByRole("radio").nth(1).check();
  await page.getByRole("status").filter({ hasText: /^Switching to / }).waitFor();
  const during = await video.evaluate((v) => ({ time: v.currentTime, paused: v.paused, src: v.currentSrc }));
  if (during.src !== before.src || during.paused) fail("The picture stopped while the next soundtrack was prepared");
  await page.screenshot({ path: path.join(out, "phone-switching.png") });
  await page.getByRole("status").filter({ hasText: /^Switching to / }).waitFor({ state: "detached", timeout: 30000 });
  await page.unroute("**/prepare");
  await playing();
  const after = await video.evaluate((v) => ({ time: v.currentTime, src: v.currentSrc }));
  const switched = started[started.length - 1];
  if (started.length !== sessions + 1 || switched.audio_index === started[sessions - 1]?.audio_index)
    fail("The soundtrack switch didn't open one new stream: " + JSON.stringify(started.map((s) => [s.mode, s.audio_index])));
  if (after.time < during.time - 1) fail(`The hand-over went back from ${during.time} to ${after.time}`);
  const kept = await page.getByRole("group", { name: "Subtitles", exact: true }).getByRole("radio", { checked: true })
    .evaluate((r) => r.closest("label").textContent.trim());
  if (kept !== chosen) fail(`The subtitles changed from ${chosen} to ${kept} with the soundtrack`);
  if (await page.evaluate(() => [...document.querySelector("video").textTracks].some((t) => t.mode === "showing")))
    fail("Subtitles came back on after the soundtrack switch");
  await page.screenshot({ path: path.join(out, "phone-switched.png") });

  // ── A switch that can't be prepared: the picture plays on, and says why ──
  // (English is the file's first soundtrack, so it would play directly: the
  // new session itself is refused, as when its storage is unplugged.)
  await video.evaluate((v) => {
    v.currentTime = 3;
    return v.play();
  });
  await playing();
  const refuse = (route) =>
    route.request().method() === "POST"
      ? route.fulfill({
          status: 409,
          contentType: "application/json",
          body: JSON.stringify({ detail: "This copy is not available. Reconnect its storage." }),
        })
      : route.continue();
  await page.route(/\/api\/v1\/playback$/, refuse);
  const steady = await video.evaluate((v) => v.currentSrc);
  await page.getByRole("group", { name: "Audio", exact: true }).getByRole("radio").nth(0).check();
  await page.getByText(/switch to English\. This copy is not available\. Reconnect its storage\./).waitFor();
  const still = await video.evaluate((v) => ({ src: v.currentSrc, paused: v.paused }));
  if (still.src !== steady || still.paused) fail("A failed switch stopped what was playing");
  if (!(await page.getByRole("group", { name: "Audio", exact: true }).getByRole("radio").nth(1).isChecked()))
    fail("A failed switch left the other soundtrack checked");
  await page.screenshot({ path: path.join(out, "phone-switch-refused.png") });
  await page.unroute(/\/api\/v1\/playback$/);
  // Try again asks for English again, not the soundtrack still playing.
  const retried = page.waitForResponse(
    (r) => r.ok() && r.request().method() === "POST" && new URL(r.url()).pathname === "/api/v1/playback",
  );
  await page.getByRole("button", { name: "Try again", exact: true }).click();
  if ((await (await retried).json()).audio_index === switched.audio_index)
    fail("Try again didn't retry the soundtrack that failed");
  await page.waitForFunction(() => !document.querySelector(".theatre-errors"));
  await playing();

  // ── A form this browser can't play falls through to the next ────────────
  // The server serves the stream; the browser receives garbage it can't play.
  const garbage = async (route) => {
    const response = await route.fetch();
    const body = await response.body();
    await route.fulfill({ response, body: Buffer.alloc(body.length, 7) });
  };
  await page.route(/\/api\/v1\/(playback|cast)\/[^/]+\/media$/, garbage);
  await page.route(/\.m4s$/, garbage);
  await page.evaluate(() => localStorage.clear());
  const fresh = started.length;
  await page.goto(`${url}/watch/${asset.id}`);
  await page.waitForFunction(() => {
    const v = document.querySelector("video");
    return v && v.readyState >= 3 && v.currentTime > 0.5;
  }, null, { timeout: 90000 });
  const ladder = started.slice(fresh).map((s) => s.mode);
  if (ladder.join(">") !== "direct>copy>hls") fail("Expected direct, then copied, then converted: " + ladder.join(">"));
  const remembered = await page.evaluate(() => JSON.parse(localStorage.getItem("sparrow.avoid.h264") || "null"));
  if (!remembered || remembered.forms.sort().join() !== "copy,direct") fail("Not remembered: " + JSON.stringify(remembered));
  await page.screenshot({ path: path.join(out, "phone-fallback.png") });
  // The next play goes straight to what works here.
  const next = started.length;
  await page.goto(`${url}/watch/${asset.id}`);
  await playing();
  if (started[next]?.mode !== "hls") fail("The next play didn't remember: " + started[next]?.mode);
  await page.unroute(/\/api\/v1\/(playback|cast)\/[^/]+\/media$/);
  await page.unroute(/\.m4s$/);
  await page.evaluate(() => localStorage.clear());
  if (errors.length) fail("Page errors: " + errors.join(" | "));
  fs.writeFileSync(path.join(out, "switching-results.json"), JSON.stringify({ passed: true, ladder, sessions: started.map((s) => [s.mode, s.audio_index]) }, null, 2));
  console.log("switching: passed", ladder.join(">"));
  await browser.close();
})().catch(async (e) => {
  console.error(e);
  await globalThis.page?.screenshot({ path: path.join(out, "failure.png") }).catch(() => {});
  process.exit(1);
});

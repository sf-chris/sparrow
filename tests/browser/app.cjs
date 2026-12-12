// Sparrow's iPhone app: the page in the app's web view, with Google's iOS
// sender standing in for the web one (see frontend/src/product/nativeApp.ts).
//   - Play on TV goes through the app: it lists the TVs, the TV is sent the
//     same cast links as from Chrome, and the controls, subtitles and mini
//     player drive it through the app;
//   - Play here ends the TV's session; Preferences offers Change server.
// The app is replaced by a stand-in that answers as the app does and records
// what it was asked. Needs the fixture server (tests/browser/server.py).
const { chromium } = require(process.env.SPARROW_PLAYWRIGHT || require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }));
const fs = require("node:fs");
const path = require("node:path");
const out = path.resolve(process.env.SPARROW_VISUAL_OUT || "tests/browser/artifacts/app");
fs.mkdirSync(out, { recursive: true });
const url = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const fail = (message) => {
  throw new Error(message);
};

// The app's side of the bridge, as ios/Sparrow/CastBridge.swift answers it.
const APP = `(() => {
  const tv = (window.__app = { sent: [], loads: [], media: null });
  let connected = false, sessionId = 0;
  const reply = (event) => setTimeout(() => window.__sparrowCast && window.__sparrowCast(event), 10);
  const status = () => tv.media && { ...tv.media, activeTrackIds: [...tv.media.activeTrackIds] };
  const media = () => reply({ type: "media", media: status() });
  window.webkit = { messageHandlers: { sparrow: { postMessage(message) {
    const m = JSON.parse(JSON.stringify(message));
    tv.sent.push(m);
    switch (m.op) {
      case "cast.start":
        return reply({ type: "ready", castState: "NOT_CONNECTED", device: "", connected, media: status() });
      case "cast.choose":
        reply({ type: "state", castState: "CONNECTING", device: "" });
        return setTimeout(() => {
          connected = true;
          reply({ type: "session", sessionState: "SESSION_STARTED", device: "Living Room TV" });
          reply({ type: "state", castState: "CONNECTED", device: "Living Room TV" });
        }, 150);
      case "cast.load":
        tv.loads.push(m.request);
        sessionId += 1;
        tv.media = { sessionId, playerState: m.request.autoplay ? "PLAYING" : "PAUSED", idleReason: null,
          currentTime: m.request.currentTime, duration: m.request.media.duration, paused: !m.request.autoplay,
          muted: false, activeTrackIds: m.request.activeTrackIds || [], customData: m.request.media.customData };
        return reply({ type: "result", id: m.id, ok: true, media: status() });
      case "cast.play":
      case "cast.pause":
        tv.media.paused = m.op === "cast.pause";
        tv.media.playerState = tv.media.paused ? "PAUSED" : "PLAYING";
        return media();
      case "cast.seek":
        tv.media.currentTime = m.to;
        return media();
      case "cast.mute":
        tv.media.muted = m.muted;
        return media();
      case "cast.tracks":
        tv.media.activeTrackIds = m.ids;
        return reply({ type: "result", id: m.id, ok: true, media: status() });
      case "cast.end":
        connected = false;
        tv.media = null;
        reply({ type: "session", sessionState: "SESSION_ENDED", device: "" });
        return reply({ type: "state", castState: "NOT_CONNECTED", device: "" });
    }
  } } } };
})();`;

(async () => {
  const chrome = process.env.SPARROW_CHROME || "/usr/bin/google-chrome";
  const browser = await chromium.launch({
    ...(fs.existsSync(chrome) ? { executablePath: chrome } : {}),
    headless: true,
    args: ["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
  });
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await context.addInitScript(APP);
  // Google's web sender is never fetched in the app.
  let fetchedSender = false;
  await context.route(/gstatic\.com\/cv\/js\/sender\//, (route) => {
    fetchedSender = true;
    return route.abort();
  });
  const headers = { "X-Sparrow-Request": "1" };
  const signed = await context.request.post(url + "/api/v1/auth/login", {
    headers,
    data: { username: "owner", password: "fixture-password-123" },
  });
  if (!signed.ok()) fail("Sign-in failed: " + (await signed.text()));
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const sent = (op) => page.evaluate((name) => window.__app.sent.filter((m) => m.op === name), op);
  const waitSent = (op, test = "true") =>
    page.waitForFunction(
      ([name, check]) => window.__app.sent.some((m) => m.op === name && new Function("m", "return " + check)(m)),
      [op, test],
      { timeout: 30000 },
    );

  // ── Preferences: which server, and a way to another ─────────────────────
  await page.goto(url + "/settings");
  await page.getByText("Sparrow’s iPhone app, connected to").waitFor();
  await page.getByRole("button", { name: "Change server", exact: true }).click();
  await waitSent("server");

  // ── Play on TV, through the app ─────────────────────────────────────────
  const items = await (await page.request.get(url + "/api/v1/catalogue")).json();
  const asset = items.find((i) => i.title === "The Quiet Planet").assets[0];
  await page.goto(`${url}/watch/${asset.id}`);
  const tvButton = page.getByRole("button", { name: "Play on TV", exact: true });
  await tvButton.waitFor();
  await tvButton.click();
  await waitSent("cast.choose");
  await page.waitForFunction(() => window.__app.loads.length >= 1, null, { timeout: 30000 });
  const load = await page.evaluate(() => window.__app.loads[0]);
  if (!load.media.contentId.startsWith(url + "/api/v1/cast/")) fail("The TV wasn't given a cast link: " + load.media.contentId);
  if (load.media.customData.sparrow.asset !== asset.id) fail("The TV's media isn't marked as this title");
  if (load.media.metadata.title !== "The Quiet Planet" || load.media.metadata.metadataType !== 1) fail("The TV's title: " + JSON.stringify(load.media.metadata));
  if (!load.media.tracks.length || load.media.tracks[0].trackContentType !== "text/vtt") fail("No subtitles offered to the TV");
  if (load.media.streamType !== "BUFFERED" || !load.media.duration) fail("Stream details: " + JSON.stringify(load.media));
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();
  if (!(await page.locator("video").evaluate((v) => v.paused))) fail("The phone kept playing alongside the TV");
  await page.screenshot({ path: path.join(out, "app-on-tv.png") });

  // ── The controls drive the TV through the app ──────────────────────────
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await waitSent("cast.pause");
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await waitSent("cast.play");
  // Somewhere else than the place it resumed from (an earlier run saves one).
  const position = page.getByRole("slider", { name: "Position" });
  const to = Number(await position.inputValue()) >= 12 ? 4 : 18;
  await position.fill(String(to));
  await waitSent("cast.seek", `Math.abs(m.to - ${to}) < 0.5`);
  await page.getByRole("button", { name: "Audio and subtitles", exact: true }).click();
  const subtitles = page.getByRole("group", { name: "Subtitles", exact: true }).getByRole("radio");
  await subtitles.nth(0).check();
  await waitSent("cast.tracks", "JSON.stringify(m.ids) === '[]'");
  await subtitles.nth(1).check();
  await waitSent("cast.tracks", "JSON.stringify(m.ids) === '[1]'");
  await page.keyboard.press("Escape");

  // ── The mini player, while browsing ─────────────────────────────────────
  await page.getByRole("button", { name: "Back to title", exact: true }).click();
  const mini = page.getByRole("complementary", { name: "Playing on Living Room TV" });
  await mini.waitFor();
  const pauses = (await sent("cast.pause")).length;
  await mini.getByRole("button", { name: "Pause on the TV", exact: true }).click();
  await mini.getByRole("button", { name: "Play on the TV", exact: true }).waitFor();
  if ((await sent("cast.pause")).length !== pauses + 1) fail("The mini player didn't pause the TV");
  await page.screenshot({ path: path.join(out, "app-mini.png") });
  if ((await sent("cast.end")).length) fail("Browsing stopped the TV");

  // ── Play here: the app ends the TV's session ────────────────────────────
  await mini.getByRole("button", { name: /The Quiet Planet/ }).click();
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();
  await page.getByRole("button", { name: "Play here instead", exact: true }).click();
  await waitSent("cast.end", "m.stop === true");
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor({ state: "detached" });

  if (fetchedSender) fail("Google's web sender was fetched in the app");
  if (errors.length) fail("Page errors: " + errors.join("; "));
  console.log("app: passed");
  await browser.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

// Playing on a TV with Sparrow's TV app, from any browser:
//   - the TV app shows a code; the phone connects it at /tv (its QR code opens
//     that page with the code filled in) and names it;
//   - Play on TV lists it; choosing it sends what's playing there, from the
//     place reached here, as a session's cast links the TV fetches without
//     any sign-in; the controls and subtitles then drive the TV, its reports
//     save the place, and Play here carries on in the browser;
//   - the mini player follows it on other pages; a TV that can't play the
//     file gets the converted stream; Account lists the TV and forgets it.
// The TV app's side is played here through its API, as android-tv/ calls it.
// Needs the fixture server (tests/browser/server.py) and Google Chrome.
const { chromium, request } = require(process.env.SPARROW_PLAYWRIGHT || require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }));
const fs = require("node:fs");
const path = require("node:path");
const out = path.resolve(process.env.SPARROW_VISUAL_OUT || "tests/browser/artifacts/tv");
fs.mkdirSync(out, { recursive: true });
const url = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const state = process.env.SPARROW_BROWSER_STATE || "/tmp/sparrow-browser-check";
const fail = (message) => {
  throw new Error(message);
};

async function signIn(page, origin) {
  const headers = { "X-Sparrow-Request": "1" };
  const codeFile = path.join(state, "owner-setup-code");
  let signed = fs.existsSync(codeFile)
    ? await page.request.post(origin + "/api/v1/auth/bootstrap", {
        headers,
        data: { setup_code: fs.readFileSync(codeFile, "utf8").trim(), username: "owner", password: "fixture-password-123", name: "Chris" },
      })
    : { ok: () => false };
  if (!signed.ok())
    signed = await page.request.post(origin + "/api/v1/auth/login", {
      headers,
      data: { username: "owner", password: "fixture-password-123" },
    });
  if (!signed.ok()) fail("Sign-in failed: " + (await signed.text()));
  await page.goto(origin);
  const defaults = page.getByRole("button", { name: "Continue setup", exact: true });
  if (await defaults.waitFor({ timeout: 5000 }).then(() => true, () => false)) {
    await defaults.click();
    await page.getByRole("button", { name: "Finish later", exact: true }).click();
  }
}

/** The TV app: its key, the commands it hears, and its reports. */
async function tvApp() {
  const client = await request.newContext({ extraHTTPHeaders: { "X-Sparrow-Request": "1" } });
  const started = await client.post(url + "/api/v1/screen/start", {
    data: { abilities: { video: ["h264", "hevc"], model: "4KTV-JUP", app: 1 } },
  });
  if (!started.ok()) fail("The TV app couldn't start: " + (await started.text()));
  const opened = await started.json();
  const tv = { code: opened.code, commands: [], people: opened.people, after: 0, running: true, client };
  const auth = { Authorization: "Screen " + opened.token };
  tv.report = async (body) =>
    (await client.post(url + "/api/v1/screen/state", { headers: auth, data: body })).json();
  tv.fetch = (where, headers = {}) => client.get(url + where, { headers: { ...headers } }); // No sign-in.
  (async () => {
    while (tv.running) {
      const reply = await client.get(url + "/api/v1/screen/wait?after=" + tv.after, { headers: auth, timeout: 40000 }).catch(() => null);
      if (!reply || !reply.ok()) {
        await new Promise((r) => setTimeout(r, 300));
        continue;
      }
      const body = await reply.json();
      tv.people = body.people;
      tv.code = body.code;
      for (const command of body.commands) tv.commands.push(command);
      tv.after = body.seq;
    }
  })();
  tv.next = async (type, timeout = 15000) => {
    const end = Date.now() + timeout;
    for (;;) {
      const found = tv.commands.findIndex((c) => c.type === type);
      if (found >= 0) return tv.commands.splice(0, found + 1)[found];
      if (Date.now() > end) fail(`The TV didn't hear "${type}"; it heard ${JSON.stringify(tv.commands.map((c) => c.type))}`);
      await new Promise((r) => setTimeout(r, 100));
    }
  };
  return tv;
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.SPARROW_CHROME || "/usr/bin/google-chrome",
    headless: true,
    args: ["--no-sandbox", "--autoplay-policy=no-user-gesture-required"],
  });
  // The owner's 13-inch laptop, then a phone.
  const context = await browser.newContext({ viewport: { width: 1440, height: 710 } });
  // Not Chrome's Cast here: the TV list is Sparrow's own.
  await context.route(/gstatic\.com\/cv\/js\/sender\//, (route) => route.abort());
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await signIn(page, url);
  const items = await (await page.request.get(url + "/api/v1/catalogue")).json();
  const asset = items.find((i) => i.title === "The Quiet Planet").assets[0];
  const started = [];
  page.on("response", async (r) => {
    if (r.ok() && r.request().method() === "POST" && new URL(r.url()).pathname === "/api/v1/playback")
      started.push({ ...(await r.json().catch(() => ({}))), asked: r.request().postDataJSON() });
  });
  const video = page.locator("video");
  const playing = () =>
    page.waitForFunction(() => {
      const v = document.querySelector("video");
      return v && v.readyState >= 3 && !v.paused && v.currentTime > 0;
    }, null, { timeout: 30000 });

  // ── No TVs yet: Play on TV is the browser's own, if any ───────────────────
  await page.goto(`${url}/watch/${asset.id}`);
  await playing();
  if (await page.locator(".tv-choice").count()) fail("A TV list showed with no TVs");

  // ── Connect the TV with its code (as its QR code opens it) ─────────────────
  const tv = await tvApp();
  await page.goto(`${url}/tv?code=${tv.code}`);
  const code = page.getByLabel("Code on the TV");
  if ((await code.inputValue()) !== tv.code) fail("The QR code's page didn't fill in the code");
  await page.getByLabel("Name").fill("Mum's TV");
  // Putting the app on a TV: the laptop's command for this server.
  await page.getByText("The app isn’t on the TV yet", { exact: true }).click();
  const command = await page.locator(".tv-install code").textContent();
  if (command !== `curl -fsSL ${url}/api/v1/tv/install.sh | sh -s TV-ADDRESS`) fail("The install command: " + command);
  const script = await tv.fetch("/api/v1/tv/install.sh");
  if (!(await script.text()).includes(`SERVER='${url}'`)) fail("The install script doesn't name this server");
  await page.screenshot({ path: path.join(out, "connect.png") });
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByText("is connected. Choose something and press Play on TV.").waitFor();
  await page.screenshot({ path: path.join(out, "connected.png") });
  for (let i = 0; i < 50 && !tv.people.includes("Chris"); i++) await page.waitForTimeout(100);
  if (!tv.people.includes("Chris")) fail("The TV doesn't show who it's connected to: " + JSON.stringify(tv.people));
  // A wrong code reads plainly.
  await page.goto(`${url}/tv`);
  await page.getByLabel("Code on the TV").fill("ZZZZZZ");
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByText("That code didn't match a TV.", { exact: false }).waitFor();

  // ── Play on TV lists it; choosing it sends this, from here ─────────────────
  await page.goto(`${url}/watch/${asset.id}`);
  await playing();
  await video.evaluate((v) => (v.currentTime = 6));
  await page.waitForFunction(() => document.querySelector("video").currentTime > 6.2);
  const tvButton = page.getByRole("button", { name: "Play on TV", exact: true });
  await tvButton.click();
  const list = page.getByRole("dialog", { name: "Play on" });
  await list.waitFor();
  await list.getByRole("button", { name: /Mum's TV\s*Ready/ }).waitFor();
  await page.screenshot({ path: path.join(out, "choose.png") });
  // Escape and a tap elsewhere close it; it doesn't stay over the player.
  await page.keyboard.press("Escape");
  await list.waitFor({ state: "detached" });
  await tvButton.click();
  await list.waitFor();
  await page.mouse.click(400, 400);
  await list.waitFor({ state: "detached" });
  await tvButton.click();
  await list.getByRole("button", { name: /Mum's TV/ }).click();
  await list.waitFor({ state: "detached" });
  const play = await tv.next("play");
  const asked = started[started.length - 1].asked;
  if (JSON.stringify(asked.supported_video) !== '["h264","hevc"]') fail("The TV's stream wasn't asked for in what it plays: " + JSON.stringify(asked));
  if (!play.url.startsWith("/api/v1/cast/")) fail("The TV wasn't given a cast link: " + play.url);
  if (play.content_type !== "video/mp4" || !play.url.endsWith("/media")) fail("Expected the MP4 itself: " + JSON.stringify(play));
  if (play.position < 6 || play.position > 9) fail("The TV didn't start from the place reached here: " + play.position);
  if (!play.autoplay) fail("The TV wasn't told to carry on playing");
  if (play.title !== "The Quiet Planet") fail("The TV's title: " + play.title);
  if (!play.subtitles.length) fail("No subtitles offered to the TV");
  // The TV fetches the video and the subtitles itself, signed in as nobody.
  const ranged = await tv.fetch(play.url, { Range: "bytes=0-99" });
  if (ranged.status() !== 206) fail("The TV couldn't fetch the video: " + ranged.status());
  if (!(await (await tv.fetch(play.subtitles[0].url)).text()).startsWith("WEBVTT")) fail("The TV couldn't fetch the subtitles");
  await page.getByText("Starting on Mum's TV", { exact: true }).waitFor();
  await tv.report({ state: "playing", position: play.position, duration: play.duration, session_id: play.session_id, subtitle: play.subtitle });
  await page.getByText("Playing on Mum's TV", { exact: true }).waitFor();
  if (!(await video.evaluate((v) => v.paused))) fail("The browser kept playing alongside the TV");
  await page.screenshot({ path: path.join(out, "on-tv.png") });

  // ── The controls drive the TV ─────────────────────────────────────────────
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await tv.next("pause");
  await tv.report({ state: "paused", position: 8, duration: play.duration, session_id: play.session_id });
  await page.getByRole("button", { name: "Play", exact: true }).waitFor();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await tv.next("resume");
  await page.getByRole("slider", { name: "Position" }).fill("15");
  const seek = await tv.next("seek");
  if (Math.abs(seek.position - 15) > 0.5) fail("The TV was sent to " + seek.position);
  if (!(await video.evaluate((v) => v.paused))) fail("Pressing play played in the browser too");
  // Its reports save the place.
  await tv.report({ state: "playing", position: 15, duration: play.duration, session_id: play.session_id });
  const detail = await (await page.request.get(`${url}/api/v1/assets/${asset.id}`)).json();
  if (Math.abs((detail.asset.watch?.position ?? 0) - 15) > 0.5) fail("The TV's place wasn't saved: " + JSON.stringify(detail.asset.watch));
  // Subtitles chosen here show on the TV.
  const onTvSubtitles = page.getByRole("button", { name: /^Subtitles: / });
  await onTvSubtitles.click();
  await page.getByRole("listbox").getByRole("option", { name: "Off", exact: true }).click();
  if ((await tv.next("subtitle")).index !== -1) fail("Subtitles didn't go off on the TV");
  await onTvSubtitles.click();
  await page.getByRole("listbox").getByRole("option").nth(1).click();
  if ((await tv.next("subtitle")).index !== play.subtitles[0].index) fail("The subtitle chosen didn't reach the TV");
  // The TV button says it's on the TV, and the list marks it.
  await page.getByRole("button", { name: "On your TV. Choose where to play" }).click();
  await list.getByRole("button", { name: /Mum's TV\s*Playing/ }).waitFor();
  await page.keyboard.press("Escape");

  // ── On another page, the mini player follows it ───────────────────────────
  await page.goto(url + "/library");
  const mini = page.getByRole("complementary", { name: "Playing on Mum's TV" });
  await mini.waitFor({ timeout: 15000 });
  await page.screenshot({ path: path.join(out, "mini.png") });
  await mini.getByRole("button", { name: "Pause on the TV" }).click();
  await tv.next("pause");
  await tv.report({ state: "paused", position: 16, duration: play.duration, session_id: play.session_id });
  await mini.getByRole("button", { name: "Play on the TV" }).waitFor();
  await mini.getByTitle("Back to it").click();
  await page.getByText("Playing on Mum's TV", { exact: true }).waitFor();

  // ── A TV that can't play the file gets the converted stream ───────────────
  await tv.report({ state: "failed", position: 16, duration: play.duration, session_id: play.session_id, error: "Decoder" });
  const again = await tv.next("play");
  if (!again.url.endsWith("/hls/video.m3u8") || again.content_type !== "application/vnd.apple.mpegurl")
    fail("After a refusal the TV wasn't sent the converted stream: " + JSON.stringify(again));
  const listing = await tv.fetch(again.url);
  if (listing.status() !== 200 || !(await listing.text()).includes("#EXTM3U")) fail("The TV couldn't fetch the stream");
  await tv.report({ state: "playing", position: 16, duration: again.duration, session_id: again.session_id });

  // ── Play here: the TV stops and this screen carries on from its place ─────
  await page.getByRole("button", { name: "Play here instead", exact: true }).click();
  await tv.next("stop");
  await page.getByText("Playing on Mum's TV", { exact: true }).waitFor({ state: "detached" });
  await page.waitForFunction(() => {
    const v = document.querySelector("video");
    return v && v.readyState >= 1 && Math.abs(v.currentTime - 16) < 2.5;
  }, null, { timeout: 30000 });
  // The TV's late report no longer saves over the phone's place.
  const late = await tv.report({ state: "stopped", position: 3, duration: again.duration, session_id: again.session_id });
  if (late.saved) fail("A report after Play here saved the TV's place");

  // ── A phone: the same list, in reach ──────────────────────────────────────
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Play on TV", exact: true }).click();
  await list.waitFor();
  const box = await list.boundingBox();
  if (box.x < 0 || box.x + box.width > 390) fail("The TV list doesn't fit a phone");
  await page.screenshot({ path: path.join(out, "choose-phone.png") });
  await page.getByRole("button", { name: "Not now", exact: true }).click();
  await list.waitFor({ state: "detached" });
  await page.setViewportSize({ width: 1440, height: 710 });

  // ── Account lists the TV, and forgets it ──────────────────────────────────
  await page.goto(url + "/settings/security");
  const tvs = page.locator("section", { has: page.getByRole("heading", { name: "TVs", exact: true }) });
  await tvs.getByRole("heading", { name: "Mum's TV" }).waitFor();
  await tvs.getByText("On now").waitFor();
  await tvs.scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, "account.png") });
  await tvs.getByRole("button", { name: "Forget Mum's TV" }).click();
  await tvs.getByRole("heading", { name: "Mum's TV" }).waitFor({ state: "detached" });
  for (let i = 0; i < 50 && tv.people.length; i++) await page.waitForTimeout(100);
  if (tv.people.length) fail("The forgotten TV still lists the person");

  tv.running = false;
  if (errors.length) fail("Page errors: " + errors.join(" | "));
  await browser.close();
  console.log("TV app journey passed: " + out);
  process.exit(0);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

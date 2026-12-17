// Playing on a TV with Google Cast, from Chrome:
//   - on a secure page, Play on TV (or Chrome's own Cast menu) sends the video
//     to the TV, which fetches it itself without the viewer's sign-in; the
//     controls, subtitles and soundtrack then drive the TV, and its place is
//     saved; Play here carries on in the browser from the TV's place;
//   - a TV that refuses the file gets the converted stream;
//   - arriving with ?tv offers the TV first instead of playing here;
//   - at the server's own address (not secure), the app offers the secure
//     address and moves there signed in.
// Google's sender library is replaced by a stand-in that records what a TV
// is asked to play; the TV's own fetches are made without any sign-in.
// Needs the fixture server (tests/browser/server.py) and Google Chrome.
const { chromium, request } = require(process.env.SPARROW_PLAYWRIGHT || require.resolve("playwright", { paths: [process.cwd() + "/frontend"] }));
const fs = require("node:fs");
const path = require("node:path");
const out = path.resolve(process.env.SPARROW_VISUAL_OUT || "tests/browser/artifacts/cast");
fs.mkdirSync(out, { recursive: true });
const url = process.env.SPARROW_BROWSER_URL || "http://127.0.0.1:8891";
const state = process.env.SPARROW_BROWSER_STATE || "/tmp/sparrow-browser-check";
const fail = (message) => {
  throw new Error(message);
};

// What Google's cast_sender.js provides, as far as Sparrow uses it.
const SENDER = `(() => {
  const on = { context: {}, player: {} };
  const emit = (bag, type, event) => (bag[type] || []).forEach((f) => f(event));
  const player = { isConnected: false, isMediaLoaded: false, currentTime: 0, duration: 0, isPaused: true, isMuted: false, playerState: "IDLE" };
  const changed = () => emit(on.player, "anyChanged", {});
  const tv = (window.__tv = { loads: [], tracks: [], calls: [], player, refuse: null, changed });
  let castState = "NOT_CONNECTED";
  let session = null;
  const cast = (value) => { castState = value; emit(on.context, "caststatechanged", { castState: value }); };
  const media = { playerState: "IDLE", idleReason: null, media: null, listeners: [], activeTrackIds: [],
    addUpdateListener(f) { this.listeners.push(f); },
    editTracksInfo(request, ok) {
      tv.tracks.push(request.activeTrackIds);
      ok();
      // A TV that hasn't taken it yet (tv.slow): it shows what it did.
      if (tv.slow) return void (tv.slow -= 1);
      media.activeTrackIds = request.activeTrackIds;
      setTimeout(tv.status, 0);
    } };
  // The TV's status, sent as anything changes there.
  tv.status = () => media.listeners.forEach((f) => f(true));
  // The TV showing a subtitle (or none) of its own accord, or from its own
  // Captions button.
  tv.ownTracks = (ids) => { media.activeTrackIds = ids; tv.status(); };
  // The connection lost and found again while the TV plays on, as a reload
  // or a computer waking from sleep finds it.
  tv.drop = () => {
    session = null;
    player.isConnected = false;
    emit(on.context, "sessionstatechanged", { sessionState: "SESSION_ENDED" });
    cast("NOT_CONNECTED");
  };
  tv.rejoin = () => {
    session = connect();
    player.isConnected = true;
    emit(on.context, "sessionstatechanged", { sessionState: "SESSION_RESUMED" });
    cast("CONNECTED");
  };
  const connect = () => ({
    getCastDevice: () => ({ friendlyName: "Living Room TV" }),
    getMediaSession: () => (media.media ? media : null),
    loadMedia(request) {
      tv.loads.push(JSON.parse(JSON.stringify(request)));
      if (tv.refuse && [request.media.contentType, request.media.hlsSegmentFormat].includes(tv.refuse)) {
        tv.refuse = null;
        return Promise.reject("load_media_failed");
      }
      // The TV's own copy: what it was sent, as it was then.
      media.media = JSON.parse(JSON.stringify(request.media));
      media.activeTrackIds = request.activeTrackIds || [];
      media.playerState = request.autoplay ? "PLAYING" : "PAUSED";
      Object.assign(player, { isMediaLoaded: true, currentTime: request.currentTime, duration: request.media.duration, isPaused: !request.autoplay, playerState: media.playerState });
      setTimeout(changed, 0);
      return Promise.resolve();
    },
  });
  const context = {
    setOptions(options) { tv.options = options; },
    addEventListener(type, f) { (on.context[type] ||= []).push(f); },
    getCastState: () => castState,
    getCurrentSession: () => session,
    requestSession() {
      tv.calls.push("requestSession");
      cast("CONNECTING");
      return new Promise((resolve) => setTimeout(() => {
        session = connect();
        player.isConnected = true;
        emit(on.context, "sessionstatechanged", { sessionState: "SESSION_STARTED" });
        cast("CONNECTED");
        resolve();
      }, 200));
    },
    endCurrentSession(stop) {
      tv.calls.push("endCurrentSession:" + stop);
      session = null;
      media.media = null;
      Object.assign(player, { isConnected: false, isMediaLoaded: false, currentTime: 0 });
      emit(on.context, "sessionstatechanged", { sessionState: "SESSION_ENDED" });
      cast("NOT_CONNECTED");
      changed();
    },
  };
  class MediaInfo { constructor(id, type) { this.contentId = id; this.contentType = type; } }
  class LoadRequest { constructor(media) { this.media = media; } }
  class Track { constructor(id, type) { this.trackId = id; this.type = type; } }
  class Image { constructor(url) { this.url = url; } }
  class EditTracksInfoRequest { constructor(ids) { this.activeTrackIds = ids; } }
  window.chrome = window.chrome || {};
  window.chrome.cast = {
    AutoJoinPolicy: { ORIGIN_SCOPED: "origin_scoped" },
    Image,
    media: {
      DEFAULT_MEDIA_RECEIVER_APP_ID: "CC1AD845",
      MediaInfo, LoadRequest, Track, EditTracksInfoRequest,
      MovieMediaMetadata: class { constructor() { this.metadataType = 1; } },
      TvShowMediaMetadata: class { constructor() { this.metadataType = 2; } },
      StreamType: { BUFFERED: "BUFFERED" },
      TrackType: { TEXT: "TEXT" },
      TextTrackType: { SUBTITLES: "SUBTITLES" },
      HlsSegmentFormat: { FMP4: "fmp4", TS: "ts" },
      HlsVideoSegmentFormat: { FMP4: "fmp4", MPEG2_TS: "mpeg2_ts" },
      IdleReason: { FINISHED: "FINISHED", ERROR: "ERROR" },
    },
  };
  window.cast = { framework: {
    CastContext: { getInstance: () => context },
    RemotePlayer: function () { return player; },
    RemotePlayerController: function () {
      return {
        addEventListener(type, f) { (on.player[type] ||= []).push(f); },
        playOrPause() { tv.calls.push("playOrPause"); player.isPaused = !player.isPaused; changed(); },
        seek() { tv.calls.push("seek:" + player.currentTime); changed(); },
        muteOrUnmute() { player.isMuted = !player.isMuted; changed(); },
      };
    },
    CastContextEventType: { CAST_STATE_CHANGED: "caststatechanged", SESSION_STATE_CHANGED: "sessionstatechanged" },
    RemotePlayerEventType: { ANY_CHANGE: "anyChanged" },
    CastState: { NO_DEVICES_AVAILABLE: "NO_DEVICES_AVAILABLE", NOT_CONNECTED: "NOT_CONNECTED", CONNECTING: "CONNECTING", CONNECTED: "CONNECTED" },
    SessionState: { SESSION_STARTED: "SESSION_STARTED", SESSION_RESUMED: "SESSION_RESUMED", SESSION_ENDED: "SESSION_ENDED" },
  } };
  setTimeout(() => window.__onGCastApiAvailable && window.__onGCastApiAvailable(true), 50);
})();`;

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

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.SPARROW_CHROME || "/usr/bin/google-chrome",
    headless: true,
    // sparrow.test is this fixture at an address that isn't secure, as a
    // server's own IP address is.
    args: ["--no-sandbox", "--autoplay-policy=no-user-gesture-required", "--host-resolver-rules=MAP sparrow.test 127.0.0.1"],
  });
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  await context.route(/gstatic\.com\/cv\/js\/sender\//, (route) =>
    route.fulfill({ contentType: "text/javascript", body: SENDER }),
  );
  const page = await context.newPage();
  globalThis.page = page;
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const traffic = [];
  globalThis.traffic = traffic;
  page.on("response", (r) => {
    const where = new URL(r.url());
    if (where.pathname.startsWith("/api/v1/playback") && r.request().method() !== "GET")
      traffic.push(
        `${r.request().method()} ${where.pathname.replace(/[0-9a-f]{32}/, (id) => id.slice(0, 6))} ${r.status()} ${r.request().postData() || ""}`,
      );
  });
  await signIn(page, url);
  const items = await (await page.request.get(url + "/api/v1/catalogue")).json();
  const asset = items.find((i) => i.title === "The Quiet Planet").assets[0];
  const started = [];
  page.on("response", async (r) => {
    if (r.ok() && r.request().method() === "POST" && new URL(r.url()).pathname === "/api/v1/playback")
      started.push({ ...(await r.json().catch(() => ({}))), asked: r.request().postDataJSON() });
  });
  const tvClient = await request.newContext(); // A TV: no sign-in.
  const video = page.locator("video");
  const playing = () =>
    page.waitForFunction(() => {
      const v = document.querySelector("video");
      return v && v.readyState >= 3 && !v.paused && v.currentTime > 0;
    }, null, { timeout: 30000 });
  const loads = (n) => page.waitForFunction((count) => window.__tv?.loads.length >= count, n, { timeout: 30000 });
  const lastLoad = () => page.evaluate(() => window.__tv.loads[window.__tv.loads.length - 1]);

  // ── Play on TV, from playing here ───────────────────────────────────────
  await page.goto(`${url}/watch/${asset.id}`);
  await playing();
  await video.evaluate((v) => (v.currentTime = 6));
  await page.waitForFunction(() => document.querySelector("video").currentTime > 6.2);
  const tvButton = page.getByRole("button", { name: "Play on TV", exact: true });
  await tvButton.click();
  await loads(1);
  const first = await lastLoad();
  const asked = started[started.length - 1].asked;
  if (JSON.stringify(asked.supported_video) !== '["h264"]') fail("The TV's stream wasn't asked for as H.264: " + JSON.stringify(asked));
  if (!first.media.contentId.startsWith(url + "/api/v1/cast/")) fail("The TV wasn't given a cast link: " + first.media.contentId);
  if (first.media.contentType !== "video/mp4") fail("Expected the MP4 itself: " + first.media.contentType);
  if (first.currentTime < 6 || first.currentTime > 9) fail("The TV didn't start from the place reached here: " + first.currentTime);
  if (!first.autoplay) fail("The TV didn't carry on playing");
  if (first.media.customData.sparrow.asset !== asset.id) fail("The TV's media isn't marked as this title");
  if (!first.media.tracks.length || first.media.tracks[0].trackContentType !== "text/vtt") fail("No subtitles offered to the TV");
  if (first.media.metadata.title !== "The Quiet Planet") fail("The TV's title: " + first.media.metadata.title);
  // The TV fetches the video and the subtitles itself, signed in as nobody.
  const ranged = await tvClient.get(first.media.contentId, { headers: { Range: "bytes=0-99" } });
  if (ranged.status() !== 206) fail("The TV couldn't fetch the video: " + ranged.status());
  const vtt = await tvClient.get(first.media.tracks[0].trackContentId);
  if (!(await vtt.text()).startsWith("WEBVTT")) fail("The TV couldn't fetch the subtitles");
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();
  if (!(await video.evaluate((v) => v.paused))) fail("The browser kept playing alongside the TV");
  await page.screenshot({ path: path.join(out, "on-tv.png") });

  // ── The controls drive the TV ───────────────────────────────────────────
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await page.getByRole("button", { name: "Play", exact: true }).waitFor();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await page.getByRole("slider", { name: "Position" }).fill("15");
  await page.waitForFunction(() => window.__tv.calls.includes("seek:15"));
  if (!(await video.evaluate((v) => v.paused))) fail("Pressing play played in the browser too");
  // Its place is saved: the resume point is the TV's.
  let saved = 0;
  for (let i = 0; i < 20 && Math.abs(saved - 15) > 0.5; i++) {
    await page.waitForTimeout(250);
    const detail = await (await page.request.get(`${url}/api/v1/assets/${asset.id}`)).json();
    saved = detail.asset.watch?.position ?? 0;
  }
  if (Math.abs(saved - 15) > 0.5) fail("The TV's place wasn't saved: " + saved);
  // Subtitles chosen here show on the TV.
  await page.getByRole("button", { name: "Audio and subtitles", exact: true }).click();
  const subtitles = page.getByRole("group", { name: "Subtitles", exact: true }).getByRole("radio");
  await subtitles.nth(0).check();
  await page.waitForFunction(() => JSON.stringify(window.__tv.tracks.at(-1)) === "[]");
  await subtitles.nth(1).check();
  await page.waitForFunction(() => JSON.stringify(window.__tv.tracks.at(-1)) === "[1]");
  // Another soundtrack: the TV gets that stream, from where it had got to.
  await page.getByRole("group", { name: "Audio", exact: true }).getByRole("radio").nth(1).check();
  await loads(2);
  const second = await lastLoad();
  if (second.media.customData.sparrow.audio === first.media.customData.sparrow.audio) fail("The soundtrack didn't change on the TV");
  if (Math.abs(second.currentTime - 15) > 1) fail("The soundtrack switch went back to " + second.currentTime);
  if (JSON.stringify(second.activeTrackIds) !== "[1]") fail("The subtitles didn't follow the soundtrack switch: " + JSON.stringify(second.activeTrackIds));
  // That soundtrack plays as a copied stream, named with its codecs.
  if (second.media.hlsSegmentFormat !== "fmp4") fail("Expected the copied stream: " + JSON.stringify(second.media));
  const copied = await (await tvClient.get(second.media.contentId)).text();
  if (!copied.includes('CODECS="avc1.640028,mp4a.40.2"') || !copied.includes("video.m3u8")) fail("The copied stream's listing: " + copied);
  const pieces = await (await tvClient.get(second.media.contentId.replace("tv.m3u8", "video.m3u8"))).text();
  const init = await tvClient.get(second.media.contentId.replace("tv.m3u8", "init.mp4"));
  if (!pieces.includes(".m4s") || init.status() !== 200) fail("The TV couldn't fetch the copied stream: " + init.status());
  // The first stream's link ends once the TV has the next.
  let ended = 200;
  for (let i = 0; i < 20 && ended !== 404; i++) {
    await page.waitForTimeout(200);
    ended = (await tvClient.head(first.media.contentId)).status();
  }
  if (ended !== 404) fail("The replaced stream's link still works: " + ended);
  await page.keyboard.press("Escape");
  await page.screenshot({ path: path.join(out, "on-tv-controls.png") });
  // Subtitles in reach on the TV screen itself: the shared dropdown, as
  // wide as its choice and centred with the rest of the screen.
  const onTvSubtitles = page.getByRole("button", { name: /^Subtitles: / });
  const chooseOnTv = async (name) => {
    await onTvSubtitles.click();
    await page.getByRole("listbox").getByRole("option", { name, exact: true }).click();
    await page.getByRole("listbox").waitFor({ state: "detached" });
  };
  const centred = async (width) => {
    const boxes = await page.evaluate(() => {
      const box = (el) => el && el.getBoundingClientRect().toJSON();
      const status = document.querySelector(".screen-status.on-tv");
      return {
        screen: box(status),
        control: box(status.querySelector(".tv-subtitles")),
        button: box(status.querySelector(".btn.on-screen")),
        line: box(status.querySelector("p")),
      };
    });
    const middle = (b) => b.x + b.width / 2;
    const screen = middle(boxes.screen);
    for (const part of ["control", "button", "line"])
      if (Math.abs(middle(boxes[part]) - screen) > 2)
        fail(`At ${width}px the TV screen's ${part} is off centre: ${middle(boxes[part])} vs ${screen}`);
    if (boxes.control.width > Math.max(boxes.button.width * 1.6, 260))
      fail(`At ${width}px the subtitle choice is wider than its value: ${boxes.control.width}px`);
    if (boxes.control.right > width || boxes.control.x < 0) fail(`At ${width}px the subtitle choice overflows`);
  };
  const saysOnTv = async (label, says = true) => {
    const right = async () => ((await onTvSubtitles.getAttribute("aria-label")) === label) === says;
    for (let i = 0; i < 40 && !(await right()); i++) await page.waitForTimeout(100);
    if (!(await right()))
      fail(`The TV screen's choice says "${await onTvSubtitles.getAttribute("aria-label")}"${says ? `, not "${label}"` : ""}`);
  };
  const tracksSent = () => page.evaluate(() => window.__tv.tracks.length);
  await chooseOnTv("Off");
  await page.waitForFunction(() => JSON.stringify(window.__tv.tracks.at(-1)) === "[]");
  if ((await onTvSubtitles.getAttribute("aria-label")) !== "Subtitles: Off") fail("The TV screen's choice doesn't say Off");
  await centred(1280);
  // Changed on the TV itself (its own Captions button): this page follows,
  // and sends nothing back.
  let sent = await tracksSent();
  await page.evaluate(() => window.__tv.ownTracks([1]));
  await saysOnTv("Subtitles: Off", false);
  await page.evaluate(() => window.__tv.ownTracks([]));
  await saysOnTv("Subtitles: Off");
  await page.waitForTimeout(500);
  if ((await tracksSent()) !== sent)
    fail("A subtitle changed on the TV was sent back: " + JSON.stringify(await page.evaluate((n) => window.__tv.tracks.slice(n), sent)));
  // One the TV turns on by itself as it takes a choice is put right.
  await onTvSubtitles.click();
  await page.getByRole("listbox").getByRole("option").nth(1).click();
  await page.waitForFunction(() => JSON.stringify(window.__tv.tracks.at(-1)) === "[1]");
  sent = await tracksSent();
  await page.evaluate(() => (window.__tv.slow = 1));
  await chooseOnTv("Off");
  await page.evaluate(() => window.__tv.ownTracks([1]));
  await page.waitForFunction((n) => window.__tv.tracks.length > n + 1 && JSON.stringify(window.__tv.tracks.at(-1)) === "[]", sent);
  await saysOnTv("Subtitles: Off");
  // The panel agrees, and a subtitle chosen there shows again.
  await page.getByRole("button", { name: "Audio and subtitles", exact: true }).click();
  if (!(await page.getByRole("group", { name: "Subtitles", exact: true }).getByRole("radio").nth(0).isChecked())) fail("The panel didn't show subtitles off");
  await page.keyboard.press("Escape");
  await onTvSubtitles.click();
  await page.getByRole("listbox").getByRole("option").nth(1).click();
  await page.waitForFunction(() => JSON.stringify(window.__tv.tracks.at(-1)) === "[1]");
  await centred(1280);
  // Sparrow's mark stands aside for the TV button.
  if (await page.locator(".theatre-top .theatre-mark").count()) fail("Sparrow's mark showed beside the TV button");
  await page.waitForTimeout(300); // The chevron turns back.
  await page.screenshot({ path: path.join(out, "on-tv-subtitles.png") });
  await onTvSubtitles.click();
  await page.getByRole("listbox").waitFor();
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(out, "on-tv-menu.png") });
  // The open menu has the keys: Escape closes it.
  if ((await page.evaluate(() => document.activeElement?.getAttribute("role"))) !== "listbox")
    fail("The open subtitle menu didn't take focus");
  await page.keyboard.press("Escape");
  await page.getByRole("listbox").waitFor({ state: "detached" });
  // A phone: the same column, the choice as a sheet from the bottom.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();
  await centred(390);
  await page.screenshot({ path: path.join(out, "on-tv-phone.png") });
  await onTvSubtitles.click();
  await page.getByRole("listbox").waitFor();
  await page.waitForTimeout(400); // The sheet slides up.
  await page.screenshot({ path: path.join(out, "on-tv-phone-sheet.png") });
  await page.keyboard.press("Escape");
  await page.getByRole("listbox").waitFor({ state: "detached" });
  await page.setViewportSize({ width: 1280, height: 800 });

  // ── Lost and found again: the TV's subtitle, not the one it was sent with
  await page.evaluate(() => window.__tv.ownTracks([]));
  await saysOnTv("Subtitles: Off");
  sent = await tracksSent();
  const loadsBefore = await page.evaluate(() => window.__tv.loads.length);
  const openedBefore = started.length;
  await page.evaluate(() => window.__tv.drop());
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor({ state: "detached" });
  for (let i = 0; i < 50 && started.length === openedBefore; i++) await page.waitForTimeout(100);
  await page.evaluate(() => window.__tv.rejoin());
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();
  // Straight away, before the TV next says anything.
  await saysOnTv("Subtitles: Off");
  await page.evaluate(() => window.__tv.status());
  await page.waitForTimeout(500);
  if ((await tracksSent()) !== sent)
    fail("Rejoining turned the TV's subtitles back on: " + JSON.stringify(await page.evaluate((n) => window.__tv.tracks.slice(n), sent)));
  if ((await page.evaluate(() => window.__tv.loads.length)) !== loadsBefore) fail("Rejoining sent it to the TV again");
  await saysOnTv("Subtitles: Off");

  // ── Browse while it plays: the mini player ──────────────────────────────
  const sentBefore = await page.evaluate(() => window.__tv.loads.length);
  const stopsBefore = () => page.evaluate(() => window.__tv.calls.filter((c) => c === "endCurrentSession:true").length);
  const stops = await stopsBefore();
  await page.getByRole("button", { name: "Back to title", exact: true }).click();
  const mini = page.getByRole("complementary", { name: "Playing on Living Room TV" });
  await mini.waitFor();
  if (!(await mini.innerText()).includes("The Quiet Planet")) fail("The mini player doesn't name it: " + (await mini.innerText()));
  if ((await stopsBefore()) !== stops) fail("Leaving the film stopped the TV");
  await mini.getByRole("button", { name: "Pause on the TV", exact: true }).click();
  await mini.getByRole("button", { name: "Play on the TV", exact: true }).click();
  await mini.getByRole("button", { name: "Pause on the TV", exact: true }).waitFor();
  if (!(await page.evaluate(() => window.__tv.calls.filter((c) => c === "playOrPause").length >= 2))) fail("The mini player didn't drive the TV");
  await page.screenshot({ path: path.join(out, "tv-mini.png") });
  // Back to it: the film's page, still on the TV, nothing sent again.
  await mini.getByRole("button", { name: /The Quiet Planet/ }).click();
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();
  if (await mini.count()) fail("The mini player stayed on the film's page");
  await page.waitForTimeout(800);
  if ((await page.evaluate(() => window.__tv.loads.length)) !== sentBefore) fail("Going back sent it to the TV again");
  // Hidden: it goes, and the TV plays on.
  await page.getByRole("button", { name: "Back to title", exact: true }).click();
  await mini.getByRole("button", { name: "Hide this player", exact: true }).click();
  await mini.waitFor({ state: "detached" });
  if ((await stopsBefore()) !== stops) fail("Hiding the mini player stopped the TV");
  await page.goBack();
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();

  // ── Play here: the browser carries on from the TV's place ───────────────
  const here = started.length;
  await page.getByRole("button", { name: "Play here instead", exact: true }).click();
  await page.waitForFunction(() => window.__tv.calls.includes("endCurrentSession:true"));
  await playing();
  const back = started[here];
  if (!back || Math.abs(back.asked.position - 15) > 1) fail("Play here didn't start from the TV's place: " + JSON.stringify(back?.asked));
  const at = await video.evaluate((v) => v.currentTime);
  if (at < 14) fail("The browser started from " + at);
  if (await page.getByText("Playing on Living Room TV").count()) fail("Still says it's on the TV");

  // ── A TV that refuses what it's given gets the converted stream ─────────
  // (The second soundtrack plays as a copied stream: fragmented MP4 pieces.)
  await page.evaluate(() => (window.__tv.refuse = "fmp4"));
  await tvButton.click();
  await loads(4);
  const refused = await page.evaluate(() => window.__tv.loads[2].media);
  if (refused.hlsSegmentFormat !== "fmp4" || !refused.contentId.endsWith("/hls/tv.m3u8"))
    fail("The copied stream wasn't offered first: " + JSON.stringify(refused));
  // Refused, its links end.
  if ((await tvClient.get(refused.contentId)).status() !== 404) fail("The refused stream's link still works");
  const converted = await lastLoad();
  if (converted.media.contentType !== "application/vnd.apple.mpegurl" || converted.media.hlsSegmentFormat !== "ts")
    fail("The TV wasn't given the converted stream: " + converted.media.contentType + " " + converted.media.hlsSegmentFormat);
  const named = await (await tvClient.get(converted.media.contentId)).text();
  if (!named.includes('CODECS="avc1.640028,mp4a.40.2"')) fail("The TV's stream doesn't name its codecs: " + named);
  const listing = await (await tvClient.get(converted.media.contentId.replace("tv.m3u8", "converted.m3u8"))).text();
  if (!listing.includes("0.ts")) fail("The converted listing: " + listing);
  const piece = await tvClient.get(converted.media.contentId.replace("tv.m3u8", "0.ts"));
  if (piece.status() !== 200 || (await piece.body()).length < 1000) fail("The TV couldn't fetch a converted piece: " + piece.status());
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();
  await page.getByRole("button", { name: "Play here instead", exact: true }).click();
  await playing();

  // ── Arriving to play on a TV: the TV first ──────────────────────────────
  await page.goto(`${url}/watch/${asset.id}?tv=1`);
  const choose = page.getByRole("button", { name: "Choose your TV", exact: true });
  await choose.waitFor();
  await page.waitForTimeout(1500);
  if (!(await video.evaluate((v) => v.paused))) fail("It played here before the TV was chosen");
  if (page.url().includes("tv=1")) fail("?tv stayed in the address: " + page.url());
  await page.screenshot({ path: path.join(out, "choose-tv.png") });
  const before = await page.evaluate(() => window.__tv.loads.length);
  await choose.click();
  await loads(before + 1);
  if (!(await lastLoad()).autoplay) fail("The chosen TV didn't start playing");
  await page.getByText("Playing on Living Room TV", { exact: true }).waitFor();
  // Stopped from the mini player: the TV ends and the player goes (a new
  // TV session shows it again after Hide).
  const finished = await stopsBefore();
  await page.getByRole("button", { name: "Back to title", exact: true }).click();
  await mini.getByRole("button", { name: "Stop playing on the TV", exact: true }).click();
  await page.waitForFunction((n) => window.__tv.calls.filter((c) => c === "endCurrentSession:true").length > n, finished);
  await mini.waitFor({ state: "detached" });
  if (errors.length) fail("Page errors: " + errors.join(" | "));

  // ── At the server's own address: offered the secure one ─────────────────
  const plain = url.replace("127.0.0.1", "sparrow.test");
  const secure = "https://secure.sparrow.test:9443";
  const away = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const offer = await away.newPage();
  globalThis.page = offer;
  offer.on("pageerror", (e) => errors.push(e.message));
  await away.route("**/api/v1/auth/status", async (route) => {
    // (Fetched as Node sees it: the same server, sign-in included.)
    const response = await route.fetch({ url: route.request().url().replace("sparrow.test", "127.0.0.1") });
    const body = await response.json();
    await route.fulfill({ response, json: body.user ? { ...body, secure_address: secure } : body });
  });
  await away.route(secure + "/**", (route) => route.fulfill({ contentType: "text/html", body: "<p>Secure</p>" }));
  // Only Chrome knows sparrow.test: sign in from the page itself.
  await offer.goto(plain + "/login");
  const status = await offer.evaluate(() =>
    fetch("/api/v1/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Sparrow-Request": "1" },
      body: JSON.stringify({ username: "owner", password: "fixture-password-123" }),
    }).then((r) => r.status),
  );
  if (status !== 200) fail("Sign-in at the plain address failed: " + status);
  await offer.goto(plain);
  if (await offer.evaluate(() => window.isSecureContext)) fail("sparrow.test counted as secure");
  await offer.getByText(/Sparrow has a secure address/).waitFor();
  await offer.screenshot({ path: path.join(out, "secure-notice.png") });
  await offer.goto(`${plain}/watch/${asset.id}`);
  await offer.getByRole("button", { name: "Play on TV", exact: true }).click();
  const dialog = offer.getByRole("dialog", { name: "Play on your TV" });
  await dialog.waitFor();
  await offer.screenshot({ path: path.join(out, "secure-offer.png") });
  await dialog.getByRole("button", { name: "Open the secure address", exact: true }).click();
  await offer.waitForURL((u) => u.href.startsWith(secure), { timeout: 15000 });
  const moved = new URL(offer.url());
  if (moved.pathname !== `/watch/${asset.id}` || moved.search !== "?tv=1") fail("Didn't move to this title: " + offer.url());
  const code = new URLSearchParams(moved.hash.slice(1)).get("signin");
  if (!code) fail("No sign-in code came along: " + offer.url());
  // The code signs in once, where it's taken.
  const newcomer = await request.newContext();
  const redeemed = await newcomer.post(url + "/api/v1/auth/device-link/redeem", {
    headers: { "X-Sparrow-Request": "1" },
    data: { code },
  });
  if (!redeemed.ok()) fail("The code didn't sign in: " + (await redeemed.text()));
  const again = await newcomer.post(url + "/api/v1/auth/device-link/redeem", {
    headers: { "X-Sparrow-Request": "1" },
    data: { code },
  });
  if (again.ok()) fail("The code signed in twice");
  if (errors.length) fail("Page errors: " + errors.join(" | "));
  fs.writeFileSync(path.join(out, "cast-results.json"), JSON.stringify({ passed: true, loads: await page.evaluate(() => window.__tv.loads.length) }, null, 2));
  console.log("cast: passed");
  await browser.close();
})().catch(async (e) => {
  console.error(e);
  console.error("Playback traffic:\n" + (globalThis.traffic || []).join("\n"));
  const tv = await globalThis.page
    ?.evaluate(() => window.__tv && { calls: window.__tv.calls, loads: window.__tv.loads.length, tracks: window.__tv.tracks })
    .catch(() => "?");
  console.error("TV:", JSON.stringify(tv));
  await globalThis.page?.screenshot({ path: path.join(out, "failure.png") }).catch(() => {});
  process.exit(1);
});

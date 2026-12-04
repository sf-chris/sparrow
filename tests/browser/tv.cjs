/* Play on a TV paired by code, end to end in two real browsers: a "TV" opens
 * Sparrow's TV page and shows a code, a "phone" enters it from Play on TV, the
 * TV plays the fixture video, and the phone is the remote (pause, then hand
 * back to the phone at the TV's place). Run against the isolated fixture:
 *   SPARROW_BROWSER_STATE=... SPARROW_BROWSER_PORT=... .venv/bin/python tests/browser/server.py
 *   SPARROW_BROWSER_URL=http://127.0.0.1:<port> node tests/browser/tv.cjs */
const { chromium } = require(require.resolve('playwright', { paths: [process.cwd() + '/frontend'] }));
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const base = process.env.SPARROW_BROWSER_URL || 'http://127.0.0.1:8891';
const out = process.env.SPARROW_VISUAL_OUT || 'tests/browser/artifacts/tv';
const state = process.env.SPARROW_BROWSER_STATE || '/tmp/sparrow-browser-check';
// SPARROW_TV_AUTOPLAY=strict: a TV browser that won't start sound unprompted.
const strict = process.env.SPARROW_TV_AUTOPLAY === 'strict';

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch({
    executablePath: process.env.SPARROW_CHROME || '/usr/bin/google-chrome',
    headless: true,
    args: ['--no-sandbox', '--autoplay-policy=no-user-gesture-required'],
  });
  const errors = [];
  try {
    const options = { reducedMotion: 'reduce', serviceWorkers: 'block', locale: 'en-NZ' };
    const phone = await browser.newContext({ ...options, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
    const headers = { 'X-Sparrow-Request': '1' };
    const status = await (await phone.request.get(base + '/api/v1/auth/status')).json();
    if (status.needs_setup) {
      const code = fs.readFileSync(path.join(state, 'owner-setup-code'), 'utf8').trim();
      const made = await phone.request.post(base + '/api/v1/auth/bootstrap', {
        headers, data: { username: 'owner', password: 'fixture-password-123', name: 'Owner', setup_code: code },
      });
      assert.equal(made.status(), 200, await made.text());
    } else {
      const login = await phone.request.post(base + '/api/v1/auth/login', {
        headers, data: { username: 'owner', password: 'fixture-password-123' },
      });
      assert.equal(login.status(), 200, await login.text());
    }
    await phone.request.patch(base + '/api/v1/preferences', { headers, data: { values: {} } });

    // The TV: its own browser, signed out, opens /tv and shows a code.
    const tvContext = await browser.newContext({ ...options, viewport: { width: 1920, height: 1080 } });
    if (strict)
      // As TV browsers do: no sound until someone presses a button on the page.
      await tvContext.addInitScript(() => {
        const play = HTMLMediaElement.prototype.play;
        let pressed = false;
        addEventListener('keydown', () => (pressed = true), true);
        HTMLMediaElement.prototype.play = function () {
          if (!this.muted && !pressed)
            return Promise.reject(new DOMException('No sound without a press', 'NotAllowedError'));
          return play.call(this);
        };
      });
    const tv = await tvContext.newPage();
    tv.on('pageerror', (e) => errors.push('tv: ' + e.message));
    await tv.goto(base + '/tv');
    await tv.waitForSelector('.tv-code');
    const code = (await tv.textContent('.tv-code')).replace(/\s/g, '');
    assert.match(code, /^[A-Z2-9]{6}$/);
    await tv.screenshot({ path: path.join(out, 'tv-code.png') });

    // The phone: Play on TV on the title page, Connect a TV, enter the code.
    const page = await phone.newPage();
    page.on('pageerror', (e) => errors.push('phone: ' + e.message));
    await page.goto(base + '/title/movie/102');
    await page.getByRole('button', { name: 'Play on TV' }).first().click();
    // With nothing paired the picker may open straight on the code form.
    await page.waitForSelector('.tv-options, .tv-connect');
    const connect = page.getByRole('button', { name: /Connect a TV/ });
    if (await connect.isVisible()) await connect.click();
    await page.getByLabel('Code on the TV').waitFor();
    await page.screenshot({ path: path.join(out, 'phone-connect.png') });
    await page.getByLabel('Code on the TV').fill(code.toLowerCase());
    await page.getByLabel('Name this TV').fill('Mum’s TV');
    await page.getByRole('button', { name: 'Connect TV' }).click();
    await page.waitForURL(/\/remote\/screen\//);
    const screen = page.url().split('/remote/screen/')[1];

    if (strict) {
      // The picture starts silent; the phone says to press OK, and OK gives sound.
      await page.waitForFunction(
        () => document.querySelector('.remote-state')?.textContent === 'Press OK on the TV remote for sound',
        null, { timeout: 30000 }).catch(async (e) => {
          await tv.screenshot({ path: path.join(out, 'tv-press-ok-failed.png') });
          await page.screenshot({ path: path.join(out, 'phone-press-ok-failed.png') });
          console.log('TV video:', await tv.evaluate(() => { const v = document.querySelector('video'); return { paused: v.paused, muted: v.muted, t: v.currentTime }; }));
          throw e;
        });
      await tv.screenshot({ path: path.join(out, 'tv-press-ok.png') });
      await tv.keyboard.press('Enter');
      await tv.waitForFunction(() => !document.querySelector('video').muted, null, { timeout: 5000 });
    }
    // The TV plays the video; the phone shows it playing.
    await tv.waitForFunction(() => {
      const v = document.querySelector('video');
      return v && !v.paused && v.currentTime > 1;
    }, null, { timeout: 30000 });
    await page.waitForFunction(() => document.querySelector('.remote-state')?.textContent === 'Playing', null, { timeout: 15000 });
    await tv.screenshot({ path: path.join(out, 'tv-playing.png') });
    await page.screenshot({ path: path.join(out, 'phone-remote.png') });

    // Pause from the phone reaches the TV.
    await page.getByRole('button', { name: 'Pause' }).click();
    await tv.waitForFunction(() => document.querySelector('video').paused, null, { timeout: 10000 });
    await page.waitForFunction(() => document.querySelector('.remote-state')?.textContent === 'Paused', null, { timeout: 10000 });
    const at = await tv.evaluate(() => document.querySelector('video').currentTime);
    await tv.screenshot({ path: path.join(out, 'tv-paused.png') });

    // The picker now lists the TV, ready, and offers it first.
    const title = await phone.newPage();
    await title.goto(base + '/title/movie/102');
    await title.getByRole('button', { name: 'Play on TV' }).first().click();
    await title.waitForSelector('.tv-suggestion');
    assert.match(await title.textContent('.tv-suggestion'), /Mum’s TV/);
    await title.screenshot({ path: path.join(out, 'phone-picker.png') });
    await title.close();

    // Hand back: the phone carries on from the TV's place.
    await page.getByRole('button', { name: 'Watch on this phone' }).click();
    await page.waitForURL(/\/watch\//);
    const asset = page.url().split('/watch/')[1];
    const saved = await (await phone.request.get(base + '/api/v1/assets/' + asset)).json();
    assert(Math.abs(saved.asset.watch.position - at) < 2, `saved ${saved.asset.watch.position}, TV at ${at}`);
    await tv.waitForSelector('.tv-ready', { timeout: 10000 });
    await tv.screenshot({ path: path.join(out, 'tv-ready.png') });

    // A copy the TV can't play as it is arrives converted, through hls.js.
    const converted = await (await phone.request.post(base + '/api/v1/playback', {
      headers, data: { asset_id: asset, force_transcode: true, position: 3 },
    })).json();
    assert.equal(converted.mode, 'hls');
    const sent = await phone.request.post(base + `/api/v1/screens/${screen}/play`, {
      headers, data: { session_id: converted.id, subtitle: -1 },
    });
    assert.equal(sent.status(), 200, await sent.text());
    await tv.waitForFunction(() => {
      const v = document.querySelector('video');
      return v && !v.paused && v.currentTime > 4;
    }, null, { timeout: 45000 });
    await phone.request.post(base + `/api/v1/screens/${screen}/control`, { headers, data: { action: 'stop' } });
    assert.deepEqual(errors, []);
    console.log(`TV journey passed: code ${code}, handed back at ${at.toFixed(1)} s; screenshots in ${out}`);
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exit(1);
});

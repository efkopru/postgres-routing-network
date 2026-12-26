// Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
// SPDX-License-Identifier: BSD-2-Clause
// Checks the built Dallas drive-time map page in headless Chrome over the DevTools Protocol.
// No dependencies: Node 22 or later brings fetch and WebSocket.
//
//   node tools/interactive_map/check_page.mjs                 # Chrome picks the WebGL backend
//   node tools/interactive_map/check_page.mjs --software-gl   # force software WebGL (SwiftShader)
//   node tools/interactive_map/check_page.mjs --only=desktop  # some parts only, so that runs can go side by side:
//                                                             # timings, desktop, basemaps, phone, served, fallback
//
// The run works on the built files (build first: python tools/interactive_map/build_page.py):
//   1. timings: outputs/dallas-drive-time-map.html (the single-file variant) is loaded a few times in pages
//      that the check only drives, for the time from navigation to a drawn map and the time to switch views;
//   2. the single file at 1440x900 with the OpenFreeMap host blocked, so that the page falls back to its own
//      drawing of the base map (the colored lines then have nothing above them, which the pixel checks need):
//      document rules, the three views, what window.__dallasMap.pick() makes the tooltip say at sample points,
//      a real mouse pointer, screen pixels against the legend colors, keyboard use, a window resize;
//   3. the single file at 1440x900 with its tile basemaps: appearance (auto, light, dark), basemap switching,
//      the credit line per basemap, what is kept between visits;
//   4. the single file at 390x844 with touch emulation: layout, a real tap, the 375 px width;
//   5. outputs/dallas-map/index.html over a local HTTP server, fetching its four data files;
//   6. the page when it cannot start: map library blocked, a data file blocked, meta.json blocked, a browser
//      that cannot unpack the data, a browser without WebGL.
// Parts 2 to 6 fail on any console error, uncaught exception, failed request or request to a host other than
// the map library's, the typefaces' and the three basemap hosts (the requests a part blocks on purpose excepted).
// Parts 3 to 5 load basemap tiles, so the run needs the network.
// Screenshots go to outputs/dallas-map/checks/. The exit code is 0 only when every check passes.
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const SOURCE = path.join(ROOT, 'tools', 'interactive_map', 'page', 'index.html');
const SERVED_DIR = path.join(ROOT, 'outputs', 'dallas-map');
const SINGLE_FILE = path.join(ROOT, 'outputs', 'dallas-drive-time-map.html');
const SHOTS_DIR = path.join(SERVED_DIR, 'checks');
const CHROME = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const ALLOWED_HOSTS = new Set(['cdnjs.cloudflare.com', 'fonts.googleapis.com', 'fonts.gstatic.com',
  'tiles.openfreemap.org', 'basemap.nationalmap.gov', 'imagery.nationalmap.gov']);
const OPENFREEMAP = '*://tiles.openfreemap.org/*';
const OFM_CREDIT = 'OpenFreeMap © OpenMapTiles Data from OpenStreetMap', USGS_CREDIT = 'USDA, USGS The National Map: Orthoimagery';
const LIBRARY = 'https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.js';
const VIEWS = ['drive-time', 'fire-stations', 'bridge-closure'];
const LIGHT_SCHEME = { name: 'prefers-color-scheme', value: 'light' };   // every page starts in the light appearance, whatever the machine's setting
const DESKTOP = { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false };
const PHONE = { width: 390, height: 844, deviceScaleFactor: 2, mobile: true };
const SOFTWARE_GL = process.argv.includes('--software-gl');
const PARTS = ['timings', 'desktop', 'basemaps', 'phone', 'served', 'fallback'];
const ONLY = (process.argv.find(argument => argument.startsWith('--only=')) || '').slice(7).split(',').filter(Boolean);
const wanted = part => !ONLY.length || ONLY.includes(part);
const READY_TIMEOUT_MS = 120000;

// ---------------------------------------------------------------------------- results
let failures = 0, passes = 0;
const timings = [];
function check(name, passed, detail = '') {
  if (passed) passes++; else failures++;
  console.log(`  ${passed ? 'ok    ' : 'FAILED'} ${name}${detail ? `: ${detail}` : ''}`);
  return passed;
}
const begun = Date.now();
const section = title => console.log(`\n${title} (${((Date.now() - begun) / 1000).toFixed(0)} s into the run)`);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
// A time limit for Promise.race: its timer does not keep the process alive once the run is over.
const timeLimit = ms => new Promise(resolve => setTimeout(resolve, ms).unref());
const plain = text => String(text).replace(/\u00a0/g, ' ').replace(/\s+/g, ' ').trim();

// ---------------------------------------------------------------------------- PNG pixels
function paeth(a, b, c) {
  const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
  return pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
}

// Decodes an 8-bit RGB or RGBA PNG without interlacing (what Chrome's screenshots are).
function decodePng(buffer) {
  let at = 8, width = 0, height = 0, channels = 0;
  const parts = [];
  while (at < buffer.length) {
    const length = buffer.readUInt32BE(at), type = buffer.toString('latin1', at + 4, at + 8);
    const body = buffer.subarray(at + 8, at + 8 + length);
    if (type === 'IHDR') {
      width = body.readUInt32BE(0); height = body.readUInt32BE(4);
      if (body[8] !== 8 || (body[9] !== 2 && body[9] !== 6) || body[12] !== 0) throw new Error('unexpected PNG layout');
      channels = body[9] === 6 ? 4 : 3;
    } else if (type === 'IDAT') parts.push(body);
    at += 12 + length;
  }
  const raw = zlib.inflateSync(Buffer.concat(parts)), stride = width * channels, data = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)], row = y * (stride + 1) + 1, out = y * stride;
    for (let i = 0; i < stride; i++) {
      const left = i >= channels ? data[out + i - channels] : 0, up = y ? data[out + i - stride] : 0;
      const corner = y && i >= channels ? data[out + i - stride - channels] : 0, value = raw[row + i];
      data[out + i] = (value + (filter === 0 ? 0 : filter === 1 ? left : filter === 2 ? up
        : filter === 3 ? (left + up) >> 1 : paeth(left, up, corner))) & 255;
    }
  }
  return { width, height, channels, data };
}
function pixel(image, x, y) {
  const at = (Math.round(y) * image.width + Math.round(x)) * image.channels;
  return [image.data[at], image.data[at + 1], image.data[at + 2]];
}
const hexColor = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));
const colorGap = (a, b) => Math.max(Math.abs(a[0] - b[0]), Math.abs(a[1] - b[1]), Math.abs(a[2] - b[2]));
const rgb = c => `rgb(${c.join(',')})`;

// ---------------------------------------------------------------------------- Chrome over CDP
function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => { const { port } = server.address(); server.close(() => resolve(port)); });
  });
}

class Browser {
  static async launch(extra = []) {
    const port = await freePort();
    const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'dallas-map-check-'));
    const args = [
      '--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, '--remote-allow-origins=*',
      '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--hide-scrollbars', '--mute-audio',
      '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows',
      '--force-color-profile=srgb', '--enable-unsafe-swiftshader', `--window-size=${DESKTOP.width},${DESKTOP.height}`
    ];
    if (SOFTWARE_GL) args.push('--use-angle=swiftshader');
    args.push(...extra);
    args.push('about:blank');
    const child = spawn(CHROME, args, { stdio: 'ignore' });
    const browser = new Browser(child, profile, port);
    child.once('error', error => { browser.launchError = error; });
    const deadline = Date.now() + 30000;
    let version = null;
    while (!version && Date.now() < deadline) {
      if (browser.launchError) {
        fs.rmSync(profile, { recursive: true, force: true });
        throw new Error(`Chrome did not start (${CHROME}): ${browser.launchError.message}`);
      }
      try { version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); } catch { await sleep(100); }
    }
    if (!version) { await browser.close(); throw new Error('Chrome did not open its debugging port within 30 s'); }
    browser.version = version.Browser;
    browser.socket = new WebSocket(version.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      browser.socket.addEventListener('open', resolve, { once: true });
      browser.socket.addEventListener('error', () => reject(new Error('no connection to Chrome')), { once: true });
    });
    browser.socket.addEventListener('message', event => browser.receive(JSON.parse(event.data)));
    return browser;
  }

  constructor(child, profile, port) {
    this.child = child; this.profile = profile; this.port = port;
    this.nextId = 1; this.waiting = new Map(); this.sessions = new Map();
  }

  send(method, params = {}, sessionId) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.waiting.set(id, { resolve, reject, method });
      this.socket.send(JSON.stringify(sessionId ? { id, method, params, sessionId } : { id, method, params }));
    });
  }

  receive(message) {
    if (message.id) {
      const entry = this.waiting.get(message.id);
      this.waiting.delete(message.id);
      if (!entry) return;
      if (message.error) entry.reject(new Error(`${entry.method}: ${message.error.message}`)); else entry.resolve(message.result);
      return;
    }
    const page = this.sessions.get(message.sessionId);
    if (page) page.event(message.method, message.params);
  }

  async newPage(metrics, options = {}) {
    const { targetId } = await this.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await this.send('Target.attachToTarget', { targetId, flatten: true });
    const page = new Page(this, sessionId, targetId, options);
    this.sessions.set(sessionId, page);
    // A plain page is only driven, not watched: nothing of the check stands between the page and its workers.
    for (const domain of options.plain ? ['Page', 'Runtime'] : ['Page', 'Runtime', 'Network', 'Log']) await page.send(`${domain}.enable`);
    if (!options.plain) await page.send('Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });
    await page.send('Emulation.setDeviceMetricsOverride', metrics);
    await page.send('Emulation.setEmulatedMedia', { features: [LIGHT_SCHEME] });
    if (metrics.mobile) {
      await page.send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
      await page.send('Emulation.setUserAgentOverride', {
        userAgent: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36',
        platform: 'Android'
      });
    }
    if (options.blocked) await page.send('Network.setBlockedURLs', { urls: options.blocked });
    if (options.init) await page.send('Page.addScriptToEvaluateOnNewDocument', { source: options.init });
    return page;
  }

  async close() {
    try { if (this.socket && this.socket.readyState === 1) await Promise.race([this.send('Browser.close'), timeLimit(3000)]); } catch { /* closing anyway */ }
    await Promise.race([new Promise(resolve => this.child.once('exit', resolve)), timeLimit(5000)]);
    if (this.child.exitCode === null) this.child.kill();
    for (let attempt = 0; attempt < 20; attempt++) {
      try { fs.rmSync(this.profile, { recursive: true, force: true }); break; } catch { await sleep(250); }
    }
  }
}

class Page {
  constructor(browser, sessionId, targetId, options) {
    this.browser = browser; this.sessionId = sessionId; this.targetId = targetId;
    this.ownOrigin = options.ownOrigin || null; this.ownFile = options.ownFile || null;
    this.expected = options.expected || [];          // texts of problems this page is meant to cause
    this.problems = []; this.warnings = []; this.requests = [];
  }

  send(method, params = {}, sessionId = this.sessionId) { return this.browser.send(method, params, sessionId); }

  problem(text) {
    if (this.expected.some(part => text.includes(part))) return;
    this.problems.push(text);
  }

  requestAllowed(url) {
    if (/^(data|blob|about):/.test(url)) return true;
    let parsed;
    try { parsed = new URL(url); } catch { return false; }
    if (parsed.protocol === 'file:') return this.ownFile !== null && url.split('#')[0] === this.ownFile;
    if (this.ownOrigin && parsed.origin === this.ownOrigin) return true;
    return parsed.protocol === 'https:' && ALLOWED_HOSTS.has(parsed.hostname);
  }

  event(method, params) {
    if (method === 'Target.attachedToTarget') {              // a worker of the page: watch it too
      this.browser.sessions.set(params.sessionId, this);
      for (const domain of ['Runtime', 'Network']) this.send(`${domain}.enable`, {}, params.sessionId).catch(() => {});
      this.send('Runtime.runIfWaitingForDebugger', {}, params.sessionId).catch(() => {});
    } else if (method === 'Runtime.consoleAPICalled') {
      const text = params.args.map(arg => arg.value !== undefined ? String(arg.value) : arg.description || arg.type).join(' ');
      if (params.type === 'error' || params.type === 'assert') this.problem(`console.${params.type}: ${text}`);
      else if (params.type === 'warning') this.warnings.push(`console.warn: ${text}`);
    } else if (method === 'Runtime.exceptionThrown') {
      const details = params.exceptionDetails;
      this.problem(`uncaught exception: ${(details.exception && details.exception.description) || details.text}`);
    } else if (method === 'Log.entryAdded') {
      const entry = params.entry, text = `${entry.source} ${entry.level}: ${entry.text}${entry.url ? ` (${entry.url.slice(0, 120)})` : ''}`;
      if (entry.level === 'error') this.problem(text); else if (entry.level === 'warning') this.warnings.push(text);
    } else if (method === 'Network.requestWillBeSent') {
      const url = params.request.url;
      this.requests.push(url);
      if (!this.requestAllowed(url)) this.problem(`request to a host that is not allowed: ${url.slice(0, 160)}`);
    } else if (method === 'Network.webSocketCreated') {
      this.problem(`WebSocket opened: ${params.url}`);
    } else if (method === 'Network.loadingFailed' && !params.canceled) {
      this.problem(`request failed: ${params.errorText}${params.blockedReason ? ` (${params.blockedReason})` : ''}`);
    }
  }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true, userGesture: true });
    if (result.exceptionDetails) {
      const details = result.exceptionDetails;
      throw new Error(`in the page: ${(details.exception && (details.exception.description || details.exception.value)) || details.text}`);
    }
    return result.result.value;
  }

  async waitFor(expression, what, timeout = 15000) {
    const deadline = Date.now() + timeout;
    for (;;) {
      let value = false;
      try { value = await this.evaluate(expression); } catch { value = false; }
      if (value) return value;
      if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`);
      await sleep(40);
    }
  }

  // Opens a URL and waits for window.__dallasMap.ready; returns milliseconds from navigation to ready.
  async open(url, { expectFailure = false } = {}) {
    const started = Date.now();
    await this.send('Page.navigate', { url });
    await this.waitFor('typeof window.__dallasMap === "object" && window.__dallasMap !== null', 'window.__dallasMap', 60000);
    const outcome = await Promise.race([
      this.evaluate('window.__dallasMap.ready.then(() => "ready", error => "failed: " + (error && error.message))'),
      timeLimit(READY_TIMEOUT_MS).then(() => 'timeout')
    ]);
    const elapsed = Date.now() - started;
    if (outcome === 'timeout') throw new Error(`the page was not ready within ${READY_TIMEOUT_MS / 1000} s`);
    if (!expectFailure && outcome !== 'ready') throw new Error(`the map did not start (${outcome}); problems: ${this.problems.join(' | ') || 'none'}`);
    if (expectFailure && outcome === 'ready') throw new Error('the map started although its library was blocked');
    await this.evaluate('document.fonts.ready.then(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))');
    return elapsed;
  }

  async screenshot(name) {
    const { data } = await this.send('Page.captureScreenshot', { format: 'png' });
    const buffer = Buffer.from(data, 'base64');
    fs.writeFileSync(path.join(SHOTS_DIR, name), buffer);
    return buffer;
  }

  idle() { return this.evaluate('new Promise(resolve => { const map = window.__dallasMap.map; map.once("idle", () => resolve(true)); map.triggerRepaint(); })'); }
  async jump(lon, lat, zoom) {
    await this.evaluate(`void window.__dallasMap.map.jumpTo({ center: [${lon}, ${lat}], zoom: ${zoom} })`);
    await this.idle();
  }
  // Where a longitude and latitude are on the page, in CSS pixels.
  at(lon, lat) {
    return this.evaluate(`(() => { const map = window.__dallasMap.map, p = map.project([${lon}, ${lat}]), box = map.getContainer().getBoundingClientRect(); return { x: box.left + p.x, y: box.top + p.y }; })()`);
  }
  pick(lon, lat, radius) { return this.evaluate(`window.__dallasMap.pick(${lon}, ${lat}${radius ? `, ${radius}` : ''})`); }
  mouseMove(x, y) { return this.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'none', pointerType: 'mouse' }); }
  async tap(x, y) {
    await this.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y, id: 1 }] });
    await this.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  }
  async key(key, code, keyCode) {
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', key, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode });
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode });
  }
  tooltip() {
    return this.evaluate(`(() => { const tip = document.getElementById('tooltip'); if (tip.hidden) return null;
      const box = tip.getBoundingClientRect(), wrap = document.getElementById('map-wrap').getBoundingClientRect();
      return { lines: [...tip.children].map(child => child.textContent), inside: box.left >= wrap.left && box.right <= wrap.right && box.top >= wrap.top && box.bottom <= wrap.bottom,
        shown: window.__dallasMap.shown && { lines: window.__dallasMap.shown.lines, seconds: window.__dallasMap.shown.seconds, fraction: window.__dallasMap.shown.fraction, edge: window.__dallasMap.shown.edge } }; })()`);
  }

  // Reports what went wrong on this page (console errors, exceptions, requests) as one check.
  finish(label) {
    check(`${label}: no console error, uncaught exception, failed request or request to another host`, this.problems.length === 0,
      this.problems.length ? this.problems.slice(0, 6).join(' | ') : `${this.requests.length} requests, hosts: ${this.hosts().join(', ')}`);
    for (const warning of [...new Set(this.warnings)].slice(0, 8)) console.log(`         note, ${warning.slice(0, 220)}`);
    return this.close();
  }

  close() { return this.send('Target.closeTarget', { targetId: this.targetId }, null).catch(() => {}); }

  hosts() {
    const names = new Set();
    for (const url of this.requests) {
      if (/^(data|blob|about):/.test(url)) continue;
      try { const parsed = new URL(url); names.add(parsed.protocol === 'file:' ? 'the page file' : parsed.host); } catch { names.add(url.slice(0, 40)); }
    }
    return [...names].sort();
  }
}

// ---------------------------------------------------------------------------- helpers that run in the page
// Independent of the page's own geometry code: lengths and times straight from the decoded arrays.
const IN_PAGE = `(() => {
  const api = window.__dallasMap, N = api.data.network, R = api.data.reach;
  const meters = e => { let total = 0; for (let v = N.first[e] + 1; v < N.first[e + 1]; v++) {
    const lat = (N.lat0 + (N.Y[v] + N.Y[v - 1]) / 2) / N.perDegree;
    total += Math.hypot((N.X[v] - N.X[v - 1]) / N.perDegree * Math.cos(lat * Math.PI / 180) * 111320, (N.Y[v] - N.Y[v - 1]) / N.perDegree * 110540); } return total; };
  const piece = (name, k) => { const s = R.sets[name]; return { k, edge: s.edge[k], f0: s.f[2 * k] / R.fractionSteps, f1: s.f[2 * k + 1] / R.fractionSteps, t0: s.t[2 * k], t1: s.t[2 * k + 1] }; };
  const alone = (s, k) => !(k > 0 && s.edge[k - 1] === s.edge[k]) && !(k + 1 < s.n && s.edge[k + 1] === s.edge[k]);
  const straightLocal = e => N.cls[e] === 5 && (N.flags[e] & 4) && (N.flags[e] & 3) !== 3 && N.first[e + 1] - N.first[e] === 2;
  window.__check = {
    meters, piece,
    // Seconds at a fraction of a piece by linear interpolation of its stored end times.
    seconds(name, k, fraction) { const p = piece(name, k); return (p.t0 + (fraction - p.f0) / (p.f1 - p.f0) * (p.t1 - p.t0)) / R.timeScale; },
    pieceAt(name, edge, fraction) { const s = R.sets[name]; for (let k = 0; k < s.n; k++) { if (s.edge[k] === edge && fraction * R.fractionSteps >= s.f[2 * k] - 1 && fraction * R.fractionSteps <= s.f[2 * k + 1] + 1) return k; } return -1; },
    // A straight local block inside the city that the budget cuts near its middle: reached from its first vertex only.
    partialBlock(budget) { const s = R.sets.open; for (let k = 0; k < s.n; k++) { const e = s.edge[k];
      if (!alone(s, k) || !straightLocal(e) || s.f[2 * k] !== 0 || s.t[2 * k + 1] !== budget) continue;
      const f1 = s.f[2 * k + 1] / R.fractionSteps, length = meters(e);
      if (f1 > 0.35 && f1 < 0.65 && length > 150 && length < 400) return Object.assign(piece('open', k), { meters: length }); } return null; },
    // A straight local block that is reached whole and where the time crosses a band limit near the middle.
    bandBlock(limit) { const s = R.sets.open; for (let k = 0; k < s.n; k++) { const e = s.edge[k], t0 = s.t[2 * k], t1 = s.t[2 * k + 1];
      if (!alone(s, k) || !straightLocal(e) || s.f[2 * k] !== 0 || s.f[2 * k + 1] !== R.fractionSteps || !(t0 < limit && limit < t1)) continue;
      const cut = (limit - t0) / (t1 - t0), length = meters(e);
      if (cut > 0.35 && cut < 0.65 && length > 150 && length < 400) return Object.assign(piece('open', k), { meters: length, cut }); } return null; },
    // A straight local block in the city with a piece of the set whose time crosses the limit (hundredths of a second) near its middle.
    crossing(name, limit) { const s = R.sets[name]; for (let k = 0; k < s.n; k++) { const e = s.edge[k], t0 = s.t[2 * k], t1 = s.t[2 * k + 1];
      if (!straightLocal(e) || t0 === R.notReached || t1 === R.notReached || !((t0 < limit && limit < t1) || (t1 < limit && limit < t0))) continue;
      const p = piece(name, k), length = meters(e), cut = p.f0 + (limit - t0) / (t1 - t0) * (p.f1 - p.f0);
      if (cut > 0.3 && cut < 0.7 && length > 150 && length < 400 && (p.f1 - p.f0) * length > 100) return Object.assign(p, { meters: length, cut }); } return null; },
    // An in-city stretch that no station reaches, on a road that is open in the model.
    neverReached() { const s = R.sets.stations; for (let k = 0; k < s.n; k++) { const e = s.edge[k];
      if (s.t[2 * k] === R.notReached && (N.flags[e] & 3) !== 3 && (s.f[2 * k + 1] - s.f[2 * k]) / R.fractionSteps * meters(e) > 60) return piece('stations', k); } return null; },
    closedInModel() { const s = R.sets.stations; for (let k = 0; k < s.n; k++) { if ((N.flags[s.edge[k]] & 3) === 3 && s.t[2 * k] === R.notReached) return piece('stations', k); } return null; },
    lostPiece() { const s = R.sets.lost; let best = -1, longest = 0; for (let k = 0; k < s.n; k++) { const length = (s.f[2 * k + 1] - s.f[2 * k]) / R.fractionSteps * meters(s.edge[k]); if (N.cls[s.edge[k]] === 5 && length > longest) { longest = length; best = k; } } return best < 0 ? null : piece('lost', best); },
    // The map colors of the tone in use, under the names the pixel checks below use for them.
    tokens() { const style = getComputedStyle(document.documentElement), out = {}, renamed = { '--blue': '--within', '--orange': '--beyond', '--critical': '--closed', '--road': '--net-minor', '--road-major': '--net', '--road-outside': '--net-minor-outside', '--road-major-outside': '--net-outside' };
      for (const name of ['--band-1', '--band-2', '--band-3', '--band-4', '--blue', '--orange', '--critical', '--reached', '--road', '--road-major', '--road-outside', '--road-major-outside', '--map', '--lost', '--trip-open', '--trip-closed', '--within']) out[name] = style.getPropertyValue(renamed[name] || name).trim(); return out; },
    panelText() { const section = document.getElementById('panel-' + api.view); return section ? section.innerText : ''; },
    // Elements of the panel that reach past the viewport sideways or past the map-key inset they stand in, and the smallest text on the page.
    layout() { const wide = [], width = document.documentElement.clientWidth; let smallest = 99, smallestIn = '';
      for (const el of document.querySelectorAll('body *')) { if (el.closest('.sr-only, script, noscript, [hidden]') || !el.getClientRects().length) continue;
        const box = el.getBoundingClientRect();
        if (el.closest('#panel') && (box.right > width + 0.5 || box.left < -0.5)) wide.push(el.tagName.toLowerCase() + (el.className ? '.' + String(el.className).split(' ')[0] : '') + ' ' + Math.round(box.left) + '..' + Math.round(box.right));
        const own = [...el.childNodes].some(node => node.nodeType === 3 && node.textContent.trim());
        if (own && getComputedStyle(el).visibility !== 'hidden') { const size = parseFloat(getComputedStyle(el).fontSize); if (size < smallest) { smallest = size; smallestIn = el.tagName.toLowerCase() + '.' + String(el.className).split(' ')[0] + ' "' + el.textContent.trim().slice(0, 24) + '"'; } } }
      for (const key of document.querySelectorAll('.mapkey')) { const edge = key.getBoundingClientRect().right + 0.5;
        for (const el of key.querySelectorAll('*')) if (el.getClientRects().length && el.getBoundingClientRect().right > edge) wide.push('past the map key: ' + el.tagName.toLowerCase() + ' "' + el.textContent.trim().slice(0, 16) + '" by ' + (el.getBoundingClientRect().right - edge + 0.5).toFixed(1) + ' px'); }
      const panel = document.getElementById('panel');
      return { wide, smallest, smallestIn, pageScroll: document.documentElement.scrollWidth - width, bodyScroll: document.body.scrollWidth - width, panelScroll: panel.scrollWidth - panel.clientWidth, vertical: document.documentElement.scrollHeight - document.documentElement.clientHeight }; },
    // Meters of line in a map source per value of one property, measured on the coordinates handed to the map. With a
    // time limit, only the lines that the layers of that kind show at it (their filter's rule, written again here).
    drawnMeters(prefix, key, kind, limit) { const sums = {}, sources = api.map.getStyle().sources;
      const shown = { within: p => p.t <= limit, beyond: p => p.t > limit, reached: p => p.lost === 0 && p.t <= limit, lost: p => p.lost === 1 && p.from <= limit && p.until > limit }[kind] || (() => true);
      for (const feature of Object.keys(sources).filter(name => name.startsWith(prefix + '-')).flatMap(name => sources[name].data.features)) { if (feature.geometry.type !== 'MultiLineString' || !feature.properties || feature.properties.kind || !shown(feature.properties)) continue; let total = 0;
        for (const line of feature.geometry.coordinates) for (let i = 1; i < line.length; i++) { const lat = (line[i][1] + line[i - 1][1]) / 2;
          total += Math.hypot((line[i][0] - line[i - 1][0]) * Math.cos(lat * Math.PI / 180) * 111320, (line[i][1] - line[i - 1][1]) * 110540); }
        const group = key ? feature.properties[key] : 'all'; sums[group] = (sums[group] || 0) + total; }
      return sums; },
    labels() { return [...document.querySelectorAll('.map-label:not(.off)')].map(el => { const box = el.getBoundingClientRect(); return { text: el.textContent, x1: box.left, y1: box.top, x2: box.right, y2: box.bottom }; }); },
    renderer() { const canvas = api.map.getCanvas(), gl = canvas.getContext('webgl2') || canvas.getContext('webgl'); if (!gl) return 'unknown'; const info = gl.getExtension('WEBGL_debug_renderer_info'); return String(info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER)); }
  };
  return true;
})()`;

// m:ss rounded half to even, written again here so the page's own formatter is checked against it.
// tooltipTime adds the page's rule for limits where a view's colors change: a time past one never reads as the limit.
function minutesSeconds(seconds) {
  let whole = Math.round(seconds);
  if (Math.abs(seconds - Math.trunc(seconds)) === 0.5 && whole % 2) whole -= 1;
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

function tooltipTime(seconds, limits) {
  const shown = minutesSeconds(seconds);
  for (const limit of limits) if (seconds > limit && shown === minutesSeconds(limit)) return minutesSeconds(limit + 1);
  return shown;
}
const bandLimits = meta => meta.scenarios.cityhall.cumulative.slice(0, -1).map(c => c.seconds);

function assembleMeta(records) {
  const meta = {};
  for (const { name, value } of records.slice(1)) {
    const keys = name.split('.');
    let node = meta;
    for (const key of keys.slice(0, -1)) node = node[key] ??= {};
    node[keys.at(-1)] = value;
  }
  return meta;
}

function overlaps(labels) {
  const pairs = [];
  for (let i = 0; i < labels.length; i++) for (let j = i + 1; j < labels.length; j++) {
    const a = labels[i], b = labels[j];
    if (a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1) pairs.push(`${a.text} / ${b.text}`);
  }
  return pairs;
}

// The strings each view's panel must show, all taken from meta.json.
function panelStrings(meta, view) {
  const number = value => value.shown.split(' ')[0];
  if (view === 'drive-time') {
    const C = meta.scenarios.cityhall;
    return [...C.cumulative.map(c => c.shown), C.total.shown_long, C.outside_city.shown_long, C.start.snap.shown, C.place.name];
  }
  if (view === 'fire-stations') {
    const S = meta.scenarios.stations;
    return [S.share.shown, S.within.shown, S.beyond.shown, S.total.shown, `(${S.station_count})`, `all ${S.station_count} City`, S.freeway_beyond.shown,
      S.closed_express_lanes.shown, S.closed_express_lanes.shown_long, ...S.bars.map(number), ...S.bars.map(bar => bar.label)];
  }
  const B = meta.scenarios.closure;
  return [B.lost.shown_long, B.lost.change_shown, B.lost.change_percent_shown, `${number(B.reach_open)} → ${B.reach_closed.shown}`, B.lost_south_of_river.shown,
    B.trip.added.shown, `${B.trip.open.time.shown} → ${B.trip.closed.time.shown}`, `${number(B.trip.open.length)} → ${B.trip.closed.length.shown}`,
    B.return_trip.added.shown, `${B.return_trip.open.time.shown} → ${B.return_trip.closed.time.shown}`, B.end.name,
    `${B.closed_edge_ids.length} OpenStreetMap segments`, B.compute.rebuild_edges_shown, B.compute.rebuild_shown, B.compute.figure_rebuild_shown];
}

// The time limit of each view: the slider's start, the numbers beside it, the road drawn at several limits against the
// curves in meta.json, the layers' filters, the legend, the colors on the map, and the slider by key, pointer and button.
async function checkTimeLimit(page, meta, tokens) {
  console.log('  time limit');
  const C = meta.scenarios.cityhall, S = meta.scenarios.stations, B = meta.scenarios.closure, step = C.curve.step_seconds;
  const read = view => page.evaluate(`(() => { const block = document.getElementById("limit-${view}"), input = document.getElementById("limit-range-${view}"); return { value: Number(input.value), min: Number(input.min), max: Number(input.max), step: Number(input.step),
    text: block.querySelector(".limit-read").innerText, said: input.getAttribute("aria-valuetext"), back: getComputedStyle(block.querySelector("[data-limit-reset]")).visibility, legend: [...new Set([...document.querySelectorAll('#panel-${view} [data-limit-of="${view}"]')].map(el => el.textContent))].join(),
    marker: block.querySelector(".marker").getBoundingClientRect().left, plot: (({ left, width }) => ({ left, width }))(block.querySelector(".curve").getBoundingClientRect()) }; })()`);
  const filters = view => page.evaluate(`JSON.stringify(window.__dallasMap.map.getStyle().layers.filter(layer => layer.id.startsWith("${{ 'drive-time': 'dt-', 'fire-stations': 'fs-', 'bridge-closure': 'bc-' }[view]}") && layer.filter).map(layer => layer.filter))`);
  const strings = {
    'drive-time': k => [C.curve.shown[k]],
    'fire-stations': k => [S.curve.share_shown[k], S.curve.shown[k], S.curve.beyond_shown[k]],
    'bridge-closure': k => [B.curve.lost_shown[k], `${B.curve.open.shown[k].split(' ')[0]} → ${B.curve.closed.shown[k]}`]
  };
  const starts = { 'drive-time': C.budget_seconds, 'fire-stations': S.threshold_seconds, 'bridge-closure': B.budget_seconds };
  for (const view of VIEWS) {
    await switchView(page, view);
    const first = await read(view);
    check(`${view}: the time limit starts at the finding's value, in steps of ${step} s up to ${S.budget_seconds} s`, first.value === starts[view] && first.min === 0 && first.max === 480 && first.step === step && first.back === 'hidden', `${first.value} s; ${first.text}`);
    const wrong = [];
    for (const seconds of [step, 60, 150, 240, 285, 420, 480]) {
      await page.evaluate(`window.__dallasMap.setLimit(${seconds})`);
      const now = await read(view), k = seconds / step, time = minutesSeconds(seconds), text = plain(now.text);
      const legend = seconds % 60 || seconds === 60 ? time : String(seconds / 60);
      const at = now.plot.left + now.plot.width * seconds / 480;
      if (now.value !== seconds || !text.includes(time) || !strings[view](k).every(expected => text.includes(plain(expected))) || !now.said.startsWith(time + ', ')
        || now.legend !== legend || Math.abs(now.marker - at) > 1.5 || (now.back === 'hidden') !== (seconds === starts[view]) || !(await filters(view)).includes(String(seconds))) wrong.push(`${time}: ${text} | legend ${now.legend} | ${now.said}`);
    }
    check(`${view}: at seven limits the slider, the sentence, the legend, the marker and the layers' filters agree with meta.json`, wrong.length === 0, wrong.join('; '));
    await page.evaluate(`window.__dallasMap.setLimit(${starts[view]})`);
  }
  // The road the map draws at a limit adds up to the curve (the lines are simplified: about 0.25% shorter).
  const compare = [];
  for (const seconds of [120, 210, 240, 330, 480]) {
    const k = seconds / step, drawn = await page.evaluate(`[["dt", "within"], ["fs", "within"], ["fs", "beyond"], ["bc", "reached"], ["bc", "lost"]].map(([prefix, kind]) => window.__check.drawnMeters(prefix, "", kind, ${seconds}).all || 0)`);
    const expected = [C.curve.meters[k], S.curve.meters[k], S.total.meters - S.curve.meters[k] - S.closed_express_lanes.meters, B.curve.closed.meters[k], B.curve.open.meters[k] - B.curve.closed.meters[k]];
    drawn.forEach((meters, i) => compare.push({ what: ['reach', 'near a station', 'beyond', 'reach with the bridges closed', 'lost'][i] + ' at ' + minutesSeconds(seconds), ratio: meters / expected[i], miles: expected[i] / 1609.344 }));
  }
  // Short parts at the cuts are left out, so small totals may miss a little more.
  const off = compare.filter(c => c.ratio > 1.002 || c.ratio < (c.miles < 60 ? 0.985 : 0.992));
  check('the road drawn at 2:00, 3:30, 4:00, 5:30 and 8:00 adds up to the curves in all three views', off.length === 0,
    off.length ? off.map(c => `${c.what} ${(c.ratio * 100).toFixed(2)}%`).join('; ') : `${compare.length} totals, ${(Math.min(...compare.map(c => c.ratio)) * 100).toFixed(2)}% to ${(Math.max(...compare.map(c => c.ratio)) * 100).toFixed(2)}% of meta.json`);

  const features = await page.evaluate('Object.fromEntries(Object.entries(window.__dallasMap.map.getStyle().sources).filter(([name, source]) => /^(dt|fs|bc)-(local|major)$/.test(name)).map(([name, source]) => [name, source.data.features.length]))');
  check('no source of a view holds more than 500 features', Math.max(...Object.values(features)) <= 500, JSON.stringify(features));

  // On the map: with the limit at 4:00 a block that is crossed at 4:00 is colored up to the cut and bare past it.
  await switchView(page, 'drive-time');
  const block = await page.evaluate(`window.__check.bandBlock(${C.cumulative[1].seconds * 100})`), point = fraction => page.evaluate(`window.__dallasMap.edgePoint(${block.edge}, ${fraction})`);
  const middle = await point(block.cut), before = await point(block.cut - 10 / block.meters), after = await point(block.cut + 14 / block.meters);
  await page.evaluate(`window.__dallasMap.setLimit(${C.cumulative[1].seconds})`);
  await page.jump(middle[0], middle[1], 17);
  const image = decodePng(await page.screenshot('desktop-time-limit.png')), a = await page.at(before[0], before[1]), b = await page.at(after[0], after[1]);
  const bands = ['--band-1', '--band-2', '--band-3', '--band-4'].map(name => hexColor(tokens[name]));
  check('at a limit of 4:00 a block crossed at 4:00 is colored up to the cut and bare past it', colorGap(pixel(image, a.x, a.y), bands[1]) <= 8 && bands.every(color => colorGap(pixel(image, b.x, b.y), color) > 40), `${rgb(pixel(image, a.x, a.y))} then ${rgb(pixel(image, b.x, b.y))}`);
  const past = await page.pick(after[0], after[1], 3);
  check('road past the limit still reads its time', !!past && past.edge === block.edge && /^4:\d\d from City Hall$/.test(past.time), past ? past.time : 'no record');
  await page.evaluate('document.getElementById("reset-view").click()');
  await page.waitFor('!window.__dallasMap.map.isMoving()', 'the reset view', 8000);

  // The slider by keyboard, the graph by pointer, and the way back.
  await page.evaluate('document.getElementById("limit-range-drive-time").focus()');
  await page.key('ArrowLeft', 'ArrowLeft', 37);
  await page.waitFor(`window.__dallasMap.limit === ${C.cumulative[1].seconds - step}`, 'the arrow key to move the limit');
  const keyed = await read('drive-time');
  check('an arrow key moves the limit by one step', keyed.text.includes(minutesSeconds(C.cumulative[1].seconds - step)) && keyed.back === 'visible', keyed.text);
  await page.evaluate('document.getElementById("limit-drive-time").scrollIntoView({ block: "center" })');
  const plot = await page.evaluate('(() => { const box = document.querySelector("#limit-drive-time .curve").getBoundingClientRect(); return { x: box.left, y: box.top + box.height / 3, width: box.width }; })()');
  await page.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: plot.x + plot.width * 0.75, y: plot.y, button: 'left', clickCount: 1 });
  await page.waitFor('window.__dallasMap.limit === 360', 'a press on the graph to set the limit');
  await page.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: plot.x + plot.width * 0.5, y: plot.y, button: 'left', buttons: 1 });
  await page.waitFor('window.__dallasMap.limit === 240', 'a drag on the graph to move the limit');
  await page.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: plot.x + plot.width * 0.5, y: plot.y, button: 'left', clickCount: 1 });
  check('pressing and dragging on the graph set the limit', true, '6:00, then 4:00');
  await page.evaluate('document.querySelector(\'[data-limit-reset="drive-time"]\').click()');
  await page.waitFor(`window.__dallasMap.limit === ${C.budget_seconds}`, 'the button to restore the limit');
  const restored = await read('drive-time');
  check('"Back to 8:00" restores the finding\'s limit', restored.text.includes(C.total.shown.replace(' ', '\u00a0')) || plain(restored.text).includes(plain(C.total.shown)), restored.text);
  await page.evaluate('document.activeElement.blur(); document.getElementById("panel").scrollTop = 0');
  await page.idle();
}

async function checkPanel(page, meta, view, label) {
  const text = plain(await page.evaluate('window.__check.panelText()'));
  const missing = panelStrings(meta, view).filter(expected => !text.includes(plain(expected)));
  check(`${label}: the panel shows every number of the view as meta.json gives it`, missing.length === 0,
    missing.length ? `missing ${missing.map(m => JSON.stringify(m)).join(', ')}` : `${panelStrings(meta, view).length} strings`);
}

async function switchView(page, view) {
  const ms = await page.evaluate(`(async () => { const t = performance.now(); await window.__dallasMap.setView(${JSON.stringify(view)}); return Math.round(performance.now() - t); })()`);
  await page.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
  return ms;
}

function say(label, record) {
  console.log(`         ${label}:`);
  if (!record) { console.log('           (no road within reach of the pointer: no tooltip)'); return; }
  for (const line of record.lines) console.log(`           ${line}`);
}

// At the lowest zoom the whole extract is in view, however far the map is dragged, and the pan limits hold it.
async function checkLowestZoom(page, label) {
  const low = await page.evaluate(`(async () => { const m = window.__dallasMap.map, n = window.__dallasMap.data.meta.bounds.network;
    const settle = () => new Promise(resolve => { m.once("idle", resolve); m.triggerRepaint(); });
    const inView = () => { const b = m.getBounds().toArray().flat(); return b[0] <= n[0] && b[1] <= n[1] && b[2] >= n[2] && b[3] >= n[3]; };
    m.jumpTo({ zoom: 0 }); await settle();
    const views = [inView()];
    for (const drag of [[9000, 9000], [-18000, -18000], [18000, 0], [-18000, 18000]]) { m.panBy(drag, { animate: false }); await settle(); views.push(inView()); }
    const limit = m.getMaxBounds().toArray().flat();
    return { zoom: m.getZoom(), lowest: m.getMinZoom(), size: m.getContainer().clientWidth + "x" + m.getContainer().clientHeight, views,
      inLimit: limit[0] <= n[0] && limit[1] <= n[1] && limit[2] >= n[2] && limit[3] >= n[3] }; })()`);
  check(`${label}: at the lowest zoom the whole extract stays in view however far the map is dragged`, low.views.every(Boolean) && low.inLimit && Math.abs(low.zoom - low.lowest) < 1e-6,
    `${low.size} px map, lowest zoom ${low.lowest.toFixed(2)}`);
}

// Scrolls the panel from top to bottom and saves one screenshot per step.
async function panelShots(page, prefix) {
  const steps = await page.evaluate('(() => { const p = document.getElementById("panel"); return Math.max(1, Math.ceil((p.scrollHeight - 2) / p.clientHeight)); })()');
  for (let i = 1; i < Math.min(steps, 5); i++) {
    await page.evaluate(`(() => { const p = document.getElementById("panel"); p.scrollTop = Math.min(p.scrollHeight - p.clientHeight, ${i} * (p.clientHeight - 40)); })()`);
    await page.screenshot(`${prefix}-panel-${i + 1}.png`);
  }
  await page.evaluate('document.getElementById("panel").scrollTop = 0');
}

// ---------------------------------------------------------------------------- the checks
// Load and switch times, taken from pages that the check only drives: no network log and no attached workers,
// which slow a page down. The first load of a browser also starts its WebGL backend.
async function timingChecks(browser, size, label, loads) {
  const ownFile = pathToFileURL(SINGLE_FILE).href, runs = [];
  for (let i = 0; i < loads; i++) {
    const page = await browser.newPage(size, { ownFile, plain: true });
    const toReady = await page.open(ownFile);
    const steps = await page.evaluate('window.__dallasMap.timings.steps'), first = {}, again = {};
    for (const view of VIEWS.slice(1)) first[view] = await switchView(page, view);
    for (const view of VIEWS) again[view] = await switchView(page, view);
    runs.push({ toReady, steps, first, again });
    await page.close();
  }
  const range = values => { const sorted = [...values].sort((a, b) => a - b); return sorted[0] === sorted.at(-1) ? `${sorted[0]} ms` : `${sorted[0]} to ${sorted.at(-1)} ms`; };
  timings.push(`${label}, navigation to a drawn map: ${range(runs.map(run => run.toReady))} over ${loads} loads (${runs.map(run => run.toReady).join(', ')})`);
  timings.push(`${label}, steps of the fastest load on the page's clock, ms: ${Object.entries(runs.reduce((a, b) => a.toReady <= b.toReady ? a : b).steps).map(([step, ms]) => `${step} ${ms}`).join(', ')}`);
  for (const view of VIEWS.slice(1)) timings.push(`${label}, first switch to ${view}: ${range(runs.map(run => run.first[view]))}`);
  timings.push(`${label}, switch to a view drawn before: ${range(runs.flatMap(run => Object.values(run.again)))}`);
  const slowestLoad = Math.max(...runs.map(run => run.toReady)), slowestSwitch = Math.max(...runs.flatMap(run => [...Object.values(run.first), ...Object.values(run.again)]));
  check(`${label}: every load draws the map within 10 s and every view switch finishes within 5 s`, slowestLoad < 10000 && slowestSwitch < 5000, `slowest load ${slowestLoad} ms, slowest switch ${slowestSwitch} ms`);
}

// The author's credit as a visitor sees it: under the title, and with the reuse terms at the end of the panel.
const AUTHOR_SHOWN = `(() => { const byline = document.querySelector('header .byline'), reuse = document.getElementById('reuse');
  return { byline: byline.textContent === 'By Esad Kopru' && byline.checkVisibility(), reuse: !!reuse && reuse.checkVisibility(), text: reuse ? reuse.innerText : '', links: reuse ? [...reuse.querySelectorAll('a:not([target])')].map(a => a.getAttribute('href')) : [] }; })()`;

async function desktopChecks(browser, meta, source) {
  section(`Single file at ${DESKTOP.width}x${DESKTOP.height}`);
  const ownFile = pathToFileURL(SINGLE_FILE).href;
  // The OpenFreeMap host is blocked: the page must fall back to its own base map without an error.
  const page = await browser.newPage(DESKTOP, { ownFile, blocked: [OPENFREEMAP], expected: ['ERR_BLOCKED_BY_CLIENT', '(inspector)'] });
  const toReady = await page.open(ownFile);
  await page.evaluate(IN_PAGE);
  const fallback = await page.evaluate('(() => { const a = window.__dallasMap, root = document.documentElement.dataset; return { mode: a.basemapMode, basemap: a.basemap, theme: a.theme, roads: root.roads, places: document.querySelectorAll(".map-label.place:not(.off), .map-label.water:not(.off)").length, grayRoads: a.map.getStyle().sources["roads-local"].data.features.length, own: [...document.querySelectorAll("#panel-drive-time .own-roads")].every(el => el.getClientRects().length > 0), note: [...document.querySelectorAll("#panel-drive-time .basemap-roads")].every(el => el.getClientRects().length === 0) }; })()');
  check('with the OpenFreeMap host blocked the page draws its own base map: gray roads, place names and the "Other roads" legend row',
    fallback.mode === 'canvas' && fallback.basemap === 'light' && fallback.roads === 'own' && fallback.places >= 3 && fallback.grayRoads > 0 && fallback.own && fallback.note, JSON.stringify(fallback));
  check('the missing basemap is reported with one warning and no error', page.warnings.filter(text => text.includes('console.warn')).length === 1 && page.problems.length === 0, page.warnings.concat(page.problems).join(' | ').slice(0, 200));
  const renderer = await page.evaluate('window.__check.renderer()');
  console.log(`  WebGL renderer: ${renderer}`);
  check('the page reaches ready', true, `${toReady} ms after navigation while watched (see Timings for unwatched loads)`);

  // Document rules
  check('the title is "Dallas Drive-Time Map"', await page.evaluate('document.title') === 'Dallas Drive-Time Map');
  check('a short description follows the title', /<title>Dallas Drive-Time Map<\/title>\n<meta name="description" content="[^"]{60,170}">/.test(source));
  check('the viewport meta has no viewport-fit', /<meta name="viewport" content="width=device-width, initial-scale=1">/.test(source) && !source.includes('viewport-fit'));
  check('no 100vh in the page', !/\b100[sld]?vh\b/.test(source));
  const api = await page.evaluate('(() => { const a = window.__dallasMap; return { map: !!a.map && typeof a.map.getZoom === "function", ready: a.ready instanceof Promise, setView: typeof a.setView, pick: typeof a.pick, data: Object.keys(a.data).sort().join(",") }; })()');
  check('window.__dallasMap has map, ready, setView, pick and data', api.map && api.ready && api.setView === 'function' && api.pick === 'function' && api.data === 'context,meta,network,reach', JSON.stringify(api));
  check('fonts from Google Fonts are in use', await page.evaluate('document.fonts.check(\'600 16px "Barlow Semi Condensed"\') && document.fonts.check(\'400 15px "Public Sans"\') && [...document.fonts].filter(f => f.status === "loaded").length >= 2'));
  const counts = await page.evaluate('(() => { const a = window.__dallasMap, style = a.map.getStyle(); return { edges: a.data.network.E, vertices: a.data.network.V, pieces: Object.fromEntries(Object.entries(a.data.reach.sets).map(([k, s]) => [k, s.n])), features: Object.fromEntries(Object.entries(style.sources).filter(([k, s]) => s.type === "geojson").map(([k, s]) => [k, s.data.features.length])), symbols: style.layers.filter(l => l.type === "symbol").length, glyphs: style.glyphs || null, sprite: style.sprite || null, sources: Object.entries(style.sources).filter(([k, s]) => s.type !== "geojson" || typeof s.data === "string").map(([k]) => k).sort().join(",") }; })()');
  check('all edges and pieces are decoded', counts.edges === meta.counts.edges && counts.vertices === meta.counts.vertices && Object.keys(meta.counts.pieces).every(k => counts.pieces[k] === meta.counts.pieces[k]),
    `${counts.edges} edges, ${counts.vertices} vertices, pieces ${JSON.stringify(counts.pieces)}`);
  const most = Math.max(...Object.values(counts.features));
  check('the map sources hold one feature per time step and road tier, not one per edge', most <= 128, `features per source: ${JSON.stringify(counts.features)}`);
  check('without the tile basemap the style has no sprite, glyphs or text layer, and its only remote sources are the two imagery services', counts.sources === 'usgs-imagery,usgs-naip' && !counts.glyphs && !counts.sprite && counts.symbols === 0, counts.sources);
  const controls = await page.evaluate('(() => { const q = s => document.querySelector(s); return { zoomIn: !!q(".maplibregl-ctrl-zoom-in"), zoomOut: !!q(".maplibregl-ctrl-zoom-out"), compass: !!q(".maplibregl-ctrl-compass"), scale: q(".maplibregl-ctrl-scale") ? q(".maplibregl-ctrl-scale").textContent : "", reset: q("#reset-view") ? q("#reset-view").textContent : "", attribution: q(".maplibregl-ctrl-attrib") ? q(".maplibregl-ctrl-attrib").textContent.trim() : "", links: [...document.querySelectorAll(".maplibregl-ctrl-attrib a")].map(a => a.getAttribute("href")).join(" "), tabindex: window.__dallasMap.map.getCanvas().tabIndex, maxZoom: window.__dallasMap.map.getMaxZoom() }; })()');
  check('zoom buttons without a compass, an imperial scale, "Reset view" and the attribution are on the map',
    controls.zoomIn && controls.zoomOut && !controls.compass && /\b(mi|ft)$/.test(controls.scale) && controls.reset === 'Reset view' && controls.attribution === `${meta.credits.notice} | Road data ${meta.credits.map}` && controls.links === `${meta.credits.terms} ${meta.credits.links[0].href}`,
    `scale "${controls.scale}", attribution "${controls.attribution}"`);
  check('the map canvas takes keyboard focus and the highest zoom is 17', controls.tabindex === 0 && controls.maxZoom === 17);
  const credits = await page.evaluate('(() => { const c = document.getElementById("credits"); return { text: c.innerText, links: [...c.querySelectorAll("a")].map(a => [a.getAttribute("href"), a.getAttribute("target")]), method: document.getElementById("method").textContent }; })()');
  const author = await page.evaluate(AUTHOR_SHOWN);
  check('the author is named under the title and in the panel, with the license, the terms and no blank target', author.byline && author.reuse
    && author.links.join(' ') === `https://creativecommons.org/licenses/by/4.0/ ${meta.credits.terms}` && author.text.startsWith(`${meta.credits.notice}. You may reuse`) && author.text.includes(`credit ${meta.credits.author}, link to this page`), JSON.stringify(author));
  check('the licensing statement and its two plain links are in the panel', plain(credits.text).includes(plain(meta.credits.statement)) && meta.credits.links.every(link => credits.links.some(([href, target]) => href === link.href && target === null)));
  check('the credits name the basemap sources with their two links', ['OpenFreeMap', 'OpenMapTiles', 'USDA and USGS', 'The National Map', 'U.S. Geological Survey, National Geospatial Program'].every(word => credits.text.includes(word))
    && ['https://openfreemap.org/', 'https://www.usgs.gov/programs/national-geospatial-program/national-map'].every(href => credits.links.some(link => link[0] === href)));
  // "How it's computed" is closed at first and opens from its heading.
  const method = await page.evaluate('(async () => { const d = document.getElementById("method"), s = d.querySelector("summary"), body = d.querySelector(".method-body"); const closed = !d.open && !body.checkVisibility(); s.focus(); const focusable = document.activeElement === s; s.click(); await new Promise(resolve => requestAnimationFrame(resolve)); const opened = d.open && body.checkVisibility() && body.getBoundingClientRect().height > 40; s.click(); return { tag: d.tagName, closed, focusable, opened, again: !d.open, label: s.textContent.trim(), cursor: getComputedStyle(s).cursor }; })()');
  check('"How it\'s computed" is a details block: closed at first, opened and closed again by its heading', method.tag === 'DETAILS' && method.closed && method.focusable && method.opened && method.again && method.label === "How it's computed" && method.cursor === 'pointer', JSON.stringify(method));
  check('"How it\'s computed" names routing.reachable_edges, PostGIS and pgRouting and the model limits',
    ['routing.reachable_edges', 'PostGIS', 'pgRouting', 'free-flow', 'no traffic', 'no signals', 'no turn delays', 'not response times', 'service coverage', ...Object.values(meta.snapshot.software)].every(word => credits.method.includes(word)));
  const tokens = await page.evaluate('window.__check.tokens()');

  // Views: numbers, hash, labels, screenshots, what the tooltip would say
  const start = meta.scenarios.cityhall.start, B = meta.scenarios.closure, S = meta.scenarios.stations, budget = meta.scenarios.cityhall.budget_seconds;
  const initial = await page.evaluate('(() => { const m = window.__dallasMap.map; return { view: window.__dallasMap.view, hash: location.hash, zoom: m.getZoom(), center: m.getCenter().toArray(), minZoom: m.getMinZoom(), bounds: m.getBounds().toArray().flat() }; })()');
  check('the default view is drive-time and the hash is left alone', initial.view === 'drive-time' && initial.hash === '');
  const city = meta.bounds.city;
  check('the first view shows the whole city', initial.bounds[0] <= city[0] && initial.bounds[1] <= city[1] && initial.bounds[2] >= city[2] && initial.bounds[3] >= city[3], `zoom ${initial.zoom.toFixed(2)}, lowest zoom ${initial.minZoom.toFixed(2)}`);

  // Pointer positions are whole pixels: on the middle of a freeway line the pick must name the freeway, not a ramp or a street under the line.
  const onFreeways = await page.evaluate(`(() => { const a = window.__dallasMap, m = a.map, N = a.data.network, size = m.getContainer().getBoundingClientRect(); let tried = 0, named = 0;
    for (let e = 0; e < N.E; e += 3) { if (N.cls[e] !== 0) continue; const p = m.project(a.edgePoint(e, 0.5)); if (p.x < 5 || p.y < 5 || p.x > size.width - 5 || p.y > size.height - 5) continue;
      const at = m.unproject([Math.round(p.x), Math.round(p.y)]), record = a.pick(at.lng, at.lat); tried++; if (record && N.cls[record.edge] === 0) named++; }
    return { tried, named }; })()`);
  check('at the opening zoom a pointer on a freeway line names freeway lanes', onFreeways.tried > 100 && onFreeways.named === onFreeways.tried, `${onFreeways.named} of ${onFreeways.tried} freeway segments`);

  for (const view of VIEWS) {
    if (view !== 'drive-time') await switchView(page, view);
    console.log(`  view ${view}`);
    check(`${view}: the radio, the panel and the hash follow`, await page.evaluate(`document.getElementById("view-${view}").checked && !document.getElementById("panel-${view}").hidden && document.querySelectorAll("#view-panels > section:not([hidden])").length === 1`)
      && (view === 'drive-time' ? true : await page.evaluate('location.hash') === `#${view}`));
    await checkPanel(page, meta, view, view);
    const labels = await page.evaluate('window.__check.labels()');
    check(`${view}: no two map labels touch`, overlaps(labels).length === 0, overlaps(labels).join('; ') || `${labels.length} labels: ${labels.map(l => l.text).join(', ')}`);
    const shot = decodePng(await page.screenshot(`desktop-${view}.png`));
    await panelShots(page, `desktop-${view}`);

    if (view === 'drive-time') {
      const atStart = await page.pick(start.lon, start.lat);
      say('City Hall start node', atStart);
      check('drive-time: the start is 0:00 from City Hall', !!atStart && /^0:0[0-2] from City Hall$/.test(atStart.time) && atStart.lines[2].startsWith('Modeled time: '), atStart ? atStart.time : 'no record');
      const far = meta.labels.find(l => l.name === 'Las Colinas') || meta.labels.at(-1);
      const atFar = await page.pick(far.lon, far.lat, 60);
      say(`near the ${far.name} label`, atFar);
      check('drive-time: a road far from the start is beyond the budget', !!atFar && atFar.time === `Beyond ${budget / 60} minutes`, atFar ? atFar.time : 'no record');
      const p = await page.at(start.lon, start.lat);
      check('drive-time: the start marker is drawn in ink', colorGap(pixel(shot, p.x, p.y), hexColor('#101126')) <= 8, rgb(pixel(shot, p.x, p.y)));
    }
    if (view === 'fire-stations') {
      const station = S.stations[0];
      await page.jump(station.lon, station.lat, 15);
      const atStation = await page.pick(station.lon, station.lat, 60);
      say(`beside fire station ${Number(station.num)}`, atStation);
      check('fire-stations: a road beside a station is seconds from that station', !!atStation && /^0:\d\d from the nearest fire station \(Station \d+\)$/.test(atStation.time) && atStation.station === String(Number(station.num)), atStation ? atStation.time : 'no record');
      const zoomed = decodePng(await page.screenshot('desktop-fire-stations-zoom.png'));
      const dot = await page.at(station.lon, station.lat);
      check('fire-stations: the station is an ink dot with a white ring', colorGap(pixel(zoomed, dot.x, dot.y), hexColor('#101126')) <= 8 && colorGap(pixel(zoomed, dot.x + 6.5, dot.y), [255, 255, 255]) <= 40, `${rgb(pixel(zoomed, dot.x, dot.y))}, ring ${rgb(pixel(zoomed, dot.x + 6.5, dot.y))}`);
      const stationLabels = await page.evaluate('window.__check.labels()');
      check('fire-stations: station numbers appear when zoomed in', stationLabels.some(l => l.text === `Station ${Number(station.num)}`) && overlaps(stationLabels).length === 0, stationLabels.map(l => l.text).join(', '));
      const never = await page.evaluate('window.__check.neverReached()');
      if (check('fire-stations: the data holds an in-city stretch no station reaches', !!never)) {
        const middle = await page.evaluate(`window.__dallasMap.edgePoint(${never.edge}, ${(never.f0 + never.f1) / 2})`);
        await page.jump(middle[0], middle[1], 16);
        const atNever = await page.pick(middle[0], middle[1]);
        say('an in-city stretch no station reaches', atNever);
        check('fire-stations: it reads beyond the budget from every station', !!atNever && atNever.time === `Beyond ${S.budget_seconds / 60} minutes from every station`, atNever ? atNever.time : 'no record');
        const at = await page.at(middle[0], middle[1]), image = decodePng(await page.screenshot('desktop-fire-stations-beyond.png'));
        check('fire-stations: it is drawn orange', colorGap(pixel(image, at.x, at.y), hexColor(tokens['--orange'])) <= 10, rgb(pixel(image, at.x, at.y)));
      }
      const express = await page.evaluate('window.__check.closedInModel()');
      if (check('fire-stations: the data holds a road closed in the model', !!express)) {
        const middle = await page.evaluate(`window.__dallasMap.edgePoint(${express.edge}, 0.5)`);
        await page.jump(middle[0], middle[1], 17);
        const atExpress = await page.pick(middle[0], middle[1], 3);
        say('reversible express lanes, closed in the model', atExpress);
        check('fire-stations: it reads closed in the model and is not drawn orange', !!atExpress && atExpress.edge === express.edge && atExpress.time === 'Closed in the model, never reached' && atExpress.detail.includes('closed in the model'), atExpress ? `${atExpress.name}: ${atExpress.time}` : 'no record');
        const at = await page.at(middle[0], middle[1]), image = decodePng(await page.screenshot('desktop-fire-stations-express.png'));
        check('fire-stations: the closed lanes keep the base road color', colorGap(pixel(image, at.x, at.y), hexColor(tokens['--orange'])) > 40 && colorGap(pixel(image, at.x, at.y), hexColor(tokens['--blue'])) > 40, rgb(pixel(image, at.x, at.y)));
      }
      const outside = meta.labels.find(l => l.name === 'Las Colinas') || meta.labels.at(-1);
      await page.jump(outside.lon, outside.lat, 13);
      const atOutside = await page.pick(outside.lon, outside.lat, 60);
      say(`near the ${outside.name} label, outside Dallas`, atOutside);
      check('fire-stations: a road outside the city limits is not counted', !!atOutside && atOutside.time === 'Outside the city limits, not counted' && !atOutside.insideCity, atOutside ? atOutside.time : 'no record');
      await page.evaluate('document.getElementById("reset-view").click()');
      await page.waitFor(`Math.abs(window.__dallasMap.map.getZoom() - ${initial.zoom}) < 0.01 && !window.__dallasMap.map.isMoving()`, 'the reset view', 8000);
      await page.idle();
      const back = await page.evaluate('window.__dallasMap.map.getCenter().toArray()');
      check('"Reset view" returns to the first camera', Math.abs(back[0] - initial.center[0]) < 1e-4 && Math.abs(back[1] - initial.center[1]) < 1e-4);
    }
    if (view === 'bridge-closure') {
      const bridge = await page.evaluate(`window.__dallasMap.edgePoint(${B.closed_edge_indices[0]}, 0.5)`);
      const cross = await page.at(B.marker.lon, B.marker.lat);
      check('bridge-closure: the closure marker is drawn in red', colorGap(pixel(shot, cross.x, cross.y), hexColor(tokens['--critical'])) <= 12, rgb(pixel(shot, cross.x, cross.y)));
      await page.evaluate('document.getElementById("zoom-trip").click()');
      await page.waitFor('window.__dallasMap.map.getZoom() > 12 && !window.__dallasMap.map.isMoving()', 'the zoom to the trip', 8000);
      await page.idle();
      const tripLabels = await page.evaluate('window.__check.labels()');
      check('bridge-closure: start, end and bridge labels show at trip scale without touching', [B.start.name, B.end.name, `${B.corridor} bridges closed`].every(text => tripLabels.some(l => l.text === text)) && overlaps(tripLabels).length === 0, tripLabels.map(l => l.text).join(', '));
      const trip = decodePng(await page.screenshot('desktop-bridge-closure-trip.png'));
      const atBridge = await page.pick(bridge[0], bridge[1], 3);
      say('a closed bridge segment', atBridge);
      check('bridge-closure: the bridge segment reads closed in this scenario', !!atBridge && atBridge.edge === B.closed_edge_indices[0] && atBridge.note === 'Closed in this scenario' && /^\d+:\d\d with the bridges open$/.test(atBridge.time) && atBridge.closedInScenario, atBridge ? `${atBridge.time}; ${atBridge.note}` : 'no record');
      const already = await page.evaluate(`window.__dallasMap.edgePoint(${B.already_closed_edge_indices[0]}, 0.5)`);
      const atAlready = await page.pick(already[0], already[1], 3);
      say('the express lanes among the closed segments', atAlready);
      check('bridge-closure: the express lanes read closed in both runs', !!atAlready && atAlready.note === 'Closed in this scenario' && atAlready.closedInModel && atAlready.time === 'Closed in the model with the bridges open too', atAlready ? `${atAlready.name}: ${atAlready.time}` : 'no record');
      for (const [run, color] of [['open', '--blue'], ['closed', '--orange']]) {
        // A point of this route that the other route does not pass: its side of the street shows its color.
        const other = new Set(B.routes[run === 'open' ? 'closed' : 'open'].map(p => p.join(',')));
        const own = B.routes[run].filter(p => !other.has(p.join(',')));
        const sample = own[Math.floor(own.length / 2)], at = await page.at(sample[0], sample[1]);
        let nearest = 999;
        for (let dx = -5; dx <= 5; dx++) for (let dy = -5; dy <= 5; dy++) nearest = Math.min(nearest, colorGap(pixel(trip, at.x + dx, at.y + dy), hexColor(tokens[color])));
        check(`bridge-closure: the trip with the bridges ${run} is drawn in its color`, nearest <= 10, `closest pixel within 5 px differs by ${nearest}`);
      }
      const ends = { open: B.route_edge_indices.open.at(-1), closed: B.route_edge_indices.closed.at(-1) }, arrival = {};
      for (const run of ['open', 'closed']) {
        const seconds = [];
        for (const fraction of [0.03, 0.97]) {
          const where = await page.evaluate(`window.__dallasMap.edgePoint(${ends[run]}, ${fraction})`), record = await page.pick(where[0], where[1], 2);
          if (record && record.edge === ends[run]) seconds.push(run === 'open' ? record.seconds : record.secondsClosed);
        }
        arrival[run] = Math.max(...seconds.filter(value => value !== null));
      }
      const tripEnd = await page.pick(B.end.lon, B.end.lat, 3);
      say(`the trip's end node, ${B.end.name}`, tripEnd);
      check('bridge-closure: the tooltip times at the trip\'s end agree with the trip times in the panel',
        Math.abs(arrival.open - B.trip.open.time.seconds) < 2.5 && Math.abs(arrival.closed - B.trip.closed.time.seconds) < 2.5 && !!tripEnd && /^Bridges open \d:\d\d · closed \d:\d\d$/.test(tripEnd.time),
        `last edge of each route: ${minutesSeconds(arrival.open)} open, ${minutesSeconds(arrival.closed)} closed; panel ${B.trip.open.time.shown} → ${B.trip.closed.time.shown}`);
      const lost = await page.evaluate('window.__check.lostPiece()');
      if (check('bridge-closure: the data holds lost road', !!lost)) {
        const middle = await page.evaluate(`window.__dallasMap.edgePoint(${lost.edge}, ${(lost.f0 + lost.f1) / 2})`);
        await page.jump(middle[0], middle[1], 16);
        const atLost = await page.pick(middle[0], middle[1], 3);
        say('a point in the lost area', atLost);
        check('bridge-closure: lost road has a time with the bridges open only', !!atLost && atLost.edge === lost.edge && new RegExp(`^\\d:\\d\\d with the bridges open; beyond ${budget / 60} minutes when closed$`).test(atLost.time) && atLost.secondsClosed === null, atLost ? atLost.time : 'no record');
        const at = await page.at(middle[0], middle[1]), image = decodePng(await page.screenshot('desktop-bridge-closure-lost.png'));
        check('bridge-closure: lost road is drawn orange', colorGap(pixel(image, at.x, at.y), hexColor(tokens['--orange'])) <= 10, rgb(pixel(image, at.x, at.y)));
        const kept = await page.evaluate(`(() => { const s = window.__dallasMap.data.reach.sets.closed, N = window.__dallasMap.data.network, b = window.__dallasMap.map.getBounds(); for (let k = 0; k < s.n; k++) { const e = s.edge[k]; if (N.cls[e] !== 5 || s.f[2 * k] !== 0 || s.f[2 * k + 1] !== 65535 || N.first[e + 1] - N.first[e] !== 2 || window.__check.meters(e) < 80) continue; const p = window.__dallasMap.edgePoint(e, 0.5); if (b.contains(p)) return { edge: e, point: p }; } return null; })()`);
        if (kept) {
          const where = await page.at(kept.point[0], kept.point[1]);
          check('bridge-closure: road still reached is drawn dark gray', colorGap(pixel(image, where.x, where.y), hexColor(tokens['--reached'])) <= 10, rgb(pixel(image, where.x, where.y)));
        }
      }
    }
  }


  // Switches asked for in quick succession end on the last one, with the other views' layers off.
  const quick = await page.evaluate(`(async () => { const a = window.__dallasMap, m = a.map;
    await Promise.all([a.setView("fire-stations"), a.setView("bridge-closure"), a.setView("drive-time")]);
    const layer = (id, opacity) => m.getLayoutProperty(id, "visibility") + " " + m.getPaintProperty(id, opacity);
    return { view: a.view, hash: location.hash, driveTime: layer("dt-bands-major", "line-opacity"), start: layer("dt-start", "circle-opacity"),
      stations: layer("fs-within-local", "line-opacity"), dots: layer("fs-stations", "circle-opacity"), closure: layer("bc-lost-local", "line-opacity"), routes: layer("bc-route-open", "line-opacity") }; })()`);
  check('three switches in quick succession end on the last view, with the other views unseen',
    quick.view === 'drive-time' && quick.hash === '#drive-time' && quick.driveTime === 'visible 1' && quick.start === 'visible 1'
    && [quick.stations, quick.dots, quick.closure, quick.routes].every(state => state.endsWith(' 0')), JSON.stringify(quick));

  // What is drawn adds up to the published numbers. The lines are simplified, so they are a little shorter (about 0.25%).
  const C = meta.scenarios.cityhall;
  const drawn = { bands: await page.evaluate('window.__check.drawnMeters("dt", "band")'), stations: await page.evaluate(`[window.__check.drawnMeters("fs", "", "within", ${S.threshold_seconds}).all, window.__check.drawnMeters("fs", "", "beyond", ${S.threshold_seconds}).all]`),
    closure: await page.evaluate(`[window.__check.drawnMeters("bc", "", "reached", ${budget}).all, window.__check.drawnMeters("bc", "", "lost", ${budget}).all]`) };
  const pairs = [
    ...C.cumulative.map((c, i) => [`${i ? C.cumulative[i - 1].minutes : 0}–${c.minutes} min band`, drawn.bands[i], c.meters - (i ? C.cumulative[i - 1].meters : 0)]),
    ['road within 4 min of a station', drawn.stations[0], S.within.meters],
    ['road beyond 4 min, less the closed express lanes that are not drawn', drawn.stations[1], S.beyond.meters - S.closed_express_lanes.meters],
    ['road still reached with the bridges closed', drawn.closure[0], B.reach_closed.meters],
    ['road lost', drawn.closure[1], B.lost.meters]
  ];
  for (const [what, got, expected] of pairs) {
    check(`drawn length, ${what}: within 0.6% of meta.json`, got / expected > 0.994 && got / expected < 1.001, `${(got / 1609.344).toFixed(1)} mi drawn, ${(expected / 1609.344).toFixed(1)} mi in meta.json (${((got / expected - 1) * 100).toFixed(2)}%)`);
  }

  await checkTimeLimit(page, meta, tokens);

  // The address hash drives the view, and the radio group works from the keyboard.
  await page.evaluate('location.hash = "#fire-stations"');
  await page.waitFor('window.__dallasMap.view === "fire-stations" && document.getElementById("view-fire-stations").checked', 'the view to follow the hash');
  check('a hashchange switches the view', true);
  await page.evaluate('document.getElementById("view-fire-stations").focus()');
  await page.key('ArrowRight', 'ArrowRight', 39);
  await page.waitFor('window.__dallasMap.view === "bridge-closure" && location.hash === "#bridge-closure"', 'the arrow key to move the view');
  check('the arrow keys move through the views and update the hash', true);
  await page.evaluate('document.getElementById("view-bridge-closure").focus()');
  await page.key('ArrowRight', 'ArrowRight', 39);
  await page.waitFor('window.__dallasMap.view === "drive-time" && location.hash === "#drive-time"', 'the arrow key to wrap around');
  await page.evaluate('location.hash = "#bridge-closure"');
  await page.waitFor('window.__dallasMap.view === "bridge-closure"', 'the view to follow the hash');
  const entries = await page.evaluate('history.length');
  await page.evaluate('location.hash = "#no-such-view"');
  await page.waitFor('location.hash === "#bridge-closure"', 'the unknown hash to give way to the view shown');
  check('a hash that names no view keeps the view and is replaced by its name', await page.evaluate('window.__dallasMap.view') === 'bridge-closure'
    && await page.evaluate('document.getElementById("view-bridge-closure").checked') && await page.evaluate('history.length') === entries + 1,
    'one history entry for the typed hash, rewritten in place');
  await page.evaluate('location.hash = "#drive-time"');
  await page.waitFor('window.__dallasMap.view === "drive-time"', 'the view to follow the hash');
  await page.idle();

  // Real mouse: hover a road at neighborhood scale.
  await page.jump(start.lon, start.lat, 14.2);
  const hoverTarget = await page.evaluate(`(() => { const s = window.__dallasMap.data.reach.sets.open, N = window.__dallasMap.data.network, b = window.__dallasMap.map.getBounds(); let best = null; for (let k = 0; k < s.n; k++) { const e = s.edge[k]; if (N.nameIdx[e] === 0 || N.cls[e] !== 3 || s.f[2 * k] !== 0 || s.f[2 * k + 1] !== 65535) continue; const length = window.__check.meters(e); if (length < 150) continue; const p = window.__dallasMap.edgePoint(e, 0.4); if (!b.contains(p)) continue; const c = window.__dallasMap.map.project(p); if (c.x < 420 || c.x > 700 || c.y < 220 || c.y > 520) continue; if (!best || length > best.length) best = { k, edge: e, point: p, length }; } return best; })()`);
  const hoverAt = await page.at(hoverTarget.point[0], hoverTarget.point[1]);
  await page.mouseMove(hoverAt.x - 40, hoverAt.y - 30);
  await page.mouseMove(hoverAt.x + 2, hoverAt.y + 2);
  await page.waitFor('!document.getElementById("tooltip").hidden', 'the tooltip after a mouse move');
  await page.idle();
  const tip = await page.tooltip();
  console.log('         tooltip after a real mouse move:');
  for (const line of tip.lines) console.log(`           ${line}`);
  check('hover: the tooltip shows the picked road with name, modeled speed, the word "modeled" and a time',
    tip.shown.edge === hoverTarget.edge && tip.lines[0] === tip.shown.lines[0] && tip.lines[1] === tip.shown.lines[1] && /\d+ mph modeled speed/.test(tip.lines[1]) && tip.lines[2] === 'Modeled time' && `Modeled time: ${tip.lines[3]}` === tip.shown.lines[2] && /^\d:\d\d from City Hall$/.test(tip.lines[3]),
    tip.lines.join(' | '));
  check('hover: the time is the linear interpolation of the piece\'s end times', Math.abs(tip.shown.seconds - await page.evaluate(`window.__check.seconds("open", ${hoverTarget.k}, ${tip.shown.fraction})`)) < 0.02 && tip.lines[3].startsWith(tooltipTime(tip.shown.seconds, bandLimits(meta))), `${tip.shown.seconds.toFixed(2)} s at fraction ${tip.shown.fraction.toFixed(3)}`);
  check('hover: the tooltip stays inside the map', tip.inside);
  const hoverShot = decodePng(await page.screenshot('desktop-tooltip.png'));
  const onRoad = await page.evaluate(`window.__dallasMap.edgePoint(${hoverTarget.edge}, 0.8)`).then(p => page.at(p[0], p[1]));
  const roadSeconds = await page.evaluate(`window.__check.seconds("open", ${hoverTarget.k}, 0.8)`);
  const roadColor = hexColor(tokens[`--band-${1 + meta.scenarios.cityhall.cumulative.findIndex(c => roadSeconds <= c.seconds)}`]);
  let inkGap = 999;
  for (let dx = -8; dx <= 8; dx++) for (let dy = -8; dy <= 8; dy++) inkGap = Math.min(inkGap, colorGap(pixel(hoverShot, onRoad.x + dx, onRoad.y + dy), hexColor('#101126')));
  check('hover: the road under the pointer gets an ink outline and keeps its own color inside it', colorGap(pixel(hoverShot, onRoad.x, onRoad.y), roadColor) <= 8 && inkGap <= 12,
    `${rgb(pixel(hoverShot, onRoad.x, onRoad.y))} on the road, outline pixel within ${inkGap} of ink`);
  await page.mouseMove(40, 40);
  await page.waitFor('document.getElementById("tooltip").hidden', 'the tooltip to leave with the pointer');
  check('hover: the tooltip leaves with the pointer', true);

  // Zoomed in: the budget runs out mid-block.
  const limit = budget * 100;
  const partial = await page.evaluate(`window.__check.partialBlock(${limit})`);
  if (check('the data holds a straight local block that the budget cuts near its middle', !!partial, partial ? `edge ${partial.edge}, ${Math.round(partial.meters / 0.3048)} ft long, reached for the first ${(partial.f1 * 100).toFixed(1)}%` : '')) {
    const cut = await page.evaluate(`window.__dallasMap.edgePoint(${partial.edge}, ${partial.f1})`);
    await page.jump(cut[0], cut[1], 17);
    const inside = await page.evaluate(`window.__dallasMap.edgePoint(${partial.edge}, ${partial.f1 * 0.8})`), beyond = await page.evaluate(`window.__dallasMap.edgePoint(${partial.edge}, ${partial.f1 + (1 - partial.f1) * 0.5})`);
    const justIn = await page.evaluate(`window.__dallasMap.edgePoint(${partial.edge}, ${partial.f1 - 3 / partial.meters})`), justOut = await page.evaluate(`window.__dallasMap.edgePoint(${partial.edge}, ${partial.f1 + 8 / partial.meters})`);
    const clean = decodePng(await page.screenshot('desktop-partial-block.png'));
    const px = {};
    for (const [name, point] of Object.entries({ inside, beyond, justIn, justOut })) { const at = await page.at(point[0], point[1]); px[name] = pixel(clean, at.x, at.y); }
    check('partial block: the reached part has the color of the last band', colorGap(px.inside, hexColor(tokens['--band-4'])) <= 8, rgb(px.inside));
    check('partial block: the rest of the block keeps the base road color', colorGap(px.beyond, hexColor(tokens['--road'])) <= 8, rgb(px.beyond));
    check('partial block: the color stops at the cut (10 ft before it colored, 26 ft after it not)', colorGap(px.justIn, hexColor(tokens['--band-4'])) <= 8 && colorGap(px.justOut, hexColor(tokens['--road'])) <= 8, `${rgb(px.justIn)} then ${rgb(px.justOut)}`);
    const recordIn = await page.pick(inside[0], inside[1], 2), recordOut = await page.pick(beyond[0], beyond[1], 2);
    const expected = await page.evaluate(`window.__check.seconds("open", ${partial.k}, ${recordIn ? recordIn.fraction : 0})`);
    say('inside the reached part of the block', recordIn);
    say('past the cut on the same block', recordOut);
    check('partial block: the time inside is interpolated and the far part is beyond the budget',
      !!recordIn && recordIn.edge === partial.edge && Math.abs(recordIn.seconds - expected) < 0.02 && recordIn.time === `${tooltipTime(expected, bandLimits(meta))} from City Hall` && Math.abs(recordIn.fraction - partial.f1 * 0.8) < 0.01
      && !!recordOut && recordOut.edge === partial.edge && recordOut.time === `Beyond ${budget / 60} minutes`,
      recordIn && recordOut ? `${recordIn.time} at ${(recordIn.fraction * 100).toFixed(1)}% of the block; ${recordOut.time} at ${(recordOut.fraction * 100).toFixed(1)}%` : 'no record');
    const near = await page.at(justIn[0], justIn[1]);
    await page.mouseMove(near.x + 30, near.y + 30);
    await page.mouseMove(near.x, near.y);
    await page.waitFor('!document.getElementById("tooltip").hidden', 'the tooltip at the cut');
    await page.idle();
    const atCut = await page.tooltip();
    console.log('         tooltip 10 ft before the cut (real mouse move):');
    for (const line of atCut.lines) console.log(`           ${line}`);
    check('partial block: just before the cut the tooltip reads the last seconds of the budget', atCut.shown.edge === partial.edge && atCut.shown.seconds > budget - 4 && atCut.shown.seconds <= budget && /^(7:5\d|8:00) from City Hall$/.test(atCut.lines[3]), atCut.lines[3]);
    await page.screenshot('desktop-partial-block-tooltip.png');
    await page.mouseMove(40, 40);
    await page.waitFor('document.getElementById("tooltip").hidden', 'the tooltip to leave');
  }
  const band = await page.evaluate(`window.__check.bandBlock(${meta.scenarios.cityhall.cumulative[1].seconds * 100})`);
  if (check('the data holds a straight local block where the time crosses 4 minutes near the middle', !!band)) {
    const cut = await page.evaluate(`window.__dallasMap.edgePoint(${band.edge}, ${band.cut})`);
    await page.jump(cut[0], cut[1], 17);
    const before = await page.evaluate(`window.__dallasMap.edgePoint(${band.edge}, ${band.cut - 6 / band.meters})`), after = await page.evaluate(`window.__dallasMap.edgePoint(${band.edge}, ${band.cut + 6 / band.meters})`);
    const image = decodePng(await page.screenshot('desktop-band-change.png'));
    const a = await page.at(before[0], before[1]), b = await page.at(after[0], after[1]);
    const recordA = await page.pick(before[0], before[1], 2), recordB = await page.pick(after[0], after[1], 2);
    check('band change: the color changes mid-block where the time crosses 4:00', colorGap(pixel(image, a.x, a.y), hexColor(tokens['--band-2'])) <= 8 && colorGap(pixel(image, b.x, b.y), hexColor(tokens['--band-3'])) <= 8
      && !!recordA && !!recordB && recordA.seconds < 240 && recordA.seconds > 236 && recordB.seconds > 240 && recordB.seconds < 244,
      recordA && recordB ? `${rgb(pixel(image, a.x, a.y))} at ${recordA.seconds.toFixed(1)} s, ${rgb(pixel(image, b.x, b.y))} at ${recordB.seconds.toFixed(1)} s` : 'no record');
  }

  // A time just past a limit where the colors change reads one second past it, and one just before it reads the limit.
  for (const [view, set, limit, suffix] of [['drive-time', 'open', meta.scenarios.cityhall.cumulative[1].seconds, ' from City Hall'],
    ['fire-stations', 'stations', meta.scenarios.stations.threshold_seconds, ' from the nearest fire station']]) {
    await switchView(page, view);
    const p = await page.evaluate(`window.__check.crossing("${set}", ${limit * 100})`);
    if (!check(`${view}: the data holds a straight local block where the time crosses ${minutesSeconds(limit)} near the middle`, !!p)) continue;
    const at = hundredths => p.f0 + (hundredths - p.t0) / (p.t1 - p.t0) * (p.f1 - p.f0);
    const past = await page.evaluate(`window.__dallasMap.edgePoint(${p.edge}, ${at(limit * 100 + 25)})`);
    const before = await page.evaluate(`window.__dallasMap.edgePoint(${p.edge}, ${at(limit * 100 - 25)})`);
    await page.jump(past[0], past[1], 17);
    const recordPast = await page.pick(past[0], past[1], 2), recordBefore = await page.pick(before[0], before[1], 2);
    check(`${view}: ${(limit + 0.25).toFixed(2)} s reads ${minutesSeconds(limit + 1)} and ${(limit - 0.25).toFixed(2)} s reads ${minutesSeconds(limit)}`,
      !!recordPast && !!recordBefore && recordPast.edge === p.edge && recordBefore.edge === p.edge && recordPast.seconds > limit && recordBefore.seconds < limit
      && recordPast.time.startsWith(minutesSeconds(limit + 1) + suffix) && recordBefore.time.startsWith(minutesSeconds(limit) + suffix),
      recordPast && recordBefore ? `${recordPast.seconds.toFixed(2)} s: ${recordPast.time} | ${recordBefore.seconds.toFixed(2)} s: ${recordBefore.time}` : 'no record');
  }
  await switchView(page, 'drive-time');

  // Keyboard on the map, and reduced motion.
  await page.jump(start.lon, start.lat, 13);
  await page.evaluate('window.__dallasMap.map.getCanvas().focus()');
  const before = await page.evaluate('(() => { const m = window.__dallasMap.map; return { lon: m.getCenter().lng, zoom: m.getZoom(), focused: document.activeElement === m.getCanvas(), visible: m.getCanvas().matches(":focus-visible") }; })()');
  await page.key('ArrowRight', 'ArrowRight', 39);
  await page.waitFor(`window.__dallasMap.map.getCenter().lng > ${before.lon} + 1e-4 && !window.__dallasMap.map.isMoving()`, 'the arrow key to pan the map', 8000);
  await page.key('+', 'Equal', 187);
  await page.waitFor(`window.__dallasMap.map.getZoom() > ${before.zoom} + 0.5 && !window.__dallasMap.map.isMoving()`, 'the plus key to zoom the map', 8000);
  await page.key('-', 'Minus', 189);
  await page.waitFor(`Math.abs(window.__dallasMap.map.getZoom() - ${before.zoom}) < 0.05 && !window.__dallasMap.map.isMoving()`, 'the minus key to zoom the map', 8000);
  check('keyboard: arrow keys pan the focused map and plus and minus zoom it', before.focused);
  if (before.visible) {
    await page.idle();
    const keyboard = await page.evaluate('(() => { const tip = document.getElementById("tooltip"), cross = document.querySelector(".crosshair"); return { crosshair: !cross.hidden, tooltip: tip.hidden ? null : tip.innerText, said: document.getElementById("announce").textContent }; })()');
    check('keyboard: a crosshair marks the center and the road under it is read out', keyboard.crosshair && (keyboard.tooltip ? keyboard.said.includes('Modeled time: ') : keyboard.said === 'No road at the center of the map.'), plain(keyboard.said));
    await page.screenshot('desktop-keyboard.png');
  }
  await page.evaluate('document.activeElement.blur()');
  await page.send('Emulation.setEmulatedMedia', { features: [LIGHT_SCHEME, { name: 'prefers-reduced-motion', value: 'reduce' }] });
  const jumped = await page.evaluate(`(() => { document.getElementById("reset-view").click(); const m = window.__dallasMap.map; return !m.isMoving() && Math.abs(m.getZoom() - ${initial.zoom}) < 0.01; })()`);
  check('reduced motion: "Reset view" jumps without an animation', jumped);
  await page.send('Emulation.setEmulatedMedia', { features: [LIGHT_SCHEME] });
  await page.idle();

  await checkLowestZoom(page, 'desktop');
  await page.send('Emulation.setDeviceMetricsOverride', { width: 1000, height: 620, deviceScaleFactor: 1, mobile: false });
  await page.waitFor('window.__dallasMap.map.getContainer().clientWidth < 700 && window.__dallasMap.map.getCanvas().clientWidth < 700', 'the map to follow the window');
  await checkLowestZoom(page, 'after the window shrinks to 1000x620');
  await page.screenshot('desktop-1000x620.png');
  await page.send('Emulation.setDeviceMetricsOverride', DESKTOP);
  await page.waitFor('window.__dallasMap.map.getCanvas().clientWidth > 1000', 'the map to follow the window back');
  await page.evaluate('document.getElementById("reset-view").click()');
  await page.idle();

  // The dark palette on screen: the fire-station view at street zoom on the page's own dark base map.
  await page.evaluate('window.__dallasMap.setBasemap("dark").then(() => window.__dallasMap.setView("fire-stations")).then(() => { const m = window.__dallasMap.map; m.jumpTo({ center: m.getStyle().sources["fs-stations"].data.features[0].geometry.coordinates, zoom: 15 }); })');
  await page.idle();
  const darkTokens = await page.evaluate('window.__check.tokens()');
  const darkShot = decodePng(await page.screenshot('desktop-dark-fire-stations-street.png'));
  const mapLeft = await page.evaluate('Math.ceil(document.getElementById("map").getBoundingClientRect().left)');
  await page.evaluate('window.__dallasMap.setBasemap("light").then(() => window.__dallasMap.setView("drive-time")).then(() => { try { localStorage.removeItem("dallas-map-basemap"); } catch (error) { /* nothing stored */ } document.getElementById("reset-view").click(); })');
  await page.idle();
  const lightTokens = await page.evaluate('window.__check.tokens()');
  const seen = { dark: 0, light: 0, surface: 0 };
  for (let y = 70; y < DESKTOP.height - 40; y += 2) {
    for (let x = mapLeft + 10; x < DESKTOP.width - 70; x += 2) {
      const at = pixel(darkShot, x, y);
      if (colorGap(at, hexColor(darkTokens['--within'])) <= 10) seen.dark++;
      else if (colorGap(at, hexColor(lightTokens['--within'])) <= 10) seen.light++;
      else if (colorGap(at, hexColor(darkTokens['--map'])) <= 4) seen.surface++;
    }
  }
  check('dark palette on screen: on the dark base map the road within 4 minutes is drawn in the dark tone\'s blue on the dark surface, and nothing in the light tone\'s blue',
    darkTokens['--within'] !== lightTokens['--within'] && seen.dark > 1000 && seen.light === 0 && seen.surface > 20000, `${darkTokens['--within']} on ${darkTokens['--map']}: ${seen.dark} line samples, ${seen.surface} surface samples, ${seen.light} in ${lightTokens['--within']}`);

  const layout = await page.evaluate('window.__check.layout()');
  check('desktop: nothing scrolls sideways and the page itself does not scroll', layout.pageScroll <= 0 && layout.panelScroll <= 0 && layout.wide.length === 0 && layout.vertical <= 0, layout.wide.join('; '));
  check('the smallest text is at least 12 px', layout.smallest >= 12, `${layout.smallest}px in ${layout.smallestIn}`);
  await page.finish('desktop, OpenFreeMap blocked (its own failed requests are expected)');
  return { tokens };
}

// The page with its tile basemaps: appearance, basemap switching, credit line, stored choices.
async function basemapChecks(browser, meta) {
  section(`Single file at ${DESKTOP.width}x${DESKTOP.height} with tile basemaps: appearance and basemap`);
  const ownFile = pathToFileURL(SINGLE_FILE).href;
  const page = await browser.newPage(DESKTOP, { ownFile });
  const scheme = value => page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value }] });
  const stateNow = () => page.evaluate(`(() => { const a = window.__dallasMap, m = a.map, root = document.documentElement, shown = id => m.getLayer(id) ? m.getLayoutProperty(id, "visibility") !== "none" : null,
    labels = set => m.getStyle().layers.filter(l => l.type === "symbol" && l.id.startsWith(set) && (l.layout || {}).visibility !== "none").length, tone = getComputedStyle(root);
    const stored = key => { try { return localStorage.getItem(key); } catch (error) { return "no storage"; } };
    return { appearance: a.appearance, theme: a.theme, basemap: a.basemap, mode: a.basemapMode, dataTheme: root.dataset.theme, dataAppearance: root.dataset.appearance, tone: root.dataset.tone, scheme: tone.colorScheme, page: getComputedStyle(document.body).backgroundColor,
      light: shown("bl-background"), dark: shown("bd-background"), imagery: shown("imagery"), lightLabels: labels("bl-"), darkLabels: labels("bd-"),
      radioAppearance: (document.querySelector("input[name=appearance]:checked") || {}).value, radioBasemap: (document.querySelector("input[name=basemap]:checked") || {}).value,
      attribution: document.querySelector(".maplibregl-ctrl-attrib").textContent.trim(), within: m.getPaintProperty("fs-within-major", "line-color"), token: tone.getPropertyValue("--within").trim(),
      lines: m.getStyle().sources["dt-major"].data.features.length, storedAppearance: stored("dallas-map-appearance"), storedBasemap: stored("dallas-map-basemap"),
      note: [...document.querySelectorAll("#panel-drive-time .basemap-roads")].every(el => el.getClientRects().length > 0) && [...document.querySelectorAll("#panel-drive-time .own-roads")].every(el => el.getClientRects().length === 0) }; })()`);
  // Waits until the tiles of the area in view are drawn (the sources take up a new camera with the next frame), 15 s at most.
  const settle = () => page.evaluate('new Promise(resolve => { const m = window.__dallasMap.map, began = Date.now(); const look = () => (m.areTilesLoaded() && !m.isMoving()) || Date.now() - began > 15000 ? requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))) : setTimeout(look, 100); requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(look, 150))); })');
  const OFM_LINE = `${meta.credits.notice} | Road data © OpenStreetMap contributors | ${OFM_CREDIT}`;

  await scheme('dark');
  await page.open(ownFile);
  let now = await stateNow();
  check('auto appearance, system dark: the page and the basemap start dark, with tile basemaps', now.appearance === 'auto' && now.theme === 'dark' && now.dataTheme === 'dark' && now.scheme === 'dark' && now.page === 'rgb(17, 22, 28)'
    && now.basemap === 'dark' && now.mode === 'tiles' && now.dark && !now.light && !now.imagery && now.darkLabels > 5 && now.lightLabels === 0 && now.tone === 'dark' && now.radioAppearance === 'auto' && now.radioBasemap === 'dark', JSON.stringify(now).slice(0, 300));
  check('dark basemap: the credit line names the author, the road data and OpenFreeMap', now.attribution === OFM_LINE, now.attribution);
  check('with a tile basemap the legend has the note on roads without color instead of the gray-road row', now.note);
  await settle();
  await page.screenshot('tiles-dark.png');

  await scheme('light');
  await page.waitFor('window.__dallasMap.theme === "light" && window.__dallasMap.basemap === "light"', 'the page to follow the system setting');
  now = await stateNow();
  check('auto appearance follows the system setting while the page is open, and the basemap follows it', now.dataTheme === 'light' && now.scheme === 'light' && now.page === 'rgb(255, 255, 255)' && now.light && !now.dark && now.lightLabels > 5 && now.darkLabels === 0 && now.tone === 'light' && now.storedBasemap === null && now.radioBasemap === 'light', JSON.stringify(now).slice(0, 300));
  check('light basemap: the credit line names the author, the road data and OpenFreeMap', now.attribution === OFM_LINE, now.attribution);
  const lightColor = now.within;
  await settle();
  await page.screenshot('tiles-light.png');

  await page.evaluate('document.getElementById("appearance-dark").click()');
  await page.waitFor('window.__dallasMap.theme === "dark" && window.__dallasMap.basemap === "dark"', 'the dark appearance');
  now = await stateNow();
  check('the Dark choice wins over the system setting, is stored, and the lines take the colors for a dark basemap', now.appearance === 'dark' && now.dataAppearance === 'dark' && now.storedAppearance === 'dark' && now.dark && !now.light && now.within === now.token && now.within !== lightColor && now.lines > 0, `${lightColor} on light, ${now.within} on dark`);

  await page.evaluate('document.getElementById("basemap-imagery").click()');
  await page.waitFor('window.__dallasMap.basemap === "imagery"', 'the imagery basemap');
  now = await stateNow();
  check('imagery: the photos show under the dark style\'s names, the choice is stored and the page\'s own lines stay', now.imagery && !now.dark && !now.light && now.darkLabels > 5 && now.tone === 'dark' && now.storedBasemap === 'imagery' && now.radioBasemap === 'imagery' && now.lines > 0, JSON.stringify(now).slice(0, 200));
  check('imagery: the credit line adds the USGS', now.attribution === `${OFM_LINE} | ${USGS_CREDIT}`, now.attribution);
  await settle();
  await page.screenshot('tiles-imagery.png');
  await page.evaluate('window.__dallasMap.setAppearance("light")');
  now = await stateNow();
  check('imagery stays when the appearance changes', now.theme === 'light' && now.basemap === 'imagery' && now.imagery && now.tone === 'dark');
  const start = await page.evaluate('window.__dallasMap.data.meta.scenarios.cityhall.start');
  await page.evaluate(`void window.__dallasMap.map.jumpTo({ center: [${start.lon}, ${start.lat}], zoom: 16 })`);
  await settle();
  check('imagery at street zoom asks the NAIP service for the sharper photos', page.requests.some(url => url.startsWith('https://imagery.nationalmap.gov/arcgis/rest/services/USGSNAIPImagery/ImageServer/exportImage?bbox=')) && page.requests.some(url => url.startsWith('https://basemap.nationalmap.gov/')));
  await page.screenshot('tiles-imagery-street.png');

  // A second visit: the stored appearance and the stored Imagery come back; a stored Light or Dark basemap does not.
  await page.open(ownFile);
  now = await stateNow();
  check('a second visit starts in the stored appearance and on the stored imagery', now.appearance === 'light' && now.theme === 'light' && now.basemap === 'imagery' && now.imagery && now.radioBasemap === 'imagery');
  const api = await page.evaluate('(async () => { const a = window.__dallasMap; await a.setBasemap("dark"); const first = [a.basemap, a.theme, document.documentElement.dataset.tone].join(" "); await a.setAppearance("auto"); return { first, then: [a.appearance, a.theme, a.basemap].join(" "), refused: await a.setBasemap("nowhere").then(() => false, () => true) }; })()');
  check('setBasemap and setAppearance of window.__dallasMap work, and an unknown name is refused', api.first === 'dark light dark' && api.then === 'auto light dark' && api.refused, JSON.stringify(api));
  await page.open(ownFile);
  now = await stateNow();
  check('a stored Dark basemap does not outlast the visit: the basemap starts in the appearance', now.basemap === 'light' && now.theme === 'light' && now.storedBasemap === 'dark');
  // Real key presses on the two radio groups and on the heading of the collapsed block.
  const pressEnter = async () => { for (const type of ['keyDown', 'keyUp']) await page.send('Input.dispatchKeyEvent', Object.assign({ type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 }, type === 'keyDown' ? { text: '\r' } : {})); };
  await page.evaluate('document.getElementById("appearance-auto").focus()');
  await page.key('ArrowRight', 'ArrowRight', 39);
  await page.waitFor('window.__dallasMap.appearance === "light"', 'the arrow key on the appearance group', 5000);
  await page.evaluate('document.getElementById("basemap-light").focus()');
  await page.key('ArrowRight', 'ArrowRight', 39);
  await page.waitFor('window.__dallasMap.basemap === "dark"', 'the arrow key on the basemap group', 5000);
  await page.evaluate('document.querySelector("#method > summary").focus()');
  await pressEnter();
  const afterEnter = await page.evaluate('document.getElementById("method").open');
  await page.key(' ', 'Space', 32);
  const afterSpace = await page.evaluate('document.getElementById("method").open');
  now = await stateNow();
  check('keyboard: an arrow key moves the appearance and the basemap choice, Enter opens How it is computed and Space closes it',
    now.appearance === 'light' && now.radioAppearance === 'light' && now.basemap === 'dark' && now.radioBasemap === 'dark' && now.storedBasemap === 'dark' && afterEnter === true && afterSpace === false,
    `appearance ${now.appearance}, basemap ${now.basemap}, block open after Enter: ${afterEnter}, after Space: ${afterSpace}`);
  await settle();
  await page.evaluate('(() => { try { localStorage.clear(); } catch (error) { /* nothing stored */ } })()');
  await page.finish('tile basemaps');

  // On a narrow map the credit line takes two or three lines; the scale bar stands above it, not under it.
  for (const size of [PHONE, { ...PHONE, width: 320, height: 640 }]) {
    const narrow = await browser.newPage(size, { ownFile });
    await narrow.open(ownFile);
    const placed = await narrow.evaluate('(() => { const box = name => document.querySelector(name).getBoundingClientRect(), credit = box(".maplibregl-ctrl-attrib"), scale = box(".maplibregl-ctrl-scale"); return { mode: window.__dallasMap.basemapMode, creditTop: credit.top, creditRight: credit.right, scaleBottom: scale.bottom, text: document.querySelector(".maplibregl-ctrl-attrib").textContent.trim() }; })()');
    check(`${size.width} px wide, with tiles: the credit line names the author first and leaves the scale bar free`, placed.mode === 'tiles' && placed.text === OFM_LINE && placed.creditRight <= size.width && placed.scaleBottom <= placed.creditTop, JSON.stringify(placed));
    await narrow.screenshot(`tiles-narrow-${size.width}.png`);
    await narrow.finish(`${size.width} px wide with tiles`);
  }

  // The two USGS hosts blocked: Imagery is withdrawn instead of leaving an empty map.
  const noPhotos = await browser.newPage(DESKTOP, { ownFile, blocked: ['*://basemap.nationalmap.gov/*', '*://imagery.nationalmap.gov/*'], expected: ['ERR_BLOCKED_BY_CLIENT', '(inspector)'] });
  await noPhotos.open(ownFile);
  await noPhotos.evaluate('document.getElementById("basemap-imagery").click()');
  await noPhotos.waitFor('document.getElementById("basemap-imagery").disabled', 'the imagery to be withdrawn', 10000);
  const withdrawn = await noPhotos.evaluate(`(async () => { const a = window.__dallasMap, note = document.getElementById("basemap-note"); let stored = null; try { stored = localStorage.getItem("dallas-map-basemap"); localStorage.clear(); } catch (error) { /* nothing stored */ }
    return { basemap: a.basemap, tone: document.documentElement.dataset.tone, radio: (document.querySelector("input[name=basemap]:checked") || {}).value, note: note.hidden ? "" : note.textContent, stored,
      shown: a.map.getLayoutProperty("imagery", "visibility"), attribution: document.querySelector(".maplibregl-ctrl-attrib").textContent.trim(), refused: await a.setBasemap("imagery").then(() => false, () => true) }; })()`);
  check('imagery that does not load is withdrawn: the map goes back to the basemap of the appearance, the choice is switched off and a note says so',
    withdrawn.basemap === 'light' && withdrawn.tone === 'light' && withdrawn.radio === 'light' && withdrawn.note === 'Imagery is not available right now.' && withdrawn.stored !== 'imagery' && withdrawn.shown === 'none'
    && withdrawn.attribution === OFM_LINE && withdrawn.refused && noPhotos.warnings.filter(text => text.includes('console.warn')).length === 1, JSON.stringify(withdrawn));
  await noPhotos.finish('imagery hosts blocked (their own failed requests are expected)');
}

async function phoneChecks(browser, meta) {
  section(`Single file at ${PHONE.width}x${PHONE.height}, touch, device pixel ratio ${PHONE.deviceScaleFactor}`);
  const ownFile = pathToFileURL(SINGLE_FILE).href;
  const page = await browser.newPage(PHONE, { ownFile });
  await page.open(`${ownFile}#fire-stations`);
  await page.evaluate(IN_PAGE);
  check('a hash in the address opens that view', await page.evaluate('window.__dallasMap.view === "fire-stations" && document.getElementById("view-fire-stations").checked && !document.getElementById("panel-fire-stations").hidden && window.__dallasMap.map.getLayoutProperty("fs-within-major", "visibility") === "visible"'));
  const place = await page.evaluate('(() => { const map = document.getElementById("map-wrap").getBoundingClientRect(), panel = document.getElementById("panel").getBoundingClientRect(); return { mapTop: map.top, mapBottom: map.bottom, panelTop: panel.top, panelBottom: panel.bottom, width: panel.width, title: document.getElementById("title").getBoundingClientRect().bottom, switchBottom: document.getElementById("views").getBoundingClientRect().bottom }; })()');
  check('the panel sits below the map and the title and view switch show without scrolling', place.mapTop === 0 && Math.abs(place.panelTop - place.mapBottom) <= 1 && place.switchBottom <= PHONE.height && place.width === PHONE.width,
    `map 0..${Math.round(place.mapBottom)} px, panel to ${Math.round(place.panelBottom)} px, view switch ends at ${Math.round(place.switchBottom)} px`);
  for (const view of ['fire-stations', 'drive-time', 'bridge-closure']) {
    if (view !== 'fire-stations') await switchView(page, view);
    await checkPanel(page, meta, view, `phone ${view}`);
    const layout = await page.evaluate('window.__check.layout()');
    check(`phone ${view}: nothing reaches past 390 px and nothing scrolls sideways`, layout.pageScroll <= 0 && layout.bodyScroll <= 0 && layout.panelScroll <= 0 && layout.wide.length === 0 && layout.vertical <= 0,
      layout.wide.slice(0, 5).join('; ') || `page ${layout.pageScroll}, panel ${layout.panelScroll}`);
    check(`phone ${view}: the smallest text is at least 12 px`, layout.smallest >= 12, `${layout.smallest}px in ${layout.smallestIn}`);
    const labels = await page.evaluate('window.__check.labels()');
    check(`phone ${view}: no two map labels touch`, overlaps(labels).length === 0, overlaps(labels).join('; ') || `${labels.length} labels`);
    await page.screenshot(`phone-${view}.png`);
    await panelShots(page, `phone-${view}`);
  }

  // The closure view's two zoom buttons on a narrow map: its labels stay whole and off the map's controls.
  for (const [id, what] of [['zoom-trip', 'the trip'], ['zoom-lost', 'the lost road']]) {
    const before = await page.evaluate('window.__dallasMap.map.getZoom()');
    await page.evaluate(`document.getElementById("${id}").click()`);
    await page.waitFor(`Math.abs(window.__dallasMap.map.getZoom() - ${before}) > 0.5 && !window.__dallasMap.map.isMoving()`, `the zoom to ${what}`, 8000);
    await page.idle();
    const spoiled = await page.evaluate(`(() => { const map = document.getElementById("map-wrap").getBoundingClientRect(), controls = [...document.querySelectorAll(".maplibregl-ctrl")].map(el => el.getBoundingClientRect()).filter(box => box.width > 0);
      return window.__check.labels().filter(l => l.x1 < map.left || l.y1 < map.top || l.x2 > map.right || l.y2 > map.bottom || controls.some(c => l.x1 < c.right && l.x2 > c.left && l.y1 < c.bottom && l.y2 > c.top)).map(l => l.text); })()`);
    const shown = await page.evaluate('window.__check.labels().map(l => l.text)');
    check(`phone bridge-closure: after "Zoom to ${what}" no label is cut by the map's edge or lies under a control`,
      spoiled.length === 0 && shown.includes(`${meta.scenarios.closure.corridor} bridges closed`), spoiled.join(', ') || shown.join(', '));
  }

  await checkLowestZoom(page, 'phone');

  // The narrowest phones: 375 px.
  await page.send('Emulation.setDeviceMetricsOverride', { ...PHONE, width: 375, height: 812 });
  await page.waitFor('document.documentElement.clientWidth === 375 && window.__dallasMap.map.getCanvas().clientWidth === 375', 'the page to follow the narrower screen');
  for (const view of VIEWS) {
    await switchView(page, view);
    const narrow = await page.evaluate('window.__check.layout()');
    check(`375 px ${view}: nothing reaches past the screen and nothing scrolls sideways`, narrow.pageScroll <= 0 && narrow.bodyScroll <= 0 && narrow.panelScroll <= 0 && narrow.wide.length === 0,
      narrow.wide.slice(0, 5).join('; ') || `page ${narrow.pageScroll}, panel ${narrow.panelScroll}`);
  }
  await page.screenshot('phone-375.png');
  await page.send('Emulation.setDeviceMetricsOverride', PHONE);
  await page.waitFor('document.documentElement.clientWidth === 390 && window.__dallasMap.map.getCanvas().clientWidth === 390', 'the page to follow the screen back');

  // A real touch point: tap a lost road in the bridge-closure view.
  const lost = await page.evaluate('window.__check.lostPiece()');
  const middle = await page.evaluate(`window.__dallasMap.edgePoint(${lost.edge}, ${(lost.f0 + lost.f1) / 2})`);
  await page.jump(middle[0], middle[1], 15);
  const at = await page.at(middle[0], middle[1]);
  await page.tap(at.x + 5, at.y + 4);
  await page.waitFor('!document.getElementById("tooltip").hidden', 'the tooltip after a tap');
  await page.idle();
  const tip = await page.tooltip();
  console.log('         tooltip after a real tap:');
  for (const line of tip.lines) console.log(`           ${line}`);
  check('tap: the tooltip opens for the tapped road and stays inside the map', tip.shown.edge === lost.edge && /with the bridges open; beyond \d+ minutes when closed$/.test(tip.lines[3]) && tip.inside, tip.lines.join(' | '));
  await page.screenshot('phone-tooltip.png');
  await page.evaluate('void window.__dallasMap.map.panBy([60, 40], { animate: false })');
  await page.idle();
  const moved = await page.tooltip();
  check('tap: the tooltip stays with its road when the map is dragged', !!moved && moved.shown.edge === lost.edge && moved.inside);
  await page.finish('phone');
}

function startServer() {
  const types = { '.html': 'text/html; charset=utf-8', '.json': 'application/json; charset=utf-8', '.png': 'image/png' };
  const server = http.createServer((request, response) => {
    const name = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    const file = path.normalize(path.join(SERVED_DIR, name === '/' ? 'index.html' : name));
    if (name === '/favicon.ico') { response.writeHead(204); response.end(); return; }
    if (!file.startsWith(SERVED_DIR + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { response.writeHead(404); response.end('not found'); return; }
    response.writeHead(200, { 'Content-Type': types[path.extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-store' });
    fs.createReadStream(file).pipe(response);
  });
  return new Promise(resolve => server.listen(0, '127.0.0.1', () => resolve(server)));
}

async function servedChecks(browser, meta) {
  section('Page next to its data files, over a local HTTP server');
  const server = await startServer(), origin = `http://127.0.0.1:${server.address().port}`;
  try {
    const page = await browser.newPage(DESKTOP, { ownOrigin: origin });
    await page.open(`${origin}/index.html#bridge-closure`);
    await page.evaluate(IN_PAGE);
    const fetched = page.requests.filter(url => url.startsWith(origin)).map(url => url.slice(origin.length).split('#')[0]).sort();
    check('the page fetches its four data files by relative path', ['/data/context.json', '/data/meta.json', '/data/network.json', '/data/reach.json', '/index.html'].every(name => fetched.includes(name)), fetched.join(', '));
    check('it opens in the view of its hash', await page.evaluate('window.__dallasMap.view') === 'bridge-closure');
    await checkPanel(page, meta, 'bridge-closure', 'served bridge-closure');
    const B = meta.scenarios.closure, bridge = await page.evaluate(`window.__dallasMap.edgePoint(${B.closed_edge_indices[0]}, 0.5)`);
    await page.jump(bridge[0], bridge[1], 15);
    const record = await page.pick(bridge[0], bridge[1], 3);
    check('pick() gives the bridge record here too', !!record && record.edge === B.closed_edge_indices[0] && record.note === 'Closed in this scenario', record ? record.lines.join(' | ') : 'no record');
    await page.screenshot('served-bridge-closure.png');
    await page.finish('served page');
  } finally { server.close(); }
}

// A page whose map cannot start: a plain message stands in the map area and the panel keeps working.
async function withoutMap(page, meta, url, message, screenshot) {
  await page.open(url, { expectFailure: true });
  const shown = await page.evaluate('(() => { const status = document.getElementById("map-status"); return { message: status.hidden ? "" : status.innerText, panel: document.getElementById("panel-drive-time").innerText, canvas: document.querySelectorAll("#map canvas").length, tooltip: document.getElementById("tooltip").hidden }; })()');
  check('a plain message replaces the map', message.test(shown.message) && shown.canvas === 0 && shown.tooltip, plain(shown.message));
  check('the panel keeps its numbers, the method and the credits', panelStrings(meta, 'drive-time').every(text => plain(shown.panel).includes(plain(text)))
    && await page.evaluate('!document.getElementById("credits").hidden && document.getElementById("credits").querySelectorAll("a").length === 6 && document.getElementById("method").textContent.includes("routing.reachable_edges")'));
  await page.evaluate('document.getElementById("view-fire-stations").click()');
  check('the view switch still changes the panel and the hash', await page.evaluate('!document.getElementById("panel-fire-stations").hidden && document.getElementById("panel-drive-time").hidden && location.hash === "#fire-stations"'));
  await page.screenshot(screenshot);
}

async function fallbackChecks(browser, meta) {
  const ownFile = pathToFileURL(SINGLE_FILE).href;
  section('Single file with the map library blocked');
  const noLibrary = await browser.newPage(DESKTOP, { ownFile, blocked: [LIBRARY], expected: ['ERR_BLOCKED_BY_CLIENT', 'The map could not start', '(inspector)'] });
  await withoutMap(noLibrary, meta, ownFile, /map library did not load/, 'fallback-no-library.png');
  await noLibrary.finish('blocked library (its own failed request is expected)');

  section('Single file in a browser that cannot unpack the data');
  const noUnpack = await browser.newPage(DESKTOP, { ownFile, init: 'window.DecompressionStream = undefined;', expected: ['The map could not start', 'cannot unpack'] });
  await withoutMap(noUnpack, meta, ownFile, /cannot unpack the road data/, 'fallback-no-unpack.png');
  check('the message names the cause and does not ask for a reload', !/[Rr]eload/.test(await noUnpack.evaluate('document.getElementById("map-status").innerText')));
  await noUnpack.finish('no DecompressionStream (the refused start is expected)');

  section('Page over HTTP with one data file blocked');
  const server = await startServer(), origin = `http://127.0.0.1:${server.address().port}`;
  try {
    const noData = await browser.newPage(PHONE, { ownOrigin: origin, blocked: ['*/data/network.json'], expected: ['ERR_BLOCKED_BY_CLIENT', 'The map could not start', '(inspector)'] });
    await withoutMap(noData, meta, `${origin}/index.html`, /road data did not load/, 'fallback-no-data.png');
    await noData.finish('blocked data file (its own failed request is expected)');

    section('Page over HTTP with meta.json blocked');
    const noMeta = await browser.newPage(DESKTOP, { ownOrigin: origin, blocked: ['*/data/meta.json'], expected: ['ERR_BLOCKED_BY_CLIENT', 'Loading meta.json failed', '(inspector)'] });
    await noMeta.open(`${origin}/index.html`, { expectFailure: true });
    const bare = await noMeta.evaluate('({ panel: document.getElementById("panel-status").innerText, map: document.getElementById("map-status").innerText, title: document.getElementById("title").innerText, radios: document.querySelectorAll("input[name=view]").length, method: document.getElementById("method").textContent.length })');
    check('without its numbers the page says so in the panel and in the map area, and keeps its title, view switch and method',
      /numbers did not load/.test(bare.panel) && /map data did not load/.test(bare.map) && bare.title === 'Dallas Drive-Time Map' && bare.radios === 3 && bare.method > 300, `${plain(bare.panel)} | ${plain(bare.map)}`);
    await noMeta.screenshot('fallback-no-numbers.png');
    await noMeta.finish('blocked meta.json (its own failed request is expected)');
  } finally { server.close(); }
}

async function noWebGlChecks(meta) {
  section('Single file in a browser without WebGL');
  const browser = await Browser.launch(['--disable-3d-apis']);
  try {
    const ownFile = pathToFileURL(SINGLE_FILE).href;
    const page = await browser.newPage(DESKTOP, { ownFile, expected: ['The map could not start', 'WebGL'] });
    await withoutMap(page, meta, ownFile, /did not provide WebGL/, 'fallback-no-webgl.png');
    await page.finish('no WebGL (the refused context is expected)');
  } finally { await browser.close(); }
}

async function main() {
  const unknown = ONLY.filter(part => !PARTS.includes(part));
  if (unknown.length) { console.error(`unknown part ${unknown.join(', ')}; the parts are ${PARTS.join(', ')}`); return 1; }
  for (const file of [SOURCE, SINGLE_FILE, path.join(SERVED_DIR, 'index.html'), path.join(SERVED_DIR, 'data', 'meta.json')]) {
    if (!fs.existsSync(file)) { console.error(`missing ${file}\nrun export_map_data.py and build_page.py first`); return 1; }
  }
  const source = fs.readFileSync(SOURCE, 'utf8').replace(/\r\n/g, '\n');
  const meta = assembleMeta(JSON.parse(fs.readFileSync(path.join(SERVED_DIR, 'data', 'meta.json'), 'utf8')));
  fs.mkdirSync(SHOTS_DIR, { recursive: true });
  // A whole run starts with an empty folder; a run of some parts leaves the others' screenshots alone.
  if (!ONLY.length) for (const name of fs.readdirSync(SHOTS_DIR)) if (name.endsWith('.png')) fs.rmSync(path.join(SHOTS_DIR, name));

  section('Built files');
  check('outputs/dallas-map/index.html is the current page source', fs.readFileSync(path.join(SERVED_DIR, 'index.html'), 'utf8') === source, 'run build_page.py after editing the page');
  const single = fs.readFileSync(SINGLE_FILE, 'utf8');
  check('the single file holds the four data tags', ['meta', 'context', 'network', 'reach'].every(name => single.split(`<script type="application/json" id="data-${name}">`).length === 2), `${(single.length / 1e6).toFixed(2)} MB`);
  const strip = text => text.replace(/<script type="application\/json" id="data-[a-z]+">[^]*?<\/script>\n?/g, '').replace(/<!-- inline-data:[^>]*-->\n?/, '');
  check('apart from the data, the single file is the current page source', strip(single) === strip(source));

  let browser;
  for (let attempt = 1; !browser; attempt++) {                // a second try covers a debugging port lost to another program
    try { browser = await Browser.launch(); }
    catch (error) {
      if (attempt === 2 || /did not start/.test(error.message)) { console.error(`\n${error.message}\nSet CHROME_PATH to a Chrome or Chromium executable.`); return 1; }
    }
  }
  console.log(`\n${browser.version}, ${SOFTWARE_GL ? 'software WebGL forced' : 'WebGL backend chosen by Chrome'}`);
  try {
    if (wanted('timings')) {
      section('Timings, unwatched pages');
      await timingChecks(browser, DESKTOP, `${DESKTOP.width}x${DESKTOP.height}`, 3);
      await timingChecks(browser, PHONE, `${PHONE.width}x${PHONE.height} phone emulation`, 2);
    }
    if (wanted('desktop')) await desktopChecks(browser, meta, source);
    if (wanted('basemaps')) await basemapChecks(browser, meta);
    if (wanted('phone')) await phoneChecks(browser, meta);
    if (wanted('served')) await servedChecks(browser, meta);
    if (wanted('fallback')) await fallbackChecks(browser, meta);
  } catch (error) {
    failures++;
    console.log(`  FAILED the run stopped: ${error.message}`);
  } finally {
    await browser.close();
  }
  try { if (wanted('fallback')) await noWebGlChecks(meta); }
  catch (error) { failures++; console.log(`  FAILED the run stopped: ${error.message}`); }

  if (timings.length) section('Timings');
  for (const line of timings) console.log(`  ${line}`);
  const shots = fs.readdirSync(SHOTS_DIR).filter(name => name.endsWith('.png')).sort();
  console.log(`\n${shots.length} screenshots in ${path.relative(ROOT, SHOTS_DIR).replaceAll(path.sep, '/')}/`);
  console.log(`\n${failures ? `${failures} check${failures === 1 ? '' : 's'} FAILED` : `All ${passes} checks passed`}${ONLY.length ? ` in ${ONLY.join(', ')}` : ''} (${((Date.now() - begun) / 1000).toFixed(0)} s)`);
  return failures ? 1 : 0;
}

main().then(code => { process.exitCode = code; }, error => { console.error(error); process.exitCode = 1; });

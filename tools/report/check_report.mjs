// Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
// SPDX-License-Identifier: BSD-2-Clause
// Opens outputs/dallas-report.html from disk in headless Chrome and checks it: no console error or uncaught
// exception from the report, all six figures loaded, no sideways scroll, the four graphs against graph-data.json
// (the drawn lines and bars, the labels, the reading line under the pointer and with the arrow keys, the tables),
// the appearance switch, the three map view buttons and the "Explore on the map" buttons (no reload, no history
// entry), the shield that keeps the wheel on the page until the map is clicked, the PDF link and the print layout.
// Saves screenshots to outputs/report-checks/ for a reader to look at. Node 24, no dependencies: the DevTools
// Protocol over WebSocket.
//
//   node tools/report/check_report.mjs                 (CHROME=<path> for another browser, REPORT=<path> for another report file)
//   node tools/report/check_report.mjs --published     checks docs/report/ over a local web server instead
//   node tools/report/check_report.mjs --only=phone    one screen size only (desktop, tablet, phone), so that runs can go side by side
import { spawn } from 'node:child_process';
import { createReadStream, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import { tmpdir } from 'node:os';
import { dirname, extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const PUBLISHED = process.argv.includes('--published');
const ONLY = (process.argv.find(argument => argument.startsWith('--only=')) || '').slice(7).split(',').filter(Boolean);
const REPORT = process.env.REPORT ? resolve(process.env.REPORT) : PUBLISHED ? join(ROOT, 'docs', 'report', 'index.html') : join(ROOT, 'outputs', 'dallas-report.html');
const GRAPHS = JSON.parse(readFileSync(join(ROOT, 'tools', 'report', 'graph-data.json'), 'utf8'));
const SHOTS = join(ROOT, 'outputs', 'report-checks');
const CHROME = [process.env.CHROME, 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe', '/usr/bin/google-chrome', '/usr/bin/chromium',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'].find(path => path && existsSync(path));
const VIEWPORTS = [
  { name: 'desktop', width: 1440, height: 900, scale: 1, mobile: false },
  { name: 'tablet', width: 834, height: 860, scale: 2, mobile: false },
  { name: 'phone', width: 390, height: 844, scale: 3, mobile: true },
];
const VIEWS = ['fire-stations', 'bridge-closure', 'drive-time'];
// Hosts the embedded map loads from; their messages belong to the map, not to the report.
const MAP_HOSTS = /cdnjs\.cloudflare\.com|openfreemap\.org|nationalmap\.gov|dallas-drive-time-map\.html|127\.0\.0\.1:\d+\/index\.html/;
let address = pathToFileURL(REPORT).href;

const results = [];
const check = (name, ok, detail = '') => { results.push({ name, ok: !!ok, detail }); console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  (' + detail + ')' : ''}`); };
const pause = ms => new Promise(done => setTimeout(done, ms));

function serve(folder) {
  const types = { '.html': 'text/html; charset=utf-8', '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpeg', '.pdf': 'application/pdf' };
  const server = http.createServer((request, response) => {
    let path = normalize(decodeURIComponent(new URL(request.url, 'http://localhost').pathname)).replace(/^[/\\]+/, '');
    if (!path || /[/\\]$/.test(path)) path += 'index.html';
    const file = join(folder, path);
    if (!file.startsWith(folder) || !existsSync(file) || !statSync(file).isFile()) { response.writeHead(404).end(); return; }
    response.writeHead(200, { 'Content-Type': types[extname(file)] || 'application/octet-stream' });
    if (request.method === 'HEAD') response.end(); else createReadStream(file).pipe(response);
  });
  return new Promise(done => server.listen(0, '127.0.0.1', () => done(server)));
}

function freePort() {
  return new Promise((done, fail) => {
    const server = net.createServer();
    server.once('error', fail);
    server.listen(0, '127.0.0.1', () => { const { port } = server.address(); server.close(() => done(port)); });
  });
}

class Session {
  constructor(url) { this.url = url; this.next = 0; this.waiting = new Map(); this.handlers = new Set(); }
  open() {
    this.socket = new WebSocket(this.url);
    this.socket.onmessage = event => {
      const message = JSON.parse(event.data);
      if (message.id && this.waiting.has(message.id)) {
        const { done, fail, method } = this.waiting.get(message.id);
        this.waiting.delete(message.id);
        if (message.error) fail(new Error(method + ': ' + message.error.message)); else done(message.result);
      } else if (message.method) for (const handler of this.handlers) handler(message);
    };
    return new Promise((done, fail) => { this.socket.onopen = done; this.socket.onerror = () => fail(new Error('DevTools socket failed')); });
  }
  send(method, params = {}) {
    const id = ++this.next;
    this.socket.send(JSON.stringify({ id, method, params }));
    return new Promise((done, fail) => this.waiting.set(id, { done, fail, method }));
  }
  on(handler) { this.handlers.add(handler); return () => this.handlers.delete(handler); }
  until(test, ms = 20000) {
    return new Promise((done, fail) => {
      const timer = setTimeout(() => { off(); fail(new Error('timed out waiting for an event')); }, ms);
      const off = this.on(message => { if (test(message)) { clearTimeout(timer); off(); done(message); } });
    });
  }
  close() { try { this.socket.close(); } catch { /* closing anyway */ } }
}

async function main() {
  if (!existsSync(REPORT)) throw new Error(PUBLISHED ? 'docs/report/index.html not found: run tools/report/publish_report.py first' : 'outputs/dallas-report.html not found: run tools/report/build_report.py first');
  const unknown = ONLY.filter(name => !VIEWPORTS.some(viewport => viewport.name === name));
  if (unknown.length) throw new Error(`unknown screen size ${unknown.join(', ')}`);
  const server = PUBLISHED ? await serve(join(ROOT, 'docs')) : null;
  if (server) address = `http://127.0.0.1:${server.address().port}/report/index.html`;
  if (!CHROME) throw new Error('Chrome not found: set CHROME to its path');
  mkdirSync(SHOTS, { recursive: true });
  const profile = mkdtempSync(join(tmpdir(), 'report-check-'));
  const port = await freePort();
  const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    '--no-first-run', '--no-default-browser-check', '--hide-scrollbars', '--mute-audio', 'about:blank'], { stdio: 'ignore' });
  try {
    let page = null;
    for (let tries = 0; tries < 100 && !page; tries++) {
      try { page = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(target => target.type === 'page'); }
      catch { await pause(100); }
    }
    if (!page) throw new Error('Chrome did not open a page');
    const cdp = new Session(page.webSocketDebuggerUrl);
    await cdp.open();
    for (const viewport of VIEWPORTS) if (!ONLY.length || ONLY.includes(viewport.name)) await checkViewport(cdp, viewport);
    cdp.close();
  } finally {
    chrome.kill();
    if (server) server.close();
    await pause(500);
    try { rmSync(profile, { recursive: true, force: true }); } catch { /* the temporary profile can stay */ }
  }
}

async function checkViewport(cdp, viewport) {
  const tag = viewport.name;
  const errors = [], contexts = new Map();
  let mainFrame = null;
  const off = cdp.on(({ method, params }) => {
    if (method === 'Runtime.executionContextCreated' && params.context.auxData?.isDefault) contexts.set(params.context.auxData.frameId, params.context.id);
    if (method === 'Runtime.exceptionThrown') {
      const d = params.exceptionDetails;
      if (contextFrame(contexts, d.executionContextId) === mainFrame && !MAP_HOSTS.test(d.url || '')) errors.push('exception: ' + (d.exception?.description || d.text));
    }
    if (method === 'Runtime.consoleAPICalled' && params.type === 'error' && contextFrame(contexts, params.executionContextId) === mainFrame) {
      errors.push('console: ' + params.args.map(arg => arg.value ?? arg.description).join(' '));
    }
    if (method === 'Log.entryAdded' && params.entry.level === 'error' && !MAP_HOSTS.test(params.entry.url || '')) {
      errors.push('log: ' + params.entry.text + ' ' + (params.entry.url || ''));
    }
  });
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('Log.enable');
  await cdp.send('Emulation.setDeviceMetricsOverride', { width: viewport.width, height: viewport.height, deviceScaleFactor: viewport.scale, mobile: viewport.mobile });
  await cdp.send('Emulation.setTouchEmulationEnabled', viewport.mobile ? { enabled: true, maxTouchPoints: 5 } : { enabled: false });
  await cdp.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }, { name: 'prefers-reduced-motion', value: 'reduce' }] });
  const loaded = cdp.until(message => message.method === 'Page.loadEventFired', 30000);
  const { frameId } = await cdp.send('Page.navigate', { url: address });
  mainFrame = frameId;
  await loaded;
  // A fresh profile per run: start from Auto.
  await evaluate(cdp, "localStorage.removeItem('dallas-map-appearance'); document.getElementById('appearance-auto').click(); document.fonts.ready.then(() => true)");

  const sideways = await evaluate(cdp, 'document.documentElement.scrollWidth - document.documentElement.clientWidth');
  check(`${tag}: no sideways scroll`, sideways <= 0, `${sideways} px`);
  await shot(cdp, `${tag}-top`, 0);
  const images = await evaluate(cdp, `(async () => {
    const images = [...document.querySelectorAll('.figure img')];
    for (const image of images) {
      image.scrollIntoView({ block: 'center', behavior: 'instant' });
      if (!image.complete) await new Promise(done => { image.addEventListener('load', done, { once: true }); image.addEventListener('error', done, { once: true }); setTimeout(done, 15000); });
    }
    return images.map(image => image.naturalWidth);
  })()`);
  check(`${tag}: all six figures loaded`, images.length === 6 && images.every(width => width > 0), images.join(', '));
  if (tag === 'desktop') await shot(cdp, `${tag}-findings`, "document.getElementById('findings').getBoundingClientRect().top + scrollY - 16");
  await shotElement(cdp, `${tag}-figure`, 'figure-04');
  await checkGraphs(cdp, tag, viewport);
  const credit = await evaluate(cdp, `(() => { const seen = element => !!element && element.checkVisibility() && element.getBoundingClientRect().right <= innerWidth, all = selector => [...document.querySelectorAll(selector)];
    return { byline: seen(document.querySelector('.masthead .byline')) && document.querySelector('.masthead .byline').textContent, graphs: all('.graph-credit').filter(line => seen(line) && line.textContent.includes('Esad Kopru')).length,
      section: document.querySelector('#credit').innerText, links: all('#credit a').map(link => link.href), foot: document.querySelector('.page-foot').innerText }; })()`);
  check(`${tag}: the author is named under the title, under each graph, with the reuse terms and at the end`, credit.byline === 'By Esad Kopru' && credit.graphs === 4 && credit.section.includes('© 2026 Esad Kopru. You may quote')
    && credit.section.includes('Cite this report as: Kopru, Esad (2026).') && credit.links.join(' ') === 'https://creativecommons.org/licenses/by/4.0/ https://github.com/efkopru/postgres-routing-network/blob/main/CREDITS.md' && credit.foot.startsWith('© 2026 Esad Kopru.'), `${credit.graphs} graphs, foot "${credit.foot}"`);
  const pdf = await evaluate(cdp, `(async () => { const link = [...document.querySelectorAll('.links a')].find(a => /\\.pdf$/.test(a.getAttribute('href'))); if (!link) return 'no link';
    if (location.protocol === 'file:') return link.getAttribute('href'); const answer = await fetch(link.href, { method: 'HEAD' }); return link.getAttribute('href') + ' ' + answer.status; })()`);
  check(`${tag}: the PDF link leads to the PDF`, PUBLISHED ? pdf === 'dallas-road-network-report.pdf 200' : pdf === 'dallas-road-network-report.pdf' && existsSync(join(dirname(REPORT), pdf)), pdf);

  // Appearance: Light, Dark, and Auto under an emulated system setting.
  const theme = async value => { await evaluate(cdp, `document.getElementById('appearance-${value}').click()`); return evaluate(cdp, 'document.documentElement.dataset.theme'); };
  const scheme = value => cdp.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value }, { name: 'prefers-reduced-motion', value: 'reduce' }] });
  const light = await theme('light'), dark = await theme('dark');
  await scheme('dark'); const autoDark = await theme('auto');
  await scheme('light'); await pause(100); const autoLight = await evaluate(cdp, 'document.documentElement.dataset.theme');
  check(`${tag}: appearance switches`, light === 'light' && dark === 'dark' && autoDark === 'dark' && autoLight === 'light',
    `light=${light} dark=${dark} auto(dark system)=${autoDark} auto(light system)=${autoLight}`);
  const stored = await evaluate(cdp, "localStorage.getItem('dallas-map-appearance')");
  check(`${tag}: appearance stored under the map's key`, stored === 'auto', String(stored));

  // The map: scroll to it, wait for the frame and the map inside it.
  await evaluate(cdp, "window.scrollTo({ top: document.getElementById('map').getBoundingClientRect().top + scrollY - 8, behavior: 'instant' })");
  const child = await waitFor(async () => (await cdp.send('Page.getFrameTree')).frameTree.childFrames?.[0]?.frame, 20000);
  const ready = child && await waitFor(async () => {
    const id = contexts.get(child.id);
    return id && await evaluate(cdp, 'window.__dallasMap && window.__dallasMap.ready ? window.__dallasMap.ready.then(() => true) : false', id);
  }, 40000);
  check(`${tag}: the embedded map loads`, !!ready, child ? child.url.split('/').pop() + (child.urlFragment || '') : 'no frame');
  if (ready) await pause(2500);   // basemap tiles
  if (tag !== 'tablet') await shot(cdp, `${tag}-map`, null);

  // View buttons and the figures' "Explore on the map" buttons: each one switches the map by its address
  // fragment alone, without reloading it and without adding to the browser history.
  if (ready) {
    const switchTo = async (selector, view) => {
      await evaluate(cdp, `document.querySelector('${selector}').click()`);
      const frame = await waitFor(async () => {
        const f = (await cdp.send('Page.getFrameTree')).frameTree.childFrames?.[0]?.frame;
        return f && f.urlFragment === '#' + view ? f : null;
      }, 5000);
      const mapView = await waitFor(async () => { const id = contexts.get(child.id); return id && (await evaluate(cdp, 'window.__dallasMap.view', id)) === view ? view : null; }, 5000);
      return { ok: !!(frame && mapView), text: `${view}: ${frame ? frame.urlFragment : 'hash unchanged'}, map ${mapView || 'did not switch'}` };
    };
    let reloads = 0;
    const offNav = cdp.on(({ method, params }) => { if (method === 'Page.frameNavigated' && params.frame.parentId) reloads++; });
    const historyBefore = await evaluate(cdp, 'history.length');
    const seen = [];
    for (const view of VIEWS) {
      const result = await switchTo(`[data-map-view="${view}"]`, view);
      seen.push(result.text);
      if (!result.ok) reloads += 100;
    }
    const historyAfter = await evaluate(cdp, 'history.length');
    check(`${tag}: view buttons switch the map by its hash, no reload, no history entry`, reloads === 0 && historyAfter === historyBefore,
      seen.join('; ') + `; history ${historyBefore} -> ${historyAfter}`);
    const explored = [];
    let exploreOk = true;
    for (const view of ['bridge-closure', 'fire-stations', 'drive-time']) {
      await evaluate(cdp, 'window.scrollTo({ top: 0, behavior: \'instant\' })');
      const result = await switchTo(`[data-explore="${view}"]`, view);
      await pause(300);
      const top = await evaluate(cdp, "Math.round(document.getElementById('map').getBoundingClientRect().top)");
      const focused = await evaluate(cdp, 'document.activeElement && document.activeElement.getAttribute(\'data-map-view\')');
      explored.push(`${result.text}, map section top ${top} px, focus ${focused}`);
      if (!result.ok || Math.abs(top - 16) > 4 || focused !== view) exploreOk = false;
    }
    offNav();
    const historyExplore = await evaluate(cdp, 'history.length');
    check(`${tag}: "Explore on the map" scrolls to the map and switches its view`, exploreOk && reloads === 0 && historyExplore === historyBefore,
      explored.join('; ') + `; history ${historyBefore} -> ${historyExplore}`);
  }

  // The shield: the wheel scrolls the page until the map is clicked, then reaches the map.
  if (!viewport.mobile) {
    await evaluate(cdp, "window.scrollTo({ top: document.getElementById('map-box').getBoundingClientRect().top + scrollY - 40, behavior: 'instant' })");
    const box = await evaluate(cdp, "(() => { const r = document.getElementById('map-box').getBoundingClientRect(); return { x: r.left + r.width * 0.7, y: r.top + Math.min(r.height, innerHeight - r.top) / 2 }; })()");
    const wheel = async () => {
      const before = await evaluate(cdp, 'scrollY');
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: box.x, y: box.y });
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseWheel', x: box.x, y: box.y, deltaX: 0, deltaY: 240 });
      await pause(600);
      return (await evaluate(cdp, 'scrollY')) - before;
    };
    const blocked = await wheel();
    await evaluate(cdp, "window.scrollTo({ top: document.getElementById('map-box').getBoundingClientRect().top + scrollY - 40, behavior: 'instant' })");
    for (const type of ['mousePressed', 'mouseReleased']) await cdp.send('Input.dispatchMouseEvent', { type, x: box.x, y: box.y, button: 'left', clickCount: 1 });
    await pause(200);
    const off = await evaluate(cdp, "document.getElementById('map-shield').classList.contains('off')");
    const passed = await wheel();
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 4, y: 4 });
    await pause(200);
    const back = !(await evaluate(cdp, "document.getElementById('map-shield').classList.contains('off')"));
    check(`${tag}: the shield keeps the wheel on the page until a click`, blocked > 0 && off && passed === 0 && back,
      `page scrolled ${blocked} px before the click, ${passed} px after it; shield back after leaving: ${back}`);
  }

  if (tag === 'desktop') {
    await theme('dark');
    // A loaded map is reloaded so that it picks up the stored appearance.
    if (ready) {
      const fresh = await waitFor(async () => {
        const f = (await cdp.send('Page.getFrameTree')).frameTree.childFrames?.[0]?.frame;
        const id = f && f.id !== child.id && contexts.get(f.id);
        return id && await evaluate(cdp, 'window.__dallasMap && window.__dallasMap.ready ? window.__dallasMap.ready.then(() => document.documentElement.dataset.theme) : null', id);
      }, 40000);
      check(`${tag}: the embedded map follows a change of appearance`, fresh === 'dark', `map theme after Dark: ${fresh}`);
    }
    await pause(300);
    await shot(cdp, `${tag}-dark`, 0);
    await shot(cdp, `${tag}-dark-findings`, "document.getElementById('findings').getBoundingClientRect().top + scrollY - 16");
    await shotElement(cdp, `${tag}-dark-figure`, 'figure-05');
    if (ready) {
      await evaluate(cdp, "window.scrollTo({ top: document.getElementById('map').getBoundingClientRect().top + scrollY - 8, behavior: 'instant' })");
      await pause(2500);   // basemap tiles
      await shot(cdp, `${tag}-dark-map`, null);
    }
    await theme('auto');

    // The section link to the method opens it.
    const opened = await evaluate(cdp, "(() => { const d = document.querySelector('details.method'); d.open = false; document.querySelector('.toc a[href=\"#method\"]').click(); return d.open; })()");
    check(`${tag}: the Method link opens the method`, opened === true, `open after the link: ${opened}`);
    await evaluate(cdp, "document.querySelector('details.method').open = false; history.replaceState(null, '', location.pathname)");

    // Print: the closed method prints its text, the map is replaced by one line, the controls are hidden.
    await cdp.send('Emulation.setEmulatedMedia', { media: 'print', features: [{ name: 'prefers-color-scheme', value: 'light' }] });
    await pause(300);
    const print = await evaluate(cdp, `(() => {
      const shown = selector => [...document.querySelectorAll(selector)].some(element => element.getClientRects().length > 0 && element.getBoundingClientRect().height > 0);
      return { method: shown('.method-body p'), map: shown('.map-box'), line: shown('#map .print-only'), controls: shown('.appearance, .toc, [data-explore]') };
    })()`);
    check(`${tag}: print shows the method text and the map line, hides the map and the controls`,
      print.method && !print.map && print.line && !print.controls, JSON.stringify(print));
    await shotElement(cdp, `${tag}-print-method`, 'method');
    await cdp.send('Emulation.setEmulatedMedia', { media: '', features: [{ name: 'prefers-color-scheme', value: 'light' }, { name: 'prefers-reduced-motion', value: 'reduce' }] });
  }
  if (tag === 'phone') {
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 320, height: 640, deviceScaleFactor: 2, mobile: true });
    await pause(300);
    const narrow = await evaluate(cdp, 'document.documentElement.scrollWidth - document.documentElement.clientWidth');
    check(`${tag} at 320 px: no sideways scroll`, narrow <= 0, `${narrow} px`);
  }
  check(`${tag}: no console error or uncaught exception from the report`, errors.length === 0, errors.join(' | '));
  off();
}

// The graphs against the numbers they are drawn from: every point of the lines, the ends of the bars, the labels, the
// reading line under the pointer and with the arrow keys, and the tables.
async function checkGraphs(cdp, tag, viewport) {
  const MILE = 1609.344, { reach, stations, classes } = GRAPHS, half = reach.open.meters.length >> 1;
  await shotElement(cdp, `${tag}-graphs`, 'graphs');
  const drawn = await evaluate(cdp, `(() => {
    const plot = name => { const box = document.querySelector('[data-graph="' + name + '"] .box'), frame = box.getBoundingClientRect();
      const ticks = [...document.querySelectorAll('[data-graph="' + name + '"] .y-axis .tick')].map(tick => ({ value: parseFloat(tick.textContent.replace(/,/g, '')), at: parseFloat(tick.style.bottom) }));
      return { ticks, lines: [...box.querySelectorAll('.line')].reverse().map(path => path.getAttribute('d').slice(1).split(' L').map(point => 100 - Number(point.split(',')[1]))),
        ends: [...box.querySelectorAll('.end-text')].map(end => ({ text: end.textContent, top: end.getBoundingClientRect().top, bottom: end.getBoundingClientRect().bottom, right: end.getBoundingClientRect().right })), frame: { x: frame.left, y: frame.top + scrollY, width: frame.width, height: frame.height } }; };
    const bars = id => [...document.querySelectorAll('#graph-' + id + ' .bar-row')].map(row => { const scale = row.querySelector('.bar').getBoundingClientRect().width; return { name: row.querySelector('.bar-name').textContent, value: row.querySelector('.bar-value').textContent, parts: [...row.querySelectorAll('.bar i')].map(part => parseFloat(part.style.width)), tip: row.dataset.tip }; });
    const table = id => [...document.querySelectorAll('#graph-' + id + ' tbody tr')].map(row => [...row.cells].map(cell => cell.textContent));
    return { reach: plot('reach'), stations: plot('stations'), classes: bars('classes'), speeds: bars('speeds'), tables: { reach: table('reach'), stations: table('stations'), classes: table('classes'), speeds: table('speeds') }, width: document.documentElement.clientWidth };
  })()`);
  // A line's scale is read off the axis: the label of a tick and its height give the value of a height.
  const lineOff = (graph, line, values) => { const top = graph.ticks.at(-1), perUnit = top.at / top.value; return Math.max(...values.map((value, k) => Math.abs(line[k] - value * perUnit))); };
  const offs = [lineOff(drawn.reach, drawn.reach.lines[0], reach.open.meters.map(m => m / MILE)), lineOff(drawn.reach, drawn.reach.lines[1], reach.closed.meters.map(m => m / MILE)),
    lineOff(drawn.stations, drawn.stations.lines[0], stations.meters.map(m => m / stations.total.meters * 100))];
  check(`${tag}: the lines pass through every value on the scale their axis shows`, offs.every(off => off < 0.02) && drawn.reach.lines.every(line => line.length === reach.open.meters.length), `largest gap ${Math.max(...offs).toFixed(3)}% of the graph's height, ${reach.open.meters.length} points per line`);
  const ends = drawn.reach.ends;
  check(`${tag}: the lines' end labels show the last values, do not touch and stay on the page`, ends.map(end => end.text).join() === [reach.open.shown.at(-1), reach.closed.shown.at(-1)].join() && drawn.stations.ends[0].text === stations.share_shown.at(-1)
    && ends[0].bottom <= ends[1].top + 0.5 && [...ends, ...drawn.stations.ends].every(end => end.right <= drawn.width), ends.map(end => end.text).join(', '));
  const longest = Math.max(...classes.map(row => row.meters));
  const near = classes.every((row, i) => drawn.classes[i].name === row.label && drawn.classes[i].value === row.within.share_shown && Math.abs(drawn.classes[i].parts[0] - row.within.share * 100) < 0.01 && Math.abs(drawn.classes[i].parts[0] + drawn.classes[i].parts[1] - 100) < 0.01 && drawn.classes[i].tip.includes(row.within.shown));
  const posted = classes.every((row, i) => drawn.speeds[i].name === row.label && drawn.speeds[i].value === row.posted.share_shown && Math.abs(drawn.speeds[i].parts[0] - row.posted.meters / longest * 100) < 0.01 && Math.abs(drawn.speeds[i].parts[1] - row.default.meters / longest * 100) < 0.01);
  check(`${tag}: the bars have the lengths and labels of their classes`, near && posted, `${classes.length} classes, twice`);
  const perMinute = 60 / reach.step_seconds, minutes = [...Array(reach.budget_seconds / 60 + 1).keys()];
  check(`${tag}: the tables hold the same numbers`, JSON.stringify(drawn.tables) === JSON.stringify({
    reach: minutes.map(m => [String(m), reach.open.shown[m * perMinute], reach.closed.shown[m * perMinute], reach.lost_shown[m * perMinute]]),
    stations: minutes.map(m => [String(m), stations.share_shown[m * perMinute], stations.shown[m * perMinute], stations.beyond_shown[m * perMinute]]),
    classes: classes.map(row => [row.label, row.shown, row.within.shown, row.within.share_shown]), speeds: classes.map(row => [row.label, row.shown, row.posted.shown, row.posted.share_shown]) }));

  // The reading line: a pointer in the middle of the graph reads 4:00, and the arrow keys move it.
  const tip = name => evaluate(cdp, `(() => { const box = document.querySelector('[data-graph="${name}"] .box'), tip = box.querySelector('.tip'), shape = tip.getBoundingClientRect(); return getComputedStyle(tip).display !== 'none' ? { text: tip.innerText.replace(/\\s+/g, ' ').trim(), left: shape.left, right: shape.right } : null; })()`);
  await evaluate(cdp, "document.querySelector('[data-graph=\"reach\"]').scrollIntoView({ block: 'center', behavior: 'instant' })");
  const middle = await evaluate(cdp, "(() => { const r = document.querySelector('[data-graph=\"reach\"] .box').getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()");
  if (viewport.mobile) await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [middle] });
  else await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: middle.x, y: middle.y });
  await pause(150);
  const read = await tip('reach'), expected = ['4:00', reach.open.shown[half], reach.closed.shown[half], reach.lost_shown[half]];
  check(`${tag}: the reading line shows every value at the pointer`, !!read && expected.every(text => read.text.includes(text)) && read.left >= 0 && read.right <= drawn.width, read ? read.text : 'no reading');
  if (!viewport.mobile) await shotElement(cdp, `${tag}-graph-reading`, 'graph-reach');
  if (viewport.mobile) await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  else {
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: 4, y: 4 });
    await pause(100);
    const gone = await tip('reach');
    await evaluate(cdp, "document.querySelector('.numbers summary').focus()");
    for (const type of ['keyDown', 'keyUp']) await cdp.send('Input.dispatchKeyEvent', { type, key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9, modifiers: 8 });   // back to the graph before it
    for (const type of ['keyDown', 'keyUp']) await cdp.send('Input.dispatchKeyEvent', { type, key: 'ArrowLeft', code: 'ArrowLeft', windowsVirtualKeyCode: 37 });
    const keyed = await tip('reach');
    await evaluate(cdp, 'document.activeElement.blur()');
    check(`${tag}: the reading line leaves with the pointer and moves with the arrow keys`, gone === null && !!keyed && keyed.text.includes(reach.open.shown[half - 1]) && (await tip('reach')) === null, keyed ? keyed.text : 'no reading after an arrow key');
  }
}

function contextFrame(contexts, id) {
  for (const [frame, context] of contexts) if (context === id) return frame;
  return null;
}

async function evaluate(cdp, expression, contextId) {
  const params = { expression, awaitPromise: true, returnByValue: true };
  if (contextId) params.contextId = contextId;
  const { result, exceptionDetails } = await cdp.send('Runtime.evaluate', params);
  if (exceptionDetails) throw new Error('evaluate failed: ' + (exceptionDetails.exception?.description || exceptionDetails.text));
  return result.value;
}

async function waitFor(probe, ms) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try { const value = await probe(); if (value) return value; } catch { /* not yet */ }
    await pause(200);
  }
  return null;
}

async function shot(cdp, name, top) {
  if (top !== null) await evaluate(cdp, `window.scrollTo({ top: ${top}, behavior: 'instant' })`);
  await pause(250);
  const { data } = await cdp.send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(SHOTS, (PUBLISHED ? 'published-' : '') + name + '.png'), Buffer.from(data, 'base64'));
}

// The whole of one element, beyond the viewport if need be.
async function shotElement(cdp, name, id) {
  await evaluate(cdp, `document.getElementById('${id}').scrollIntoView({ block: 'start', behavior: 'instant' })`);
  await pause(250);
  const box = await evaluate(cdp, `(() => { const r = document.getElementById('${id}').getBoundingClientRect(); return { x: r.left + scrollX, y: r.top + scrollY, width: r.width, height: r.height }; })()`);
  const pad = 16;
  const clip = { x: Math.max(0, box.x - pad), y: Math.max(0, box.y - pad), width: box.width + 2 * pad, height: box.height + 2 * pad, scale: 1 };
  const { data } = await cdp.send('Page.captureScreenshot', { format: 'png', clip, captureBeyondViewport: true });
  writeFileSync(join(SHOTS, (PUBLISHED ? 'published-' : '') + name + '.png'), Buffer.from(data, 'base64'));
}

main().then(() => {
  const failed = results.filter(result => !result.ok).length;
  console.log(`\n${results.length - failed} passed, ${failed} failed${PUBLISHED ? ', published copy' : ''}${ONLY.length ? ', ' + ONLY.join(', ') : ''}; screenshots in outputs/report-checks/`);
  process.exit(failed ? 1 : 0);
}, error => { console.error('check_report: ' + error.message); process.exit(2); });

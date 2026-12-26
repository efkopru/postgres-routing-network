// Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
// SPDX-License-Identifier: BSD-2-Clause
// Prints the published report, docs/report/index.html, to docs/report/dallas-road-network-report.pdf.
// Node 24 and Chrome, no dependencies: the DevTools Protocol over WebSocket. Run publish_report.py first.
//
//   node tools/report/print_report.mjs           (CHROME=<path> for another browser)
//   node tools/report/print_report.mjs --map     takes the picture of the interactive map again as well
//
// The page's own print styles set the paper (US Letter on its side), the page numbers and what is left out. Before
// printing, this script opens the numbers of each graph and the method, replaces the six PNG figures by JPEG copies
// of the same size (a PNG would swell the file), and gives every link its public address, so that no local path or
// address reaches the file. The picture of the map is taken from docs/index.html in its drive-time view; it stays
// as it is unless it is missing or --map asks for a new one, because the basemap's tiles change from day to day.
// The run ends with an error when a local address or a user name is found anywhere in the PDF.
// The browser names no author in a PDF or a picture, so the author's credit (tools/credit.xmp) is written into both.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createReadStream, existsSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import { homedir, tmpdir, userInfo } from 'node:os';
import { basename, dirname, extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { inflateSync } from 'node:zlib';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const DOCS = join(ROOT, 'docs'), REPORT = join(DOCS, 'report');
const PAGE = join(REPORT, 'index.html'), PDF = join(REPORT, 'dallas-road-network-report.pdf'), RECORD = join(REPORT, 'report.json');
const PICTURE = join(REPORT, 'figures', 'interactive-map.jpg');
const PUBLIC = 'https://efkopru.github.io/postgres-routing-network/';
const CHROME = [process.env.CHROME, 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe', '/usr/bin/google-chrome', '/usr/bin/chromium',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'].find(path => path && existsSync(path));
const CREDIT = readFileSync(join(ROOT, 'tools', 'credit.xmp'), 'utf8'), AUTHOR = /<dc:creator><rdf:Seq><rdf:li>([^<]+)</.exec(CREDIT)[1];
const FIGURE_QUALITY = 0.9, PICTURE_QUALITY = 90;
const TYPES = { '.html': 'text/html; charset=utf-8', '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpeg' };
const COMMAND_LIMIT_MS = 30000;     // a browser command that takes longer ends the run
const pause = ms => new Promise(done => setTimeout(done, ms));
const sha256 = data => createHash('sha256').update(data).digest('hex');

function serve(folder) {
  const server = http.createServer((request, response) => {
    let path = normalize(decodeURIComponent(new URL(request.url, 'http://localhost').pathname)).replace(/^[/\\]+/, '');
    if (!path || /[/\\]$/.test(path)) path += 'index.html';
    const file = join(folder, path);
    if (!file.startsWith(folder) || !existsSync(file) || !statSync(file).isFile()) { response.writeHead(404).end(); return; }
    response.writeHead(200, { 'Content-Type': TYPES[extname(file)] || 'application/octet-stream' });
    createReadStream(file).pipe(response);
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

async function connect(port) {
  let target = null;
  for (let tries = 0; tries < 150 && !target; tries++) {
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(one => one.type === 'page'); }
    catch { await pause(100); }
  }
  if (!target) throw new Error('Chrome did not open a page');
  const socket = new WebSocket(target.webSocketDebuggerUrl), waiting = new Map();
  let next = 0;
  socket.onmessage = event => {
    const message = JSON.parse(event.data), wait = message.id && waiting.get(message.id);
    if (!wait) return;
    waiting.delete(message.id);
    if (message.error) wait.fail(new Error(message.error.message)); else wait.done(message.result);
  };
  await new Promise((done, fail) => { socket.onopen = done; socket.onerror = () => fail(new Error('DevTools socket failed')); });
  const send = (method, params = {}) => new Promise((done, fail) => {
    const id = ++next, timer = setTimeout(() => { waiting.delete(id); fail(new Error(`${method} did not finish in ${COMMAND_LIMIT_MS / 1000} s`)); }, COMMAND_LIMIT_MS);
    waiting.set(id, { done: value => { clearTimeout(timer); done(value); }, fail: error => { clearTimeout(timer); fail(error); } });
    socket.send(JSON.stringify({ id, method, params }));
  });
  const run = async expression => {
    const { result, exceptionDetails } = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
    return result.value;
  };
  const open = async url => {
    await send('Page.navigate', { url });
    for (let tries = 0; tries < 300; tries++) { await pause(100); if (await run(`location.href === ${JSON.stringify(url)} && document.readyState === 'complete'`).catch(() => false)) return; }
    throw new Error(`${url} did not load`);
  };
  return { send, run, open, close: () => socket.close() };
}

async function takePicture(page, site) {
  await page.send('Emulation.setDeviceMetricsOverride', { width: 1600, height: 900, deviceScaleFactor: 2, mobile: false });
  await page.open(`${site}index.html#drive-time`);
  await page.run('window.__dallasMap.ready.then(() => document.fonts.ready).then(() => true)');
  if (await page.run('window.__dallasMap.basemapMode') !== 'tiles') throw new Error('the basemap did not load, so the picture of the map would lack it; try again');
  await pause(3000);
  const { data } = await page.send('Page.captureScreenshot', { format: 'jpeg', quality: PICTURE_QUALITY });
  writeFileSync(PICTURE, creditedJpeg(Buffer.from(data, 'base64'), 'Dallas Drive-Time Map'));
  console.log(`wrote docs/report/figures/${basename(PICTURE)} (${statSync(PICTURE).size.toLocaleString('en-US')} bytes)`);
}

// The credit as an XMP packet, the block that picture software, PDF readers and search engines read.
const packet = title => Buffer.from(CREDIT.replace('{{title}}', title.replace(/&/g, '&amp;').replace(/</g, '&lt;')), 'utf8');

function creditedJpeg(jpeg, title) {
  const body = Buffer.concat([Buffer.from('http://ns.adobe.com/xap/1.0/\0', 'latin1'), packet(title)]), head = Buffer.alloc(4);
  head.writeUInt16BE(0xffe1, 0); head.writeUInt16BE(body.length + 2, 2);
  const at = jpeg.readUInt16BE(2) === 0xffe0 ? 4 + jpeg.readUInt16BE(4) : 2;      // after the JFIF header, which comes first
  return Buffer.concat([jpeg.subarray(0, at), head, body, jpeg.subarray(at)]);
}

// Adds the author and the packet to a PDF the way the format provides for: new versions of two objects and one new
// object after the end of the file, with a cross-reference table that points back to the first one.
function creditedPdf(pdf) {
  const trailer = /trailer\s*<<\/Size (\d+)\s*\/Root (\d+) 0 R\s*\/Info (\d+) 0 R>>\s*startxref\s+(\d+)\s+%%EOF\s*$/.exec(pdf.toString('latin1', Math.max(0, pdf.length - 2048)));
  if (!trailer) throw new Error('the PDF does not end as expected, so the author could not be added; nothing written');
  const [size, root, info, start] = trailer.slice(1).map(Number);
  const dictionary = number => {
    const at = pdf.indexOf(`\n${number} 0 obj\n<<`), end = pdf.indexOf('>>\nendobj', at);
    if (at < 0 || end < 0) throw new Error(`object ${number} of the PDF was not found; nothing written`);
    return pdf.toString('latin1', pdf.indexOf('<<', at), end);
  };
  const facts = dictionary(info), title = /\/Title \(([^()\\]+)\)/.exec(facts)?.[1], xmp = packet(title || 'Dallas road network report');
  const objects = [
    [info, Buffer.from(`${facts}\n/Author (${AUTHOR})>>`, 'latin1')],
    [root, Buffer.from(`${dictionary(root)}\n/Metadata ${size} 0 R>>`, 'latin1')],
    [size, Buffer.concat([Buffer.from(`<</Type /Metadata\n/Subtype /XML\n/Length ${xmp.length}>>\nstream\n`, 'latin1'), xmp, Buffer.from('\nendstream', 'latin1')])],
  ].sort((one, other) => one[0] - other[0]);
  const parts = [pdf, Buffer.from('\n', 'latin1')], table = [];
  let at = pdf.length + 1;
  for (const [number, body] of objects) {
    const object = Buffer.concat([Buffer.from(`${number} 0 obj\n`, 'latin1'), body, Buffer.from('\nendobj\n', 'latin1')]);
    table.push(`${number} 1\n${String(at).padStart(10, '0')} 00000 n \n`);
    parts.push(object); at += object.length;
  }
  parts.push(Buffer.from(`xref\n${table.join('')}trailer\n<</Size ${size + 1}\n/Root ${root} 0 R\n/Info ${info} 0 R\n/Prev ${start}>>\nstartxref\n${at}\n%%EOF\n`, 'latin1'));
  return Buffer.concat(parts);
}

// Runs in the page, right before it is printed.
const PREPARE = (publicPage, quality) => `(async () => {
  document.getElementById('map-frame').remove();
  for (const block of document.querySelectorAll('details')) block.open = true;
  const pictures = [...document.querySelectorAll('.figure img, .map-picture img')];
  for (const image of pictures) { image.loading = 'eager'; await image.decode(); }
  for (const image of pictures) {
    if (!/\\.png$/.test(image.src)) continue;
    const canvas = document.createElement('canvas');
    canvas.width = image.naturalWidth; canvas.height = image.naturalHeight;
    const context = canvas.getContext('2d');
    context.fillStyle = '#ffffff'; context.fillRect(0, 0, canvas.width, canvas.height); context.drawImage(image, 0, 0);
    image.src = canvas.toDataURL('image/jpeg', ${quality});
    await image.decode();
  }
  for (const link of document.querySelectorAll('a[href]')) {
    const href = link.getAttribute('href');
    if (!href.startsWith('#')) link.setAttribute('href', new URL(href, ${JSON.stringify(publicPage)}).href);
  }
  await document.fonts.ready;
  return { fonts: [...document.fonts].filter(font => font.status === 'loaded').map(font => font.family.replace(/"/g, '')), pictures: pictures.map(image => image.naturalWidth) };
})()`;

// The PDF's text as far as it can be read without a PDF library: the plain objects and every deflated stream.
function readable(pdf) {
  const parts = [pdf.toString('latin1')];
  let at = 0;
  while ((at = pdf.indexOf('stream', at)) >= 0) {
    if (pdf.toString('latin1', at - 3, at) === 'end') { at += 6; continue; }
    const start = pdf[at + 6] === 13 ? at + 8 : at + 7, end = pdf.indexOf('endstream', start);
    if (end < 0) break;
    try { parts.push(inflateSync(pdf.subarray(start, end)).toString('latin1')); } catch { /* a picture or a font */ }
    at = end + 9;
  }
  return parts.join('\n');
}

async function main() {
  if (!CHROME) throw new Error('Chrome not found: set CHROME to its path');
  if (!existsSync(PAGE) || !existsSync(RECORD)) throw new Error('docs/report/ is not built: run tools/report/publish_report.py first');
  const record = JSON.parse(readFileSync(RECORD, 'utf8')), printedFrom = sha256(readFileSync(PAGE));
  if (record.html_sha256 !== printedFrom) throw new Error('docs/report/index.html is not the page report.json records: run publish_report.py again');

  const server = await serve(DOCS), site = `http://127.0.0.1:${server.address().port}/`;
  const profile = mkdtempSync(join(tmpdir(), 'report-print-')), port = await freePort();
  const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
    '--no-first-run', '--no-default-browser-check', '--hide-scrollbars', '--mute-audio', 'about:blank'], { stdio: 'ignore' });
  try {
    const page = await connect(port);
    await page.send('Page.enable');
    await page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }, { name: 'prefers-reduced-motion', value: 'reduce' }] });
    if (process.argv.includes('--map') || !existsSync(PICTURE)) await takePicture(page, site);
    await page.send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
    await page.open(`${site}report/index.html`);
    const ready = await page.run(PREPARE(PUBLIC + 'report/', FIGURE_QUALITY));
    if (!ready.fonts.some(name => name.startsWith('Barlow')) || !ready.fonts.some(name => name.startsWith('Public Sans'))) throw new Error('the typefaces did not load, so the PDF would fall back to others; try again');
    if (ready.pictures.some(width => !width)) throw new Error('a figure did not load');
    // Read in pieces: Node's WebSocket drops a single message of more than about four megabytes without a word.
    const { stream } = await page.send('Page.printToPDF', { printBackground: true, preferCSSPageSize: true, generateTaggedPDF: true, generateDocumentOutline: true, transferMode: 'ReturnAsStream' });
    const pieces = [];
    for (let piece = null; !piece || !piece.eof;) { piece = await page.send('IO.read', { handle: stream, size: 1 << 20 }); pieces.push(Buffer.from(piece.data, piece.base64Encoded ? 'base64' : 'latin1')); }
    page.close();
    const pdf = creditedPdf(Buffer.concat(pieces)), text = readable(pdf);
    const user = userInfo().username, leaks = ['file:', '127.0.0.1', 'localhost', homedir(), ...(user.length > 2 ? [user] : [])].filter(word => text.toLowerCase().includes(word.toLowerCase()));
    if (leaks.length) throw new Error(`the PDF holds ${leaks.map(word => (word === user || word === homedir() ? 'the user name' : word)).join(', ')}; nothing written`);
    const pages = (text.match(/\/Type\s*\/Page\b(?!s)/g) || []).length;
    writeFileSync(PDF, pdf);
    record.pdf = { file: basename(PDF), sha256: sha256(pdf), pages, printed_from_sha256: printedFrom };
    writeFileSync(RECORD, JSON.stringify(record, null, 1) + '\n');
    console.log(`wrote docs/report/${basename(PDF)}: ${pages} pages, ${pdf.length.toLocaleString('en-US')} bytes`);
  } finally {
    chrome.kill();
    server.close();
    await pause(500);
    try { rmSync(profile, { recursive: true, force: true }); } catch { /* the temporary profile can stay */ }
  }
}

main().then(() => process.exit(0), error => { console.error('print_report: ' + error.message); process.exit(1); });

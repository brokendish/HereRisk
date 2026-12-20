// Phase UI-1 / UI-2 browser checks of the result screen: headless Chrome driven over the DevTools protocol (no
// extra package), at a phone width (390 px) and a desktop width (1280 px). Test only.
//   node tests/ui/browser_check.mjs [--out DIR] [--chrome PATH] [--real-api http://127.0.0.1:PORT]
//       [--part screen|places|list|map|around|zones|ui4a]   (one part only: parts are independent and can run side by side)
//       [--width 390|1280]   (part zones: one width only)
// Starts: the Location API skeleton in sample mode, a fake Location API (tests/ui/fake_location_api.py), and
// UI servers (to the sample API, to the fake one, to a port where nothing listens; with --real-api also one to
// an already running real Location API, for screenshots only). Exit 1 on a failure.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, existsSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { deflateSync } from "node:zlib";
import { createServer } from "node:http";

const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const OUT = resolve(opt("--out", join(tmpdir(), "hererisk-ui-check")));
const CHROME = opt("--chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome");
const REAL = opt("--real-api", null);
const PART = opt("--part", null);
const WIDTH = Number(opt("--width", 0));
const part = (name) => PART === null || PART === name;
const PY = process.env.PYTHON || resolve(".venv/bin/python");
const ENV = { ...process.env, PYTHONPATH: resolve("src"), PYTHONDONTWRITEBYTECODE: "1" };
mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const port0 = 20000 + Math.floor(Math.random() * 20000);
const P = { sample: port0, fake: port0 + 1, ui1: port0 + 2, ui2: port0 + 3, ui3: port0 + 4, dead: port0 + 5, ui4: port0 + 6, ui5: port0 + 7, ui6: port0 + 8, map: port0 + 9 };
const PHONE = { width: 390, height: 844, deviceScaleFactor: 2, mobile: true };
const DESKTOP = { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false };
const procs = [];
const results = [];
// map tiles (Phase UI-3B): every request to the tile provider is intercepted in the browser and never leaves this
// machine: answered with a generated tile ("ok") or refused ("fail")
const TILE_PATTERN = "https://cyberjapandata.gsi.go.jp/*";
const tiles = { mode: "ok", requests: 0 };
function crc32(buf) { let c, crc = 0xffffffff; for (const b of buf) { c = (crc ^ b) & 0xff; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; crc = (crc >>> 8) ^ c; } return (crc ^ 0xffffffff) >>> 0; }
function pngTile() {
  const w = 256, row = Buffer.alloc(1 + w * 3, 0xe4); row[0] = 0;
  const raw = Buffer.concat(Array.from({ length: w }, (_, y) => { const r = Buffer.from(row); if (y % 32 === 0) r.fill(0xb0, 1); return r; }));
  const chunk = (type, data) => { const len = Buffer.alloc(4); len.writeUInt32BE(data.length); const td = Buffer.concat([Buffer.from(type), data]); const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(td)); return Buffer.concat([len, td, crc]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(w, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]).toString("base64");
}
const TILE_PNG = pngTile();
function check(name, ok, detail = "") { results.push({ name, ok: !!ok, detail }); console.log(`${ok ? "ok  " : "FAIL"} ${name}${detail ? " — " + detail : ""}`); }

function start(cmd, argv) { const p = spawn(cmd, argv, { env: ENV, stdio: ["ignore", "ignore", "pipe"] }); procs.push(p); return p; }
async function waitHttp(port) {
  for (let i = 0; i < 100; i++) { try { await fetch(`http://127.0.0.1:${port}/`); return; } catch { await sleep(100); } }
  throw new Error(`no server on ${port}`);
}

// --- a minimal DevTools client ---------------------------------------------------------------------------
let ws, nextId = 0; const pending = new Map();
const consoleErrors = [];
function send(method, params = {}, sessionId) {
  const id = ++nextId;
  ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
  return new Promise((res, rej) => pending.set(id, { res, rej }));
}
async function launchChrome() {
  const dir = mkdtempSync(join(tmpdir(), "hererisk-chrome-"));
  const p = spawn(CHROME, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${dir}`, "--no-first-run",
                           "--no-default-browser-check", "--disable-gpu", "about:blank"], { stdio: "ignore" });
  procs.push(p);
  const f = join(dir, "DevToolsActivePort");
  for (let i = 0; i < 100 && !existsSync(f); i++) await sleep(100);
  const [port, path] = readFileSync(f, "utf8").trim().split("\n");
  ws = new WebSocket(`ws://127.0.0.1:${port}${path}`);
  await new Promise((r) => (ws.onopen = r));
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) { const { res, rej } = pending.get(m.id); pending.delete(m.id); m.error ? rej(new Error(m.error.message)) : res(m.result); return; }
    // CSP reports and script errors (the page must cause none; a failed fetch to a stopped API is expected)
    if (m.method === "Log.entryAdded") {
      const t = m.params.entry.text || "";
      if (/Content Security Policy|Refused to/i.test(t) || (m.params.entry.level === "error" && !/Failed to load resource|ERR_CONNECTION|ERR_FAILED/.test(t))) consoleErrors.push(t);
    }
    if (m.method === "Runtime.exceptionThrown") consoleErrors.push(m.params.exceptionDetails.text);
    if (m.method === "Fetch.requestPaused") {
      tiles.requests++;
      const { requestId } = m.params;
      if (tiles.mode === "ok") send("Fetch.fulfillRequest", { requestId, responseCode: 200, body: TILE_PNG,
        responseHeaders: [{ name: "Content-Type", value: "image/png" }, { name: "Access-Control-Allow-Origin", value: "*" }] }, m.sessionId).catch(() => {});
      else send("Fetch.failRequest", { requestId, errorReason: "ConnectionRefused" }, m.sessionId).catch(() => {});
    }
  };
}
async function newPage(metrics = PHONE) {
  const { targetId } = await send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
  await send("Page.enable", {}, sessionId);
  await send("Runtime.enable", {}, sessionId);
  await send("Log.enable", {}, sessionId);
  await send("Fetch.enable", { patterns: [{ urlPattern: TILE_PATTERN, requestStage: "Request" }] }, sessionId);
  await send("Page.addScriptToEvaluateOnNewDocument", { source:
    "window.__csp=[];document.addEventListener('securitypolicyviolation',e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));" }, sessionId);
  await send("Emulation.setDeviceMetricsOverride", metrics, sessionId);
  return sessionId;
}
async function evaluate(s, expr) {
  const r = await send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }, s);
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.text + " " + expr);
  return r.result.value;
}
async function open(s, port) {
  await send("Page.navigate", { url: `http://127.0.0.1:${port}/` }, s);
  for (let i = 0; i < 100; i++) { if (await evaluate(s, "document.readyState === 'complete' && !!window.HereRiskApp")) return; await sleep(50); }
  throw new Error("page did not load");
}
async function settled(s, timeout = 15000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    const st = await evaluate(s, "document.getElementById('state').dataset.state");
    if (["done", "api_failed", "position_failed"].includes(st)) return st;
    await sleep(50);
  }
  return "timeout";
}
async function shot(s, name, width) {
  const m = await send("Page.getLayoutMetrics", {}, s);
  const h = Math.ceil(m.cssContentSize.height);
  const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true,
    clip: { x: 0, y: 0, width, height: Math.max(h, 600), scale: 1 } }, s);
  writeFileSync(join(OUT, name), Buffer.from(r.data, "base64"));
}
const RESULT_TEXT = "['banners','place','relation','hazards','foot-notes'].map(id=>document.getElementById(id).innerText).join('\\n')";
// the fold with the coordinates and the time is opened for the reading only (its words are in innerText then)
const text = (s) => evaluate(s, `(()=>{const d=document.querySelector('#place details'),was=d&&d.open;if(d)d.open=true;const t=${RESULT_TEXT};if(d)d.open=was;return t})()`);
const showPlaces = (s) => evaluate(s, "(()=>{const b=document.getElementById('bar-places');if(b.getClientRects().length&&b.getAttribute('aria-expanded')!=='true')b.click();return true})()");
const cardText = (s, kind) => evaluate(s, `document.querySelector('.hr-hz[data-kind=${kind}]').innerText`);
const chips = (s, kind) => evaluate(s, `[...document.querySelectorAll('.hr-hz[data-kind=${kind}] .hr-hz-head .hr-chip')].map(c=>c.className.replace('hr-chip ','')+':'+c.textContent)`);
const stateText = (s) => evaluate(s, "document.getElementById('state').textContent");
const noResult = (s) => evaluate(s, "document.getElementById('place').hidden && document.getElementById('hazards').hidden");
const ask = async (s, lat, lon) => { await evaluate(s, `window.HereRiskApp.requestLocation(${JSON.stringify(lat)},${JSON.stringify(lon)},'typed')`); return settled(s); };
const submit = (s, lat, lon) => evaluate(s, `(()=>{document.getElementById('lat').value=${JSON.stringify(lat)};` +
  `document.getElementById('lon').value=${JSON.stringify(lon)};document.getElementById('coords-submit').click();})()`);
const noHScroll = (s) => evaluate(s, "document.documentElement.scrollWidth <= window.innerWidth");
const allClosed = (s) => evaluate(s, "[...document.querySelectorAll('#place details, #hazards details')].every(d=>!d.open)");
async function layout(s) {
  return evaluate(s, `(()=>{const r=(q)=>document.querySelector(q).getBoundingClientRect();
    const m=r('.u3-sel'),h=r('#hazards'),a=r('#around'),n=r('#relation'),b=r('#hazards .hr-hz:nth-child(2)'),c=r('#hazards .hr-hz'),p=r('#place .hr-loc'),f=r('#foot'),w=r('.u3-wrap');
    const nav=[...document.querySelectorAll('.u3-nav')].map(x=>Math.round(x.getBoundingClientRect().top));
    return {twoCols: p.left >= m.right && a.top < m.bottom, order: a.bottom <= p.top && p.bottom <= n.top && n.bottom <= h.top && h.bottom <= f.top,
            oneCol: a.left === 0 || a.top < p.top && a.left === p.left, navRows: new Set(nav).size, cards2: b.left >= c.right, wrap: Math.round(w.width), wrapLeft: Math.round(w.left)};})()`);
}
async function pressKey(s, key, code, vk) {
  await send("Page.bringToFront", {}, s);
  const text = key === "Enter" ? "\r" : key.length === 1 ? key : null;
  await send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key, code, ...(text ? { text, unmodifiedText: text } : {}), windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk }, s);
  await send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk }, s);
}

// a fake map display API (Phase MAP-1C): the answer follows mapApi.mode; every feature is built from the asked box
const mapApi = { lists: [], list: null, tsunami: null, tsunamiLists: [], tsunamiSeen: [], tsunamiMode: "available", now: 0, most: 0, mode: "available", seen: [], delays: [] };
const MAP_ERRORS = { limit_exceeded: 422, busy: 503, read_failed: 500 };
function mapAnswer(url) {
  const q = new URL(url, "http://x").searchParams, id = q.get("dataset"), zoom = Number(q.get("zoom")), bbox = q.get("bbox").split(",").map(Number);
  const [w, s, e, n] = bbox, at = (x, y) => [w + (e - w) * x, s + (n - s) * y];
  const f = (ref, display, rank, geometry) => ({ type: "Feature", id: ref, geometry, properties: { feature_id: ref, dataset_id: id, source_id: id,
    geometry_state: display === "area" ? "valid" : "invalid_geometry", display, source_attributes: { A31a_202: "<b>川</b>", A31a_205: rank } } });
  const box = (a, b, c, d) => ({ type: "Polygon", coordinates: [[at(a, b), at(c, b), at(c, d), at(a, d), at(a, b)]] });
  const all = [f("a", "area", 3, box(0.2, 0.2, 0.6, 0.6)), f("b", "area", 1, box(0.4, 0.4, 0.8, 0.8)), f("c", "area", 9, box(0.1, 0.1, 0.15, 0.15)),
    f("d", "outline", 2, { type: "LineString", coordinates: [at(0.3, 0.1), at(0.7, 0.1), at(0.7, 0.3)] }), f("e", "hidden", 2, null)];
  const m = mapApi.mode, areas = m === "available" || m === "partial";
  const features = m === "not_prepared" ? null : m === "empty" ? [] : areas ? all : all.slice(3);
  const beyond = m === "partial" ? "partial" : m === "not_prepared" ? "outside" : "inside";
  return { ...(features ? { type: "FeatureCollection" } : {}), schema_version: "map-features-v0.1", status: m === "partial" ? "available" : m,
    dataset: { dataset_id: id, attribution: { text: "試験の出典" }, classification: { attribute: "A31a_205", scheme_id: "ksj-a31a-water-depth-rank",
      classes: [["1", "0～0.5m未満"], ["2", "0.5～3.0m未満"], ["3", "3.0～5.0m未満"]].map(([code, label]) => ({ code, label })) } },
    view: { bbox, zoom }, coverage: { view: beyond, service_prefectures: ["13"] }, notice: "表示用の区域", data_use_notice: "利用条件は確認中",
    ...(features ? { counts: { features: features.length, areas: areas ? 3 : 0, pending: features.length ? 2 : 0, pending_without_outline: features.length ? 1 : 0 } } : {}), features };
}
// the list of data sets (Phase MAP-1D). mapApi.list: {ids, down, region} or an error's code; mapApi.lists: what was asked
const LIST_NAMES = { "local-a31a-2025-13": ["東京都", "東京都管理河川"], "local-a31a-2025-83": ["国土交通省 関東地方整備局", "関東地方整備局管理河川"] };
const LIST_DEFAULT = { ids: Object.keys(LIST_NAMES), down: [] };
function listAnswer(l) {
  return { schema_version: "map-datasets-v0.1", hazard: "flood", region: { admin_coverage: "partial", unidentified_area: false,
    prefectures: [{ prefecture_code: "13", prefecture_name: "東京都", registration: "registered" }], ...l.region },
    datasets: l.ids.map((id) => ({ dataset: { dataset_id: id, hazard: "flood", organization: (LIST_NAMES[id] || [`主体 ${id}`])[0], title: `洪水浸水想定区域（想定最大規模）${(LIST_NAMES[id] || [0, "試験"])[1]}` },
      usability: l.down.includes(id) ? { state: "unavailable", reason: "index_check_failed" } : { state: "usable" }, coverage: { view: "inside", service_prefectures: ["13"] } })),
    notice: "登録の一覧です", data_use_notice: "利用条件は確認中" };
}
// tsunami (Phase MAP-1E-C): one source with the wording of A40_003, on the same places as the flood zones (synthetic)
const TSUNAMI_ID = "local-a40-2023-13", WORDS = ["～0.3m未満", "3m以上 ～ 5m未満", "20m以上"];
const TSUNAMI = { dataset_id: TSUNAMI_ID, hazard: "tsunami", organization: "東京都", title: "津波浸水想定（試験）", attribution: { text: "津波の試験の出典" }, source_caution: "想定よりも大きい場合があります。",
  empty_notice: "登録されている津波の区域は、この範囲にありません。影響がないことを意味しません。", holdings_note: { basis: "hererisk_check_of_registered_data", checked_on: "2026-12-20", text: "島しょ部の周辺にあります。" },
  classification: { attribute: "A40_003", scheme_id: "ksj-a40-source-wording", scheme_version: "t", labels: [...WORDS.map((label, i) => ({ label, display_order: i + 1 })), { label: "原典の別の表記", display_order: null }] } };
const TSUNAMI_NONE = { ids: [], down: [] }, TSUNAMI_ON = { ids: [TSUNAMI_ID], down: [] };
function tsunamiList(l) {
  const x = listAnswer({ ...l, ids: [] });
  return { ...x, hazard: "tsunami", datasets: l.ids.map(() => ({ dataset: TSUNAMI, usability: l.down.length ? { state: "unavailable", reason: "index_check_failed" } : { state: "usable" }, coverage: { view: "inside", service_prefectures: ["13"] } })) };
}
function tsunamiAnswer(url) {
  const keep = mapApi.mode; mapApi.mode = mapApi.tsunamiMode;
  const x = mapAnswer(url); mapApi.mode = keep;
  const wording = [WORDS[1], "原典の別の表記", "一覧にない表記"];
  (x.features || []).forEach((f, i) => { f.properties.source_attributes = { A40_003: wording[i] || WORDS[0] }; });
  // the second zone clockwise and the first with a hole: the hatching must fill both and leave the hole
  if (x.features && x.counts.areas) { const [a, b] = x.features, r = a.geometry.coordinates[0], at = (u, v) => [r[0][0] + (r[2][0] - r[0][0]) * u, r[0][1] + (r[2][1] - r[0][1]) * v];
    b.geometry.coordinates[0].reverse(); a.geometry.coordinates.push([at(0.1, 0.1), at(0.3, 0.1), at(0.3, 0.3), at(0.1, 0.3), at(0.1, 0.1)]); }
  return { ...x, dataset: TSUNAMI };
}
const mapServer = createServer((req, res) => {
  mapApi.now += 1; mapApi.most = Math.max(mapApi.most, mapApi.now);
  res.on("close", () => { mapApi.now -= 1; });
  const wave = req.url.includes("hazard=tsunami") || req.url.includes(TSUNAMI_ID);
  if (req.url.startsWith("/api/v1/map/datasets?")) {
    mapApi[wave ? "tsunamiLists" : "lists"].push(req.url);
    const l = wave ? mapApi.tsunami : mapApi.list, code = typeof l === "string" ? l : null;
    res.writeHead(code ? 503 : 200, { "Content-Type": "application/json" });
    return res.end(JSON.stringify(code ? { schema_version: "map-datasets-v0.1", error: { code } } : wave ? tsunamiList(l) : listAnswer(l)));
  }
  mapApi[wave ? "tsunamiSeen" : "seen"].push(req.url);
  const m = wave ? mapApi.tsunamiMode : mapApi.mode, bad = MAP_ERRORS[m];
  const body = m === "broken" ? "{" : JSON.stringify(bad ? { schema_version: "map-features-v0.1", error: { code: m } } : (wave ? tsunamiAnswer : mapAnswer)(req.url));
  setTimeout(() => { res.writeHead(bad || 200, { "Content-Type": bad ? "application/json" : "application/geo+json" }); res.end(body); }, mapApi.delays.shift() || 0);
});

async function main() {
  start(PY, ["-m", "hererisk.location.server", "--port", String(P.sample), "--sample-data"]);
  start(PY, ["tests/ui/fake_location_api.py", "--port", String(P.fake)]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui1), "--location-api", `http://127.0.0.1:${P.sample}`]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui2), "--location-api", `http://127.0.0.1:${P.fake}`]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui3), "--location-api", `http://127.0.0.1:${P.dead}`]);
  if (part("zones") || part("ui4a")) {
    await new Promise((r) => mapServer.listen(P.map, "127.0.0.1", r));
    for (const [ui, api] of [[P.ui5, P.fake], [P.ui6, P.sample]]) start(PY, ["-m", "hererisk.ui.server", "--port", String(ui), "--location-api", `http://127.0.0.1:${api}`, "--map-api", `http://127.0.0.1:${P.map}`]);
    for (const p of [P.ui5, P.ui6]) await waitHttp(p);
  }
  if (REAL) start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui4), "--location-api", REAL, "--map-api", REAL]);
  for (const p of [P.ui1, P.ui2, P.ui3, ...(REAL ? [P.ui4] : [])]) await waitHttp(p);
  await waitHttp(P.sample).catch(() => {});
  await launchChrome();
  const origin1 = `http://127.0.0.1:${P.ui1}`;

  let s, t;
  if (part("screen")) {
  // 0. initial screen
  s = await newPage();
  await open(s, P.ui1);
  check("initial state", (await evaluate(s, "document.getElementById('state').dataset.state")) === "initial" &&
    (await noResult(s)) && (await evaluate(s, "!document.getElementById('around').hidden && document.getElementById('relation').hidden && document.getElementById('coords-box').hidden")));
  await shot(s, "01-initial-390.png", 390);

  // 1. typed coordinates -> the sample API (synthetic everywhere)
  await submit(s, "35.681236", "139.767125");
  check("typed coordinates: shown", (await settled(s)) === "done");
  t = await text(s);
  check("sample: synthetic banner", t.includes("合成データ（画面確認用）"));
  check("hazard order and states", JSON.stringify(await evaluate(s, "[...document.querySelectorAll('.hr-hz')].map(c=>c.dataset.kind+':'+c.dataset.state)")) ===
    JSON.stringify(["flood:in", "tsunami:out", "storm_surge:hold", "landslide:na"]));
  check("typed coordinates labelled 指定地点", /^指定地点\s*推定住所/m.test(t));
  check("no_match keeps the API notice (not safe), emphasised", await evaluate(s,
    "[...document.querySelectorAll('.hr-hz[data-kind=tsunami] .hr-note.strong')].some(n=>n.textContent.includes('安全であることを意味しません'))"));
  check("coordinates shown as typed", t.includes("35.681236, 139.767125"));
  check("the time of the answer, as fetched by this screen", /判定取得\s+\d{4}\/\d{2}\/\d{2} \d{2}:\d{2}:\d{2}（この画面で取得した時刻）/.test(t));
  await evaluate(s, "window.__old=document.getElementById('refresh');document.getElementById('refresh').focus();document.getElementById('refresh').click()");
  check("再取得 on the location card asks again at the same point; the focus goes on from the new one", (await settled(s)) === "done" &&
    (await evaluate(s, "performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/v1/location')).map(e=>new URL(e.name).search).join()")) ===
    "?lat=35.681236&lon=139.767125,?lat=35.681236&lon=139.767125" && (await evaluate(s, "new Promise(r=>setTimeout(()=>r(document.activeElement===document.getElementById('refresh')&&document.activeElement!==window.__old),50))")));
  check("icons from the sprite (use href)", (await evaluate(s, "[...document.querySelectorAll('#hazards .hr-hz-icon use')].map(u=>u.getAttribute('href')).join()")) ===
    "#icon-flood,#icon-tsunami,#icon-surge,#icon-land");
  await shot(s, "10-synthetic-390.png", 390);
  await send("Emulation.setDeviceMetricsOverride", DESKTOP, s);
  await sleep(150);
  await shot(s, "10-synthetic-1280.png", 1280);
  await send("Emulation.setDeviceMetricsOverride", PHONE, s);

  // 2. current position (granted, overridden) and denied
  await send("Browser.grantPermissions", { origin: origin1, permissions: ["geolocation"] });
  await send("Emulation.setGeolocationOverride", { latitude: 35.68123612345678, longitude: 139.76712512345678, accuracy: 5 }, s);
  await evaluate(s, "document.getElementById('locate').click()");
  check("current position: shown", (await settled(s)) === "done");
  t = await text(s);
  // the browser's own doubles, printed as JavaScript prints them (139.76712512345678 is the double 139.7671251234568)
  check("position sent without rounding", t.includes(`${35.68123612345678}, ${139.76712512345678}`), t.match(/[\d.]+, [\d.]+/)?.[0]);
  check("current position labelled 現在地", /^現在地\s*推定住所/m.test(t));
  check("button label restored after the answer", (await evaluate(s, "document.getElementById('locate').textContent")) === "現在地を調べる" &&
    !(await evaluate(s, "document.getElementById('locate').disabled")));
  await send("Browser.setPermission", { permission: { name: "geolocation" }, setting: "denied", origin: origin1 });
  await evaluate(s, "document.getElementById('coord-toggle').click(); document.getElementById('locate').click()");
  check("position denied: own message, no result", (await settled(s)) === "position_failed" &&
    (await stateText(s)).includes("許可されていません") && (await noResult(s)));
  check("position denied: coordinates opened, focus in the latitude field",
    await evaluate(s, "!document.getElementById('coords-box').hidden && document.getElementById('coord-toggle').getAttribute('aria-expanded')==='true' && document.activeElement && document.activeElement.id === 'lat'"));
  await shot(s, "03-position-denied-390.png", 390);

  // 3. invalid input: refused before the request; the API's 422 when sent anyway
  await submit(s, "91", "0");
  check("invalid input refused in the page", (await settled(s)) === "api_failed" && (await stateText(s)).includes("-90〜90"));
  await evaluate(s, "window.HereRiskApp.requestLocation('91','0','typed')");
  check("HTTP 422: the API's message", (await settled(s)) === "api_failed" && (await stateText(s)).includes("十進数で指定してください"));

  // 4. the fake API: reference screens A-E, XSS, elevation, answer order -- at both widths
  for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]]) {
    s = await newPage(metrics);
    await open(s, P.ui2);
    // A: normal result
    await ask(s, "8", "139.767125");
    check(`[${w}] A: flood chips 区域内 2`, JSON.stringify(await chips(s, "flood")) === JSON.stringify(["in:区域内 2"]));
    check(`[${w}] A: tsunami chips 区域外 1`, JSON.stringify(await chips(s, "tsunami")) === JSON.stringify(["out:区域外 1"]));
    let f = await cardText(s, "flood");
    check(`[${w}] A: classes visible with the details closed`, (await allClosed(s)) && f.includes("隅田川 · 想定最大規模") &&
      f.includes("0.5m以上3.0m未満") && f.includes("荒川 · 想定最大規模") && f.includes("3.0m以上5.0m未満"));
    check(`[${w}] A: the citation stays folded`, !f.includes("「国土数値情報"));
    const ts = await cardText(s, "tsunami");
    check(`[${w}] A: tsunami caution once`, ts.split("実際の津波はこの津波浸水想定よりも大きい場合があります。").length === 2);
    check(`[${w}] A: data use notice in the footer, not on the cards`,
      (await evaluate(s, "document.getElementById('foot-notes').innerText")).includes("利用条件は確認中") && !f.includes("利用条件は確認中"));
    check(`[${w}] A: storm surge / landslide compact`, (await evaluate(s, "document.querySelectorAll('.hr-hz.compact').length")) === 2);
    check(`[${w}] A: no horizontal scroll`, await noHScroll(s));
    const lay = await layout(s);
    if (w === 1280) check(`[${w}] two columns (max 1200), map - place - buttons in a row - cards in two columns`, lay.twoCols && lay.order && lay.wrap === 1200 && lay.wrapLeft > 0 && lay.navRows === 1 && lay.cards2, JSON.stringify(lay));
    else check(`[${w}] one column, the same order, buttons 2 x 2`, lay.oneCol && lay.order && lay.navRows === 2 && !lay.cards2, JSON.stringify(lay));
    await shot(s, `20-ref-A-${w}.png`, w);

    // E: details opened with the keyboard (outer, then nested), summary text switches, closes again
    await evaluate(s, "document.querySelector('.hr-hz[data-kind=flood] > details.hr-more > summary').focus()");
    await pressKey(s, "Enter", "Enter", 13);
    await sleep(50);
    const opened = await evaluate(s, "(()=>{const d=document.querySelector('.hr-hz[data-kind=flood] > details.hr-more');return d.open && d.querySelector('summary').textContent})()");
    check(`[${w}] E: 詳細・出典 opens with Enter; summary becomes 閉じる`, opened === "詳細・出典を閉じる", String(opened));
    await evaluate(s, "document.querySelector('.hr-hz[data-kind=flood] details.nested > summary').focus()");
    await pressKey(s, " ", "Space", 32);
    await sleep(50);
    f = await cardText(s, "flood");
    check(`[${w}] E: 出典・データ情報 opens with Space`, (await evaluate(s, "document.querySelector('.hr-hz[data-kind=flood] details.nested').open")) &&
      f.includes("「国土数値情報（洪水浸水想定区域データ）」") && f.includes("想定最大規模（maximum）") && f.includes("（コード 2）") && f.includes("区域 1件"));
    await shot(s, `24-ref-E-${w}.png`, w);
    await evaluate(s, "document.querySelector('.hr-hz[data-kind=flood] > details.hr-more > summary').focus()");
    await pressKey(s, "Enter", "Enter", 13);
    await sleep(50);
    check(`[${w}] E: closes with Enter`, !(await evaluate(s, "document.querySelector('.hr-hz[data-kind=flood] > details.hr-more').open")));

    // B: several states (sources with zones and pending zones)
    await evaluate(s, "document.querySelector('.hr-hz[data-kind=flood] > details.hr-more').open = true");
    await ask(s, "4", "139.8");
    check(`[${w}] B: flood chips 区域内 2 / 判定保留 1`, JSON.stringify(await chips(s, "flood")) === JSON.stringify(["in:区域内 2", "hold:判定保留 1"]));
    f = await cardText(s, "flood");
    check(`[${w}] B: 3 zones kept apart`, (await evaluate(s, "document.querySelectorAll('.hr-hz[data-kind=flood] .hr-val:not(.plain)').length")) === 3 &&
      f.includes("隅田川") && f.includes("荒川") && f.includes("中川"));
    check(`[${w}] B: small chips per source and the pending reason`,
      (await evaluate(s, "document.querySelectorAll('.hr-hz[data-kind=flood] .hr-src-chips .hr-chip').length")) === 3 && f.includes("判定保留の区域が1件あります。"));
    const tb = await cardText(s, "tsunami");
    check(`[${w}] B: tsunami result with the source caution`, tb.includes("5m以上 ～ 10m未満") && tb.includes("大きい場合があります"));
    check(`[${w}] B: every fold closed again on a new answer`, await allClosed(s));
    await shot(s, `21-ref-B-${w}.png`, w);

    // C: boundary / pending
    await ask(s, "9", "139.573312");
    t = await text(s);
    check(`[${w}] C: address on a municipality boundary with candidates`, t.includes("市区町村の境界付近のため、住所を特定できません") &&
      t.includes("候補：東京都狛江市") && t.includes("候補：神奈川県川崎市多摩区"));
    check(`[${w}] C: flood chips 境界付近 1 / 判定保留 1`, JSON.stringify(await chips(s, "flood")) === JSON.stringify(["edge:境界付近 1", "hold:判定保留 1"]));
    check(`[${w}] C: tsunami chip 境界付近 1`, JSON.stringify(await chips(s, "tsunami")) === JSON.stringify(["edge:境界付近 1"]));
    f = await cardText(s, "flood");
    check(`[${w}] C: reasons visible`, f.includes("判定保留の区域が9件あります。") && f.includes("対象地域の境界付近"));
    await shot(s, `22-ref-C-${w}.png`, w);

    // D: section failures
    await ask(s, "5", "139");
    t = await text(s);
    check(`[${w}] D: section failures per card, with the count banner`, t.includes("2件の項目を取得できませんでした") &&
      t.includes("住所を取得できませんでした") && JSON.stringify(await chips(s, "flood")) === JSON.stringify(["err:取得失敗"]) &&
      (await cardText(s, "flood")).includes("情報の取得が時間内に終わりませんでした。"));
    check(`[${w}] D: tsunami 境界付近 from boundary-only reasons`, JSON.stringify(await chips(s, "tsunami")) === JSON.stringify(["edge:境界付近"]) &&
      (await cardText(s, "tsunami")).includes("境界線上"));
    check(`[${w}] D: retry buttons`, (await evaluate(s, "[...document.querySelectorAll('#banners button, #hazards .hr-row-actions button')].map(b=>b.textContent).join()")) ===
      "すべて再取得,洪水を再取得");
    check(`[${w}] D: no horizontal scroll`, await noHScroll(s));
    await shot(s, `23-ref-D-${w}.png`, w);
    await evaluate(s, "document.querySelector('#banners button').click()");
    check(`[${w}] D: すべて再取得 asks again`, (await settled(s)) === "done" && (await text(s)).includes("2件の項目を取得できませんでした"));

    if (w === 390) {
      await ask(s, "1", "0");
      t = await text(s);
      const imgs = await evaluate(s, "document.querySelectorAll('#banners img, #place img, #hazards img, #place script, #hazards script').length");
      const xss = await evaluate(s, "window.__xss === undefined");
      check("XSS: payload shown as text, never run", imgs === 0 && xss && t.includes("<img src=x onerror="), `elements ${imgs}`);
      await ask(s, "6", "139");
      check("elevation 0 m", (await text(s)).includes("0 m"));
      await ask(s, "7", "139");
      check("elevation negative", (await text(s)).includes("-2.5 m"));
      await evaluate(s, "window.HereRiskApp.requestLocation('2','0','typed'); window.HereRiskApp.requestLocation('3','0','typed'); true");
      await sleep(2500);
      t = await text(s);
      check("an older answer never replaces a newer one", t.includes("新しい応答") && !t.includes("古い応答"));
    }
    check(`[${w}] no CSP violation on the page`, (await evaluate(s, "window.__csp.length")) === 0, await evaluate(s, "window.__csp.join(' | ')"));
  }

  }

  if (part("places")) {
  // 4b. saved places (Phase UI-3A): register, reload, choose, rapid switching, rename, delete, broken / failing storage
  let savedDoc = null;        // the list registered at 390 px, given again at 1280 px (same origin, same storage)
  for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]]) {
    s = await newPage(metrics);
    await open(s, P.ui2);
    const names = () => evaluate(s, "[...document.querySelectorAll('#places-list .u3-place-pick')].map(b=>b.textContent)");
    const msg = () => evaluate(s, "document.getElementById('places-msg').hidden ? '' : document.getElementById('places-msg').textContent");
    const saveMsg = () => evaluate(s, "document.getElementById('save-msg').textContent");
    // a row: the name chooses it; 「…」 opens the menu below the list, where the label is pressed
    const rowButton = (name, label) => evaluate(s, `(()=>{const li=[...document.querySelectorAll('#places-list li')].find(l=>l.querySelector('.u3-place-pick').textContent===${JSON.stringify(name)});` +
      (name === label ? "li.querySelector('.u3-place-pick').click();" :
        `li.querySelector('.u3-more').click();[...document.querySelectorAll('#place-menu button')].find(b=>b.textContent===${JSON.stringify(label)}).click();`) + "return true})()");
    const lastUrl = () => evaluate(s, "(()=>{const e=performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/v1/location'));return e.length?new URL(e[e.length-1].name).search:''})()");
    const register = async (name) => {
      await evaluate(s, "document.getElementById('save-place').click()");
      const suggested = await evaluate(s, "document.getElementById('save-name').value");
      await evaluate(s, `document.getElementById('save-name').value=${JSON.stringify(name)};document.querySelector('#save-form button[type=submit]').click()`);
      return suggested;
    };
    const reload = async () => { await open(s, P.ui2); };

    if (w === 390) {
      check("places: empty state shown, register hidden before a result", (await evaluate(s, "!document.getElementById('places-empty').hidden && !document.getElementById('save-place')")) &&
        (await evaluate(s, "document.getElementById('places-note').textContent")).includes("このブラウザの中だけに保存"));
      await showPlaces(s); await shot(s, "40-places-empty-390.png", 390);
      await ask(s, "8", "139.767125");
      check("places: register offered after a result", await evaluate(s, "!!document.getElementById('save-place')"));
      const suggested = await register("自宅");
      check("places: the estimated address is suggested as the name (editable)", suggested === "テスト県テスト市本町一丁目付近", suggested);
      check("places: registered", JSON.stringify(await names()) === JSON.stringify(["自宅"]) && (await saveMsg()) === "「自宅」を「よく確認する場所」に登録しました（1件 / 30件）。" &&
        (await evaluate(s, "document.getElementById('places-total').textContent")) === "1件 / 30件", await saveMsg());
      check("places: the answer on screen is the saved place now, register gone", /^登録地点\s*自宅/m.test(await text(s)) && !(await evaluate(s, "document.getElementById('save-place')")) &&
        (await evaluate(s, "document.querySelector('#places-list li.cur').textContent")) === "自宅");
      await ask(s, "4", "139.8"); await register("職場");
      await ask(s, "2", "0"); await register("遅い場所");
      await ask(s, "3", "0"); await register("速い場所");
      await ask(s, "6", "139"); await register("<img src=x onerror=window.__xss=3>");
      savedDoc = await evaluate(s, "localStorage.getItem('hererisk.places')");
      const stored = JSON.parse(savedDoc);
      check("places: stored versioned, only id / name / lat / lon (no result)", stored.format === "hererisk-places" && stored.version === 1 &&
        stored.places.length === 5 && stored.places.every((p) => JSON.stringify(Object.keys(p).sort()) === '["id","lat","lon","name"]') &&
        stored.places[0].lat === "8" && stored.places[0].lon === "139.767125");
      await showPlaces(s); await shot(s, "41-places-list-390.png", 390);
    }

    // reload: restored, nothing earlier shown as the latest
    if (w !== 390) await evaluate(s, `localStorage.setItem('hererisk.places', ${JSON.stringify(savedDoc)}); true`);
    await reload();
    const listed = await names();
    check(`[${w}] places: restored after a reload`, listed.length === 5 && listed[0] === "自宅" && listed[1] === "職場", JSON.stringify(listed));
    check(`[${w}] places: no earlier result shown after a reload`, await noResult(s));
    check(`[${w}] places: a name is shown as text (XSS)`, (await evaluate(s, "document.querySelectorAll('#places-list img, #places-list script').length")) === 0 &&
      (await evaluate(s, "window.__xss === undefined")) && listed[4].startsWith("<img src=x"));

    // choosing a place: its stored coordinates go to the Location API; no GPS; the UI-2 result screen
    await evaluate(s, "window.__geo=0; navigator.geolocation.getCurrentPosition=()=>{window.__geo++}; navigator.geolocation.watchPosition=()=>{window.__geo++}; true");
    await rowButton("自宅", "自宅");
    check(`[${w}] places: choosing asks the API with the stored coordinates`, (await settled(s)) === "done" && (await lastUrl()) === "?lat=8&lon=139.767125", await lastUrl());
    t = await text(s);
    check(`[${w}] places: heading is the saved name`, /^登録地点\s*自宅/m.test(t) && !t.includes("指定地点"));
    check(`[${w}] places: the UI-2 result screen (chips, classes)`, JSON.stringify(await chips(s, "flood")) === JSON.stringify(["in:区域内 2"]) &&
      (await cardText(s, "flood")).includes("隅田川 · 想定最大規模"));
    check(`[${w}] places: no GPS started, register not offered for a saved place`, (await evaluate(s, "window.__geo")) === 0 &&
      (await evaluate(s, "!document.getElementById('save-place')")) &&
      (await evaluate(s, "document.querySelector('#places-list li.cur .u3-place-pick').getAttribute('aria-current')")) === "true");
    check(`[${w}] places: no horizontal scroll`, await noHScroll(s));
    await shot(s, `42-place-result-${w}.png`, w);

    // rapid switching: a slow answer for the first place never replaces the second's
    await rowButton("遅い場所", "遅い場所");
    await rowButton("速い場所", "速い場所");
    await sleep(2500);
    t = await text(s);
    check(`[${w}] places: rapid switching shows only the newest`, t.includes("新しい応答") && !t.includes("古い応答") && /^登録地点\s*速い場所/m.test(t));

    if (w === 390) {
      // rename (the shown heading follows), cancel and confirm a delete, reload
      await rowButton("速い場所", "名前を変更");
      check("places: rename form opens with the current name", (await evaluate(s, "document.querySelector('#place-menu input').value")) === "速い場所");
      await showPlaces(s); await shot(s, "43-place-rename-390.png", 390);
      await evaluate(s, "document.querySelector('#place-menu input').value='  '; document.querySelector('#place-menu form button[type=submit]').click()");
      check("places: an empty name is refused", (await msg()).includes("1〜40文字"));
      await evaluate(s, "document.querySelector('#place-menu input').value='駅前'; document.querySelector('#place-menu form button[type=submit]').click()");
      check("places: renamed by id; the heading follows", JSON.stringify((await names()).slice(2, 4)) === JSON.stringify(["遅い場所", "駅前"]) &&
        /^登録地点\s*駅前/m.test(await text(s)));
      await rowButton("職場", "削除");
      check("places: delete asks first", (await evaluate(s, "document.querySelector('#place-menu p').textContent")) === "「職場」を削除しますか？");
      await showPlaces(s); await shot(s, "44-place-delete-confirm-390.png", 390);
      await evaluate(s, "[...document.querySelectorAll('#place-menu button')].find(b=>b.textContent==='やめる').click()");
      check("places: cancel keeps it", (await names()).includes("職場"));
      await rowButton("職場", "削除");
      await evaluate(s, "[...document.querySelectorAll('#place-menu button')].find(b=>b.textContent==='削除する').click()");
      check("places: deleted", !(await names()).includes("職場") && (await msg()).includes("「職場」を削除しました"));
      await reload();
      check("places: rename and delete kept after a reload", JSON.stringify(await names()) ===
        JSON.stringify(["自宅", "遅い場所", "駅前", "<img src=x onerror=window.__xss=3>"]));

      // a failing storage: the message, nothing claimed as saved
      await ask(s, "6", "139");
      await evaluate(s, "Storage.prototype.setItem=function(){throw new DOMException('full','QuotaExceededError')}; true");
      await register("保存できない場所");
      check("places: save failure reported, list unchanged", (await saveMsg()).includes("保存できませんでした") && (await names()).length === 4);
      await rowButton("自宅", "名前を変更");
      await evaluate(s, "document.querySelector('#place-menu input').value='新しい名前'; document.querySelector('#place-menu form button[type=submit]').click()");
      check("places: rename failure reported, the old name kept", (await msg()).includes("保存できませんでした"));
      await shot(s, "45-place-save-failed-390.png", 390);
      await reload();
      check("places: after a failure the stored list is unchanged", JSON.stringify((await names()).slice(0, 1)) === JSON.stringify(["自宅"]) && (await names()).length === 4);

      // broken data: reported, the page works, a new registration replaces it
      await evaluate(s, "localStorage.setItem('hererisk.places', '{broken'); true");
      await reload();
      check("places: broken data reported, nothing listed", (await msg()).includes("読み込めませんでした") && (await names()).length === 0 &&
        !(await evaluate(s, "document.getElementById('places-empty').hidden")));
      await showPlaces(s); await shot(s, "46-places-broken-390.png", 390);
      await ask(s, "8", "139.767125");
      await register("新しい自宅");
      check("places: a new registration replaces broken data", JSON.stringify(await names()) === JSON.stringify(["新しい自宅"]) &&
        JSON.parse(await evaluate(s, "localStorage.getItem('hererisk.places')")).places.length === 1);
    } else {
      await shot(s, "41-places-list-1280.png", 1280);
    }
    check(`[${w}] places: no CSP violation`, (await evaluate(s, "window.__csp.length")) === 0);
  }

  }

  if (part("list")) {
  // 4c. the saved-places list (Phase UI-3A.1): 1-3 rows use their own height; 4-30 keep 3 rows and scroll inside
  for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]]) {
    s = await newPage(metrics);
    await open(s, P.ui2);
    const seed = async (n) => {
      const places = Array.from({ length: n }, (_, i) => ({ id: `p-${String(i).padStart(8, "0")}`,
        name: i === n - 1 && n >= 2 ? "とても長い名前の場所（駅の東口を出て右側にある公園の入口付近）" : `場所${i + 1}`, lat: "8", lon: String(139 + i / 100) }));
      await evaluate(s, `localStorage.setItem('hererisk.places', ${JSON.stringify(JSON.stringify({ format: "hererisk-places", version: 1, places }))}); true`);
      await open(s, P.ui2);
      await showPlaces(s);
    };
    const geo = () => evaluate(s, `(()=>{const l=document.getElementById('places-list');const rows=[...l.children].map(r=>Math.round(r.getBoundingClientRect().height));
      return {h:l.hidden||getComputedStyle(l).display==='none'?0:Math.round(l.getBoundingClientRect().height),client:l.clientHeight,scroll:l.scrollHeight,rows,
              empty:!document.getElementById('places-empty').hidden,count:document.getElementById('places-count').hidden?'':document.getElementById('places-count').textContent}})()`);
    const heights = {};
    for (const n of [0, 1, 2, 3, 4, 30]) {
      await seed(n);
      const g = await geo();
      heights[n] = g;
      if (n === 0) check(`[${w}] list 0: the empty message, no list`, g.empty && g.h === 0);
      if ([1, 4, 30].includes(n) || w === 390) await shot(s, `50-places-${n}-${w}.png`, w);
    }
    const row = heights[1].h;
    check(`[${w}] list rows: one height for every row`, [1, 2, 3, 4, 30].every((n) => heights[n].rows.slice(1).every((h) => h === 52)) && heights[1].rows[0] === 52,
      JSON.stringify(heights[30].rows.slice(0, 4)));
    check(`[${w}] list 1-3: only the height needed`, heights[2].h > heights[1].h && heights[3].h > heights[2].h && heights[3].h - heights[2].h === heights[2].h - heights[1].h &&
      heights[3].scroll <= heights[3].client, JSON.stringify([heights[1].h, heights[2].h, heights[3].h]));
    check(`[${w}] list 4 and 30: kept at 3 rows, scrolling inside`, heights[4].h === heights[3].h && heights[30].h === heights[3].h &&
      heights[4].scroll > heights[4].client && heights[30].scroll > heights[30].client, JSON.stringify([heights[3].h, heights[4].h, heights[30].h, row]));
    check(`[${w}] list 4+: told that it scrolls`, heights[4].count.includes("全4件") && heights[30].count.includes("スクロール") && heights[3].count === "");
    // (still 30 places) the last place: reached by scrolling, chosen, its full name kept
    await evaluate(s, "document.getElementById('places-list').scrollTop = 99999; true");
    const lastVisible = await evaluate(s, `(()=>{const l=document.getElementById('places-list').getBoundingClientRect();const r=document.getElementById('places-list').lastElementChild.getBoundingClientRect();return r.top>=l.top-1&&r.bottom<=l.bottom+1})()`);
    check(`[${w}] list 30: the last place reached by scrolling`, lastVisible);
    const longName = "とても長い名前の場所（駅の東口を出て右側にある公園の入口付近）";
    check(`[${w}] list: a long name is cut on the row, the full name kept (title)`, await evaluate(s,
      `(()=>{const b=document.getElementById('places-list').lastElementChild.querySelector('.u3-place-pick');const sp=b.querySelector('.u3-place-name');return b.title===${JSON.stringify(longName)}&&sp.textContent===${JSON.stringify(longName)}&&sp.scrollWidth>sp.clientWidth})()`));
    await evaluate(s, "document.getElementById('places-list').lastElementChild.querySelector('.u3-place-pick').click()");
    check(`[${w}] list 30: choosing the last place asks the API and shows its full name`, (await settled(s)) === "done" &&
      (await evaluate(s, "document.getElementById('loc-name').textContent")) === longName);
    check(`[${w}] list 30: no horizontal scroll`, await noHScroll(s));
    await showPlaces(s);
    // keyboard: focus moves the list to the focused row; Enter chooses it
    await evaluate(s, "document.getElementById('places-list').scrollTop = 0; document.getElementById('places-list').children[20].querySelector('.u3-place-pick').focus(); true");
    check(`[${w}] keyboard: a focused row is scrolled into view`, (await evaluate(s, "document.getElementById('places-list').scrollTop")) > 0);
    await pressKey(s, "Enter", "Enter", 13);
    check(`[${w}] keyboard: Enter chooses the focused place`, (await settled(s)) === "done" && (await evaluate(s, "document.getElementById('loc-name').textContent")) === "場所21");
    await showPlaces(s);
    // rename / delete of a row deep in the list: the form is below the list, whole, usable
    await evaluate(s, "document.getElementById('places-list').children[25].querySelector('.u3-more').click(); true");
    await sleep(50);
    check(`[${w}] 「…」: its menu below the list, focused, the row kept in view`, await evaluate(s, `(()=>{const l=document.getElementById('places-list');const m=l.children[25].querySelector('.u3-more');
      return m.getAttribute('aria-expanded')==='true' && m.getAttribute('aria-label')==='「場所26」の操作（名前を変更・削除）' && l.scrollTop>0 &&
        [...document.querySelectorAll('#place-menu button')].map(b=>b.textContent).join()==='名前を変更,削除,閉じる' && document.activeElement.textContent==='名前を変更'})()`));
    await shot(s, `53-places-menu-${w}.png`, w);
    await evaluate(s, "document.querySelectorAll('#place-menu button')[2].click(); true");
    check(`[${w}] 「…」: 閉じる puts the focus back on the row`, await evaluate(s, "document.getElementById('place-menu').hidden && document.activeElement===document.getElementById('places-list').children[25].querySelector('.u3-more')"));
    await evaluate(s, "document.getElementById('places-list').children[25].querySelector('.u3-more').click(); document.querySelector('#place-menu button').click(); true");
    await sleep(50);
    const edit = await evaluate(s, `(()=>{const e=document.getElementById('place-menu'),l=document.getElementById('places-list');const r=e.getBoundingClientRect();
      return {shown:!e.hidden, outside:!l.contains(e), below:r.top>=l.getBoundingClientRect().bottom, h:Math.round(r.height), focus:document.activeElement===e.querySelector('input'),
              value:e.querySelector('input')&&e.querySelector('input').value, listH:Math.round(l.getBoundingClientRect().height)}})()`);
    check(`[${w}] rename: the form below the list, whole, focused`, edit.shown && edit.outside && edit.below && edit.h > 100 && edit.focus && edit.value === "場所26" &&
      edit.listH === heights[3].h, JSON.stringify(edit));
    await shot(s, `51-places-rename-${w}.png`, w);
    await evaluate(s, "document.querySelector('#place-menu input').value='名前を変えた場所'");
    await pressKey(s, "Enter", "Enter", 13);
    check(`[${w}] rename with the keyboard (Enter)`, (await evaluate(s, "[...document.querySelectorAll('#places-list .u3-place-pick')][25].textContent")) === "名前を変えた場所" &&
      (await evaluate(s, "document.getElementById('place-menu').hidden")));
    await evaluate(s, "document.getElementById('places-list').children[29].querySelector('.u3-more').click(); document.querySelectorAll('#place-menu button')[1].click(); true");
    await sleep(50);
    check(`[${w}] delete: the confirmation below the list, focused on 削除する`, await evaluate(s,
      "!document.getElementById('place-menu').hidden && document.activeElement.textContent==='削除する' && document.querySelector('#place-menu p').textContent.startsWith('「とても長い名前')"));
    await shot(s, `52-places-delete-${w}.png`, w);
    await pressKey(s, "Enter", "Enter", 13);
    check(`[${w}] delete with the keyboard: 29 left, still 3 rows`, (await evaluate(s, "document.getElementById('places-list').children.length")) === 29 &&
      (await geo()).h === heights[3].h && JSON.parse(await evaluate(s, "localStorage.getItem('hererisk.places')")).places.length === 29);
    check(`[${w}] list: no horizontal scroll`, await noHScroll(s));
  }

  }

  // 4d. map selection (Phase UI-3B): open, tiles, drag / zoom (no selection, no request), tap -> marker, confirm
  // -> the Location API with exactly the selected text, register, cancel keeps the result, keyboard, tile failure
  if (part("map")) {
    tiles.mode = "ok";
    s = await newPage(PHONE);
    await open(s, P.ui1);
    await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 }, s);
    const apiCalls = () => evaluate(s, "performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/v1/location')).length");
    const lastUrl = () => evaluate(s, "(()=>{const e=performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/v1/location'));return e.length?new URL(e[e.length-1].name).search:''})()");
    const mstate = () => evaluate(s, "(()=>{const x=window.HereRiskMap.state();return {loaded:x.loaded,tileState:x.tileState,selected:x.selected,zoom:x.zoom,lat:x.center&&x.center.lat,lng:x.center&&x.center.lng}})()");
    const waitTiles = async (want) => { for (let i = 0; i < 200; i++) { const st = await mstate(); if (st.loaded && want.includes(st.tileState)) return st.tileState; await sleep(50); } return (await mstate()).tileState; };
    const mapBox = () => evaluate(s, "(()=>{const r=document.getElementById('map').getBoundingClientRect();return {x:r.left,y:r.top,w:r.width,h:r.height}})()");
    const tap = async (x, y) => {
      await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] }, s);
      await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }, s);
      await sleep(400);
    };
    const expectAt = (x, y) => evaluate(s, `(()=>{const r=document.getElementById('map').getBoundingClientRect();const ll=window.HereRiskMap.state().pointToLatLng(${x}-r.left,${y}-r.top);return window.HereRiskView.mapCoordinate(ll.lat,ll.lng)})()`);
    await evaluate(s, "window.__geo=0; navigator.geolocation.getCurrentPosition=()=>{window.__geo++}; navigator.geolocation.watchPosition=()=>{window.__geo++}; true");
    check("map: the dialog's map is not made before it is opened", !(await mstate()).loaded);

    await evaluate(s, "document.getElementById('map-open').click()");
    const st0 = await waitTiles(["ok"]);
    let m0 = await mstate();
    check("map: opens as a dialog; Leaflet loaded; tiles shown", st0 === "ok" && (await evaluate(s, "document.getElementById('map-dialog').open")) && tiles.requests > 0 &&
      (await evaluate(s, "document.querySelectorAll('#map .leaflet-tile-loaded').length")) > 0, `tiles ${tiles.requests}`);
    check("map: opened at the default point (no answer yet), no GPS asked", Math.abs(m0.lat - 35.681236) < 1e-4 && Math.abs(m0.lng - 139.767125) < 1e-4 && (await evaluate(s, "window.__geo")) === 0);
    check("map: focus on the map; nothing selected; confirm disabled", (await evaluate(s, "document.activeElement===document.getElementById('map')")) &&
      m0.selected === null && (await evaluate(s, "document.getElementById('map-confirm').disabled")) && (await evaluate(s, "document.getElementById('map-selected').textContent")).includes("タップ"));
    check("map: the tile attribution is shown (地理院タイル)", (await evaluate(s, "document.querySelector('#map .leaflet-control-attribution').textContent")).includes("地理院タイル"));
    const calls0 = await apiCalls();

    // drag: the map moves, nothing is selected, nothing is asked
    let b = await mapBox();
    const cx = b.x + b.w / 2, cy = b.y + b.h / 2;
    await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: cx, y: cy }] }, s);
    for (let i = 1; i <= 8; i++) await send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: cx - i * 15, y: cy - i * 8 }] }, s);
    await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] }, s);
    await sleep(500);
    let m1 = await mstate();
    check("map: drag moves the map, selects nothing, asks nothing", (m1.lat !== m0.lat || m1.lng !== m0.lng) && m1.selected === null && (await apiCalls()) === calls0,
      JSON.stringify([m0.lat, m0.lng, m1.lat, m1.lng]));
    // pinch (a touch gesture) and the zoom button: the zoom changes, nothing is selected or asked
    const z0 = m1.zoom;
    try { await send("Input.synthesizePinchGesture", { x: cx, y: cy, scaleFactor: 2.2, relativeSpeed: 800, gestureSourceType: "touch" }, s); } catch (e) { /* recorded below */ }
    await sleep(700);
    const zPinch = (await mstate()).zoom;
    check("map: pinch zooms in", zPinch > z0, `${z0} -> ${zPinch}`);
    await evaluate(s, "document.querySelector('#map .leaflet-control-zoom-out').click()");
    await sleep(400);
    m1 = await mstate();
    check("map: zoom button zooms out; still nothing selected or asked", m1.zoom < zPinch && m1.selected === null && (await apiCalls()) === calls0);
    await waitTiles(["ok"]);

    // tap: that point is selected (6 fraction digits), the marker is placed there; a second tap moves it
    b = await mapBox();
    const t1 = [Math.round(b.x + b.w * 0.3), Math.round(b.y + b.h * 0.4)];   // whole pixels (touch points are)
    const want1 = await expectAt(...t1);
    await tap(...t1);
    m1 = await mstate();
    const pin = await evaluate(s, "(()=>{const p=document.querySelectorAll('#map .hr-map-pin-selected');if(p.length!==1)return null;const r=p[0].getBoundingClientRect();return {x:r.left+r.width/2,y:r.bottom}})()");
    // the touch lands within about half a device pixel of the point asked; 1e-5 degrees is about 1 m
    const near = (a, w) => !!a && Math.abs(Number(a.lat) - Number(w.lat)) < 1e-5 && Math.abs(Number(a.lon) - Number(w.lon)) < 1e-5;
    check("map: a tap selects that point; the coordinates shown are the selection", near(m1.selected, want1) &&
      (await evaluate(s, "document.getElementById('map-selected').textContent")) === `${m1.selected.lat}, ${m1.selected.lon}`, JSON.stringify([m1.selected, want1]));
    check("map: the marker at the tapped point", pin && Math.abs(pin.x - t1[0]) < 3 && Math.abs(pin.y - t1[1]) < 3, JSON.stringify([pin, t1]));
    const t2 = [Math.round(b.x + b.w * 0.7), Math.round(b.y + b.h * 0.65)];
    const near2 = await expectAt(...t2);
    await tap(...t2);
    m1 = await mstate();
    const want2 = m1.selected;      // from here: the selection the page shows, which must be exactly what is sent
    check("map: a second tap moves the one marker; still nothing asked", near(want2, near2) &&
      (await evaluate(s, "document.getElementById('map-selected').textContent")) === `${want2.lat}, ${want2.lon}` &&
      (await evaluate(s, "document.querySelectorAll('#map .hr-map-pin-selected').length")) === 1 && (await apiCalls()) === calls0);
    check("map: the dialog fits the phone width", await evaluate(s, "(()=>{const r=document.getElementById('map-dialog').getBoundingClientRect();return r.left>=0&&r.right<=window.innerWidth})()"));
    const shotView = async (name) => { const r = await send("Page.captureScreenshot", { format: "png" }, s); writeFileSync(join(OUT, name), Buffer.from(r.data, "base64")); };
    await shotView("60-map-selected-390.png");

    // confirm: exactly the selected text goes to the Location API; the UI-2 result screen; focus back
    await evaluate(s, "document.getElementById('map-confirm').click()");
    check("map: confirm closes the map and asks the API once with the selected coordinates", (await settled(s)) === "done" &&
      !(await evaluate(s, "document.getElementById('map-dialog').open")) && (await apiCalls()) === calls0 + 1 &&
      (await lastUrl()) === `?lat=${want2.lat}&lon=${want2.lon}`, await lastUrl());
    t = await text(s);
    check("map: heading 選択地点; coordinates as sent; the result screen", /^選択地点\s*推定住所/m.test(t) && t.includes(`${want2.lat}, ${want2.lon}`) &&
      JSON.stringify(await evaluate(s, "[...document.querySelectorAll('.hr-hz')].map(c=>c.dataset.state)")) === JSON.stringify(["in", "out", "hold", "na"]));
    check("map: the card with 地図から選ぶ gives way to the answer, the focus goes on there", await evaluate(s, "document.activeElement===document.getElementById('refresh')"));
    await shot(s, "61-map-result-390.png", 390);
    // register the selected point (UI-3A, format unchanged)
    await evaluate(s, "document.getElementById('save-place').click()");
    await evaluate(s, "document.getElementById('save-name').value='地図で選んだ場所';document.querySelector('#save-form button[type=submit]').click()");
    const storedMap = JSON.parse(await evaluate(s, "localStorage.getItem('hererisk.places')"));
    check("map: the selected point can be registered (lat / lon as sent)", storedMap.version === 1 && storedMap.places.some((p) => p.name === "地図で選んだ場所" && p.lat === want2.lat && p.lon === want2.lon));

    // cancel / Escape: the shown result stays; nothing asked; the map opens at the shown answer's point
    await evaluate(s, "document.getElementById('bar-coords').click()");        // with an answer: in the panel of 「座標」
    const before = await text(s);
    const calls1 = await apiCalls();
    await evaluate(s, "document.getElementById('other-map').click()");
    await waitTiles(["ok"]);
    m1 = await mstate();
    check("map: reopened at the point of the answer on screen", Math.abs(m1.lat - Number(want2.lat)) < 1e-5 && Math.abs(m1.lng - Number(want2.lon)) < 1e-5 && m1.selected === null);
    b = await mapBox();
    await tap(Math.round(b.x + b.w * 0.2), Math.round(b.y + b.h * 0.3));
    await evaluate(s, "document.getElementById('map-cancel').click()");
    await sleep(200);
    check("map: cancel keeps the result and asks nothing", !(await evaluate(s, "document.getElementById('map-dialog').open")) && (await apiCalls()) === calls1 && (await text(s)) === before);
    await evaluate(s, "document.getElementById('other-map').click()");
    await waitTiles(["ok"]);
    await pressKey(s, "Escape", "Escape", 27);
    await sleep(200);
    check("map: Escape closes; the result stays", !(await evaluate(s, "document.getElementById('map-dialog').open")) && (await apiCalls()) === calls1 && (await text(s)) === before &&
      (await evaluate(s, "document.activeElement===document.getElementById('other-map')")));

    // keyboard only: arrows pan, + zooms, 「地図の中心を選ぶ」 selects the centre, Enter on confirm asks
    await evaluate(s, "document.getElementById('map-open').click()");
    await waitTiles(["ok"]);
    const k0 = await mstate();
    await pressKey(s, "ArrowRight", "ArrowRight", 39); await sleep(400);
    await pressKey(s, "+", "Equal", 187); await sleep(500);
    const k1 = await mstate();
    check("map: keyboard pans (arrow) and zooms (+) without selecting", k1.lng > k0.lng && k1.zoom === k0.zoom + 1 && k1.selected === null, JSON.stringify([k0, k1]));
    await waitTiles(["ok"]);
    await evaluate(s, "document.getElementById('map-center').focus()");
    await pressKey(s, "Enter", "Enter", 13); await sleep(200);
    const k2 = await mstate();
    const wantC = await evaluate(s, "(()=>{const c=window.HereRiskMap.state().center;return window.HereRiskView.mapCoordinate(c.lat,c.lng)})()");
    check("map: 「地図の中心を選ぶ」 selects the centre", JSON.stringify(k2.selected) === JSON.stringify(wantC));
    await evaluate(s, "document.getElementById('map-confirm').focus()");
    await pressKey(s, "Enter", "Enter", 13);
    check("map: Enter on 「この地点を調べる」 asks the API", (await settled(s)) === "done" && (await lastUrl()) === `?lat=${wantC.lat}&lon=${wantC.lon}`);
    check("map: no GPS asked at any time", (await evaluate(s, "window.__geo")) === 0);
    check("map: no horizontal scroll", await noHScroll(s));
    check("map: no CSP violation", (await evaluate(s, "window.__csp.length")) === 0, await evaluate(s, "window.__csp.join(' | ')"));

    // tile failure: clearly an error of the background map; no selection on a blank map; typed input still works
    tiles.mode = "fail";
    s = await newPage(PHONE);
    await open(s, P.ui1);
    await evaluate(s, "document.getElementById('map-open').click()");
    const fs = await waitTiles(["failed"]);
    b = await mapBox();
    await send("Input.dispatchMouseEvent", { type: "mousePressed", x: b.x + b.w / 2, y: b.y + b.h / 2, button: "left", clickCount: 1 }, s);
    await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: b.x + b.w / 2, y: b.y + b.h / 2, button: "left", clickCount: 1 }, s);
    await sleep(300);
    const fmsg = await evaluate(s, "document.getElementById('map-tiles-msg').hidden?'':document.getElementById('map-tiles-msg').textContent");
    check("map: tile failure shown as a background-map error", fs === "failed" && fmsg.includes("背景地図を読み込めませんでした") && !fmsg.includes("Location API") &&
      (await evaluate(s, "document.getElementById('map-frame').classList.contains('failed')")));
    check("map: no selection on a failed background (tap ignored, buttons off)", (await mstate()).selected === null &&
      (await evaluate(s, "document.getElementById('map-confirm').disabled && document.getElementById('map-center').disabled")) &&
      (await evaluate(s, "document.querySelectorAll('#map .hr-map-pin-selected').length")) === 0);
    await shotView("62-map-tiles-failed-390.png");
    await evaluate(s, "document.getElementById('map-close').click()");
    await submit(s, "35.681236", "139.767125");
    check("map: after a tile failure typed coordinates still work", (await settled(s)) === "done");
    tiles.mode = "ok";

    // the Location API down: told as the API's failure (not the map's)
    s = await newPage(PHONE);
    await open(s, P.ui3);
    await evaluate(s, "document.getElementById('map-open').click()");
    await waitTiles(["ok"]);
    await evaluate(s, "document.getElementById('map-center').click()");
    await evaluate(s, "document.getElementById('map-confirm').click()");
    check("map: an API failure after a map selection is the API's message", (await settled(s)) === "api_failed" && (await stateText(s)).includes("Location APIに接続できませんでした"));

    // desktop: the dialog is centred and the flow works the same
    s = await newPage(DESKTOP);
    await open(s, P.ui1);
    await evaluate(s, "document.getElementById('map-open').click()");
    await waitTiles(["ok"]);
    b = await mapBox();
    const dx = Math.round(b.x + b.w * 0.6), dy = Math.round(b.y + b.h * 0.45);
    const wantD = await expectAt(dx, dy);
    await send("Input.dispatchMouseEvent", { type: "mousePressed", x: dx, y: dy, button: "left", clickCount: 1 }, s);
    await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: dx, y: dy, button: "left", clickCount: 1 }, s);
    await sleep(400);
    const selD = (await mstate()).selected;
    check("[1280] map: a click selects that point", !!selD && Math.abs(Number(selD.lat) - Number(wantD.lat)) < 1e-5 && Math.abs(Number(selD.lon) - Number(wantD.lon)) < 1e-5);
    check("[1280] map: the dialog centred, not full width", await evaluate(s, "(()=>{const r=document.getElementById('map-dialog').getBoundingClientRect();return r.width<=920&&r.left>100})()"));
    await shotView("63-map-selected-1280.png");
    await evaluate(s, "document.getElementById('map-confirm').click()");
    check("[1280] map: confirm -> the result", (await settled(s)) === "done" && /^選択地点\s*推定住所/m.test(await text(s)));
    await shot(s, "64-map-result-1280.png", 1280);
    check("[1280] map: no CSP violation", (await evaluate(s, "window.__csp.length")) === 0, await evaluate(s, "window.__csp.join(' | ')"));
  }

  // 4e. Phase UI-3C: the surroundings map (folded, nothing loaded; layers; full screen; touch), the buttons to the cards
  if (part("around")) for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]]) {
    const A = (name, ok, detail) => check(`[${w}] ${name}`, ok, detail);
    const st = () => evaluate(s, "(()=>{const x=window.HereRiskMap.around.state();return {...x,center:x.center&&[x.center.lat,x.center.lng]}})()");
    const ready = async () => { for (let i = 0; i < 200; i++) { const x = await st(); if (x.loaded && ["ok", "partial", "failed"].includes(x.tileState)) return x; await sleep(50); } return st(); };
    const js = (e) => evaluate(s, e);
    const click = (id) => js(`document.getElementById('${id}').click()`);
    const shown = (id) => js(`(()=>{const e=document.getElementById('${id}');return !!e&&e.getClientRects().length>0})()`);
    const calls = () => js("performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/v1/location')).length");
    const view = (x) => JSON.stringify([x.center, x.zoom, x.layers]);
    // the same view: zoom and layers equal, the centre within 1.5 px (Leaflet keeps it on whole pixels)
    const px = (a, b) => Math.hypot(a.center[0] - b.center[0], (a.center[1] - b.center[1]) * Math.cos(a.center[0] * Math.PI / 180)) * 111320 /
      (156543 * Math.cos(a.center[0] * Math.PI / 180) / 2 ** a.zoom);
    const same = (a, b) => a.zoom === b.zoom && JSON.stringify(a.layers) === JSON.stringify(b.layers) && px(a, b) < 1.5;
    const shotView = async (name) => { const r = await send("Page.captureScreenshot", { format: "png" }, s); writeFileSync(join(OUT, name), Buffer.from(r.data, "base64")); };
    const centre = () => js("(()=>{const r=document.getElementById('around-map').getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()");
    const touch = (type, pts) => send("Input.dispatchTouchEvent", { type, touchPoints: pts.map(([x, y], id) => ({ x, y, id })) }, s);
    const mouse = (type, x, y, more = {}) => send("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1, ...more }, s);
    const drag = async (x, y, dx, dy) => {
      if (w === 390) {
        await touch("touchStart", [[x, y]]);
        for (let i = 1; i <= 8; i++) { await touch("touchMove", [[x + dx * i / 8, y + dy * i / 8]]); await sleep(16); }
        await touch("touchEnd", []);
      } else {
        await mouse("mouseMoved", x, y, { buttons: 0, button: "none" });
        await mouse("mousePressed", x, y);
        for (let i = 1; i <= 8; i++) { await mouse("mouseMoved", x + dx * i / 8, y + dy * i / 8); await sleep(16); }
        await mouse("mouseReleased", x + dx, y + dy);
      }
      await sleep(700);
    };
    tiles.mode = "ok"; tiles.requests = 0;
    s = await newPage(metrics);
    await open(s, P.ui1);
    await js("localStorage.clear()");
    if (w === 390) await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 }, s);
    await ask(s, "35.681236", "139.767125");
    await sleep(300);
    A("around: always shown (Phase UI-4A), the layers folded", (await shown("around-map")) && !(await shown("around-panel")) && tiles.requests > 0);
    await shot(s, `70-ui3c-initial-${w}.png`, w);

    let x0 = await ready();
    await click("around-panel-btn");
    A("around: the map at the point, zoom 16, all four layers", x0.tileState === "ok" && tiles.requests > 0 && x0.zoom === 16 && Math.abs(x0.center[0] - 35.681236) < 2e-5 && Math.abs(x0.center[1] - 139.767125) < 2e-5 &&
      x0.layers.length === 4, JSON.stringify(x0));
    A("around: the marker at the centre with its label; attribution; the map's height", await js(`(()=>{const f=document.querySelector('#around .u3-map').getBoundingClientRect(),p=document.querySelector('#around .hr-map-pin-selected').getBoundingClientRect();
      return Math.abs(p.left+p.width/2-f.left-f.width/2)<3&&Math.abs(p.bottom-f.top-f.height/2)<3&&Math.round(f.height)===${w === 390 ? 360 : 400}&&document.querySelector('#around .hr-map-pin .u3-pin-label').textContent==='指定地点'&&
        document.querySelector('#around .leaflet-control-attribution').textContent.includes('地理院タイル')})()`));
    A("around: five sources drawn apart, the order of the panes fixed, marked as synthetic", (await js("['storm_surge','tsunami','flood','landslide'].map(h=>{const p=document.querySelector('.leaflet-u3-'+h+'-pane');return getComputedStyle(p).zIndex+':'+p.querySelectorAll('path').length}).join()")) ===
      "410:1,420:1,430:2,440:2" && (await shown("around-badge")) && (await shown("around-layers")) && !(await shown("around-none")));
    A("around: the patterns and broken lines", (await js("['tsunami','storm_surge','flood'].flatMap(h=>[...document.querySelectorAll('.leaflet-u3-'+h+'-pane path')]).map(p=>p.getAttribute('fill')+'/'+p.getAttribute('stroke-dasharray')).join()")) ===
      "url(#u3-pt-tsunami)/null,url(#u3-pt-surge)/2 3,rgba(79,169,214,0.30)/null,rgba(79,169,214,0.22)/7 4" && (await js("document.querySelectorAll('#around-map pattern').length")) === 3);      // the third one: official tsunami zones only
    await click("around-legend-btn");
    A("around: the legend, one row per source", (await shown("around-legend")) && (await js("document.querySelectorAll('#around-legend .u3-lg svg rect').length")) === 5);
    await shot(s, `71-ui3c-map-open-${w}.png`, w);
    await click("around-legend-btn");
    await click("around-panel-btn");

    if (w === 1280) {                                  // the narrowest two-column width: four buttons still in a row
      await send("Emulation.setDeviceMetricsOverride", { ...DESKTOP, width: 960 }, s); await sleep(300);
      const n = await js("(()=>{const a=[...document.querySelectorAll('.u3-nav')];return {rows:new Set(a.map(x=>Math.round(x.getBoundingClientRect().top))).size,cut:a.some(x=>x.scrollWidth>x.clientWidth),name:Math.max(...a.map(x=>x.querySelector('.u3-nav-nm').getBoundingClientRect().height))}})()");
      check("[960] nav: four in a row, nothing cut, names on one line, no horizontal scroll", n.rows === 1 && !n.cut && n.name < 24 && (await noHScroll(s)), JSON.stringify(n));
      await shot(s, "76-ui3c-960.png", 960);
      await send("Emulation.setDeviceMetricsOverride", metrics, s); await sleep(300);
    }

    // layers: each on its own; not tied to the buttons below
    await js("document.querySelector('.u3-ly[data-hazard=tsunami]').click()");
    A("around: one layer off, the others stay", JSON.stringify((await st()).layers.sort()) === JSON.stringify(["flood", "landslide", "storm_surge"]) &&
      (await js("document.querySelector('.leaflet-u3-tsunami-pane').querySelectorAll('path').length===0&&document.querySelector('.u3-ly[data-hazard=tsunami]').getAttribute('aria-pressed')==='false'")));
    const n0 = await calls();

    // moving: no result changes, nothing asked; 「判定地点に戻る」
    const before = await js("document.getElementById('place').innerText");
    await js("document.getElementById('around').scrollIntoView({block:'center',behavior:'instant'})");
    A("around: no 判定地点に戻る while the point is in the centre", !(await shown("around-recenter")));
    let [cx, cy] = await centre();
    if (w === 1280) {
      await drag(cx - 100, cy + 60, 120, 40);
      A("around: the mouse drags the map", (await st()).center[1] < x0.center[1]);
      const z = (await st()).zoom, y = await js("window.scrollY");
      await send("Input.dispatchMouseEvent", { type: "mouseWheel", x: cx, y: cy, deltaX: 0, deltaY: 120 }, s);
      await sleep(600);
      A("around: the wheel scrolls the page, not the map", (await st()).zoom === z && (await js("window.scrollY")) > y);
    } else {
      const y = await js("window.scrollY");
      await touch("touchStart", [[cx - 60, cy]]);
      for (let i = 1; i <= 8; i++) { await touch("touchMove", [[cx - 60, cy - i * 10]]); await sleep(16); }
      await touch("touchEnd", []);
      await sleep(700);
      const x1 = await st();
      A("around: one finger moves the map, the page stays", (await js("window.scrollY")) === y && x1.center[0] < x0.center[0] - 1e-5 && x1.zoom === x0.zoom, `scroll ${y} -> ${await js("window.scrollY")}, ${view(x1)}`);
      const y2 = await js("window.scrollY");
      await touch("touchStart", [[cx - 60, cy], [cx + 20, cy]]);
      for (let i = 1; i <= 8; i++) { await touch("touchMove", [[cx - 60 + i * 8, cy + i * 5], [cx + 20 + i * 8, cy + i * 5]]); await sleep(16); }
      await touch("touchEnd", []);
      await sleep(700);
      const x2 = await st();
      A("around: two fingers move the map, the page stays", x2.center[1] < x1.center[1] && x2.center[0] > x1.center[0] && x2.zoom === 16 && (await js("window.scrollY")) === y2, JSON.stringify(x2.center));
    }
    A("around: moving asks nothing, the result stays", (await calls()) === n0 && (await js("document.getElementById('place').innerText")) === before);
    A("around: 判定地点に戻る appears", await shown("around-recenter"));

    // the panel opened and closed, full screen and back: the same view
    await js("document.querySelector('#around .leaflet-control-zoom-out').click()");
    await sleep(600);
    const v = await st();
    await click("around-panel-btn"); await sleep(100);
    await click("around-panel-btn"); await sleep(300);
    A("around: the panel changes nothing of the centre, zoom and layers", same(await st(), v) && v.zoom === 15, view(v));
    const scroll = await js("window.scrollY");
    await js("document.getElementById('around-full').focus();document.getElementById('around-full').click()");
    await sleep(400);
    const f = await js(`(()=>{const e=document.getElementById('around'),r=e.getBoundingClientRect(),side=document.querySelector('.u3-fsside').getBoundingClientRect(),m=document.querySelector('#around .u3-map').getBoundingClientRect();
      return {all:r.left===0&&r.top===0&&r.width===innerWidth&&r.height===innerHeight,role:e.getAttribute('role')+e.getAttribute('aria-modal'),focus:document.activeElement.id,
        inert:document.querySelector('.u3-sel').closest('[inert]')!==null&&document.getElementById('place').inert&&document.querySelector('header').inert&&!e.closest('[inert]'),
        lock:getComputedStyle(document.documentElement).overflowY,side:Math.round(side.width),right:side.left>=m.right,below:side.top>=m.bottom,map:Math.round(m.height)}})()`);
    A("around: full screen: whole window, a modal dialog, focus on 閉じる, the rest inert", f.all && f.role === "dialogtrue" && f.focus === "around-close" && f.inert && f.lock === "hidden" &&
      (w === 1280 ? f.side === 320 && f.right : f.below) && f.map > 300, JSON.stringify(f));
    A("around: full screen keeps the view", same(await st(), v), view(await st()));
    await click("around-legend-btn"); await sleep(300);
    await shotView(`72-ui3c-full-${w}.png`);
    await click("around-legend-btn"); await sleep(200);
    [cx, cy] = await centre();
    const pageY = await js("window.scrollY");
    await drag(cx, cy, 80, 30);
    const v2 = await st();
    A("around: full screen: one finger / the mouse moves the map, the page does not scroll", v2.center[1] < v.center[1] && (await js("window.scrollY")) === pageY);
    if (w === 1280) {
      await send("Input.dispatchMouseEvent", { type: "mouseWheel", x: cx, y: cy, deltaX: 0, deltaY: -240 }, s);
      await sleep(900);
      A("around: full screen: the wheel zooms", (await st()).zoom > v2.zoom);
    }
    const v3 = await st();
    await pressKey(s, "Escape", "Escape", 27);
    await sleep(300);
    A("around: Escape closes; focus on the full-screen button (a phone has none: 層); the page where it was; the view kept", !(await st()).full && (await js("document.activeElement.id")) === (w === 1280 ? "around-full" : "around-panel-btn") &&
      (await js("window.scrollY")) === scroll && same(await st(), v3) && (await js("document.querySelectorAll('[inert]').length===0&&!document.getElementById('around').hasAttribute('role')")), `${scroll} ${await js("window.scrollY")}`);
    await click("around-recenter"); await sleep(200);
    const v4 = await st();
    A("around: 判定地点に戻る puts the point in the centre and goes away", px(v4, x0) < 1.5 && v4.zoom === v3.zoom && !(await shown("around-recenter")));

    // a new answer: still open, the same map at the new point; layers as chosen
    await ask(s, "35.69", "139.75");
    await sleep(300);
    const v5 = await st();
    A("around: a new answer keeps it open and moves the map and the marker", (await shown("around-map")) && Math.abs(v5.center[0] - 35.69) < 2e-5 && Math.abs(v5.center[1] - 139.75) < 2e-5 && v5.layers.length === 3 &&
      (await js("document.querySelectorAll('#around .hr-map-pin-selected').length")) === 1);

    // the buttons: words as the chips, the card reached, highlighted, focused; the way back
    A("nav: states as on the cards", (await js("[...document.querySelectorAll('.u3-nav')].map(a=>a.className.split(' ')[1]+' '+[...a.querySelectorAll('.u3-st,small')].map(x=>x.textContent).join(' ')).join('|')")) ===
      "st-in 区域内|st-out 区域外 安全の意味ではありません|st-hold 判定保留 理由を確認|st-na 利用不可 詳細を確認");
    for (const [i, id] of ["hz-flood", "hz-tsunami", "hz-surge", "hz-land"].entries()) {
      const key = i % 2 === 1;
      await js(`window.scrollTo({top:0,behavior:'instant'});document.querySelectorAll('.u3-nav')[${i}].focus({preventScroll:true})`);
      if (key) await pressKey(s, "Enter", "Enter", 13); else await js(`document.querySelectorAll('.u3-nav')[${i}].click()`);
      const lit = await js(`document.querySelectorAll('.u3-hl').length===1&&document.getElementById('${id}').classList.contains('u3-hl')&&document.activeElement.id==='${id}'`);
      await sleep(900);
      const at = await js(`(()=>{const r=document.getElementById('${id}').getBoundingClientRect();return {top:Math.round(r.top),end:Math.abs(innerHeight+scrollY-document.documentElement.scrollHeight)<2}})()`);
      A(`nav: ${id} (${key ? "Enter" : "click"}): the card 12px below the top, highlighted, focused`, lit && (at.top === 12 || (at.end && at.top > 0)), JSON.stringify([lit, at]));
      if (i === 0) await shotView(`73-ui3c-nav-flood-${w}.png`);
    }
    await sleep(1200);
    A("nav: the highlight ends", (await js("document.querySelectorAll('.u3-hl').length")) === 0);
    await js("document.querySelector('#hz-land .u3-back').click()"); await sleep(900);
    A("nav: 状態の一覧に戻る", (await js("document.activeElement.id")) === "rel-title" && (await js("document.getElementById('rel-title').getBoundingClientRect().top")) >= 0);
    await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] }, s);
    await js("window.scrollTo(0,0);document.querySelector('.u3-nav').click()");
    A("nav: reduced motion: at once, a still frame", (await js("(()=>{const c=document.getElementById('hz-flood'),g=getComputedStyle(c);const top=Math.round(c.getBoundingClientRect().top),end=Math.abs(innerHeight+scrollY-document.documentElement.scrollHeight)<2;return (top===12||end&&top>0)+g.animationName+(g.boxShadow!=='none')})()")) === "truenonetrue");
    await send("Emulation.setEmulatedMedia", { features: [] }, s);

    // the saved list is full: told on the card, the button stays
    await js(`localStorage.setItem('hererisk.places', JSON.stringify({format:'hererisk-places',version:1,places:Array.from({length:30},(_,i)=>({id:'p-'+String(i).padStart(8,'0'),name:'場所'+i,lat:'35',lon:'139'}))}))`);
    await open(s, P.ui1);
    await ask(s, "35.69", "139.75");
    await js("document.getElementById('save-place').click()");
    A("register: with 30 places the button can be pressed and tells the limit", (await js("document.getElementById('save-msg').textContent")).includes("30件まで") && !(await shown("save-form")) && !(await js("document.getElementById('save-place').disabled")));
    // the place on screen is deleted: only a point from then on
    await js("document.querySelector('.u3-place-pick').click()"); await settled(s);
    await js("document.querySelector('.u3-more').click();document.querySelectorAll('#place-menu button')[1].click();document.querySelector('#place-menu button').click()");
    A("places: deleting the place on screen leaves a point that can be registered", (await js("document.getElementById('loc-origin').textContent")) === "指定地点" && (await shown("save-place")) && (await js("document.getElementById('places-total').textContent")) === "29件 / 30件");
    A("around: the panel is closed again after a reload", !(await shown("around-panel")));
    A("around: no horizontal scroll, no CSP violation", (await noHScroll(s)) && (await js("window.__csp.length")) === 0, await js("window.__csp.join(' | ')"));

    // a real answer: no zone, no layer control; section failures; the tiles fail
    tiles.mode = "fail";
    s = await newPage(metrics);
    await open(s, P.ui2);
    await ask(s, "8", "139.767125");
    await click("around-panel-btn");
    const r = await ready();
    A("around: real data: the point only, 準備中 told, no badge, no layer control", r.layers.length === 0 && (await js("document.querySelectorAll('#around-map path').length")) === 0 && (await js("document.getElementById('around-none').textContent")) ===
      "ハザードの区域の表示は準備中です。地図には判定地点だけを表示しています。" && (await shown("around-none")) && !(await shown("around-layers")) && !(await shown("around-legend")) && !(await shown("around-badge")));
    A("around: a tile failure is told inside the map's part", r.tileState === "failed" && (await js("document.getElementById('around-msg').textContent")).includes("背景地図を読み込めませんでした"));
    await shot(s, `74-ui3c-real-tiles-failed-${w}.png`, w);
    tiles.mode = "ok";
    await ask(s, "4", "139.8");
    A("nav: several states on one button, with counts", (await js("[...document.querySelectorAll('.u3-nav')[0].querySelectorAll('.u3-st,small')].map(x=>x.textContent).join()")) === "区域内 2,判定保留 1");
    await ask(s, "5", "139");
    A("nav: a failure and 境界付近; the failed card can be reached", (await js("[...document.querySelectorAll('.u3-nav')].slice(0,2).map(a=>a.querySelector('.u3-nav-st').innerText.replace(/\\s+/g,' ')).join('|')")) === "取得失敗 再取得できます|境界付近 区域の境界付近");
    await shot(s, `75-ui3c-failures-${w}.png`, w);
    A("around: no horizontal scroll, no CSP violation (real data)", (await noHScroll(s)) && (await js("window.__csp.length")) === 0);
  }

  // Phase UI-4A: the map from the start, the permission, the heights, holding the map, the summary
  if (part("ui4a")) for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]]) {
    const A = (name, ok, detail) => check(`[${w}] ui4a: ${name}`, ok, detail);
    const js = (e) => evaluate(s, e), click = (id) => js(`document.getElementById('${id}').click()`);
    const shown = (id) => js(`(()=>{const e=document.getElementById('${id}');return !!e&&e.getClientRects().length>0})()`);
    const st = () => js("(()=>{const x=window.HereRiskMap.around.state();return {...x,center:x.center&&[x.center.lat,x.center.lng]}})()");
    const ready = async () => { for (let i = 0; i < 200; i++) { const x = await st(); if (x.loaded && ["ok", "partial", "failed"].includes(x.tileState)) return x; await sleep(50); } return st(); };
    const calls = () => js("performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/v1/location')).map(e=>new URL(e.name).search)");
    const view = async (name) => { const r = await send("Page.captureScreenshot", { format: "png" }, s); writeFileSync(join(OUT, name), Buffer.from(r.data, "base64")); };
    const box = () => js("(()=>{const r=document.getElementById('around-map').getBoundingClientRect();return {x:r.left,y:r.top,w:r.width,h:r.height}})()");
    const touch = (type, pts) => send("Input.dispatchTouchEvent", { type, touchPoints: pts.map(([x, y], id) => ({ x, y, id })) }, s);
    const mouse = (type, x, y) => send("Input.dispatchMouseEvent", { type, x, y, button: type === "mouseMoved" ? "none" : "left", buttons: type === "mousePressed" ? 1 : 0, clickCount: 1 }, s);
    const down = (x, y) => (w === 390 ? touch("touchStart", [[x, y]]) : mouse("mousePressed", x, y));
    const up = (x, y) => (w === 390 ? touch("touchEnd", []) : mouse("mouseReleased", x, y));
    const hold = async (x, y, ms = 700) => { if (w === 1280) await mouse("mouseMoved", x, y); await down(x, y); await sleep(ms); await up(x, y); await sleep(100); };
    const pins = () => js("[...document.querySelectorAll('#around .hr-map-pin-selected .u3-pin-label')].map(x=>x.textContent).join()");
    const geo = () => js("window.__geo");
    const permission = (port, setting) => send("Browser.setPermission", { permission: { name: "geolocation" }, setting, origin: `http://127.0.0.1:${port}` });
    const page = async (port, { script = "", at = { latitude: 8, longitude: 139.767125, accuracy: 40 } } = {}) => {
      s = await newPage(metrics);
      if (w === 390) await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 }, s);
      await send("Emulation.setGeolocationOverride", at, s);
      await send("Page.addScriptToEvaluateOnNewDocument", { source: "window.__geo=0;{const g=Geolocation.prototype,f=g.getCurrentPosition;g.getCurrentPosition=function(...a){window.__geo++;return f.apply(this,a)}}" + script }, s);
      await open(s, port);
      return ready();
    };
    tiles.mode = "ok"; mapApi.list = LIST_DEFAULT; mapApi.tsunami = TSUNAMI_NONE; mapApi.mode = "available"; mapApi.seen = []; mapApi.lists = []; mapApi.delays = [];

    // not decided, denied, no Permissions API: all of Japan, the card, nothing asked
    for (const [name, setting, script] of [["prompt", "prompt", ""], ["denied", "denied", ""], ["no Permissions API", "prompt", "Object.defineProperty(navigator,'permissions',{value:undefined});"]]) {
      await permission(P.ui5, setting);
      const x = await page(P.ui5, { script });
      await sleep(500);
      const islands = await js("(()=>{const r=document.getElementById('around-map').getBoundingClientRect(),a=window.HereRiskMap.around.pointToLatLng(0,0),b=window.HereRiskMap.around.pointToLatLng(r.width,r.height);const e=0.1;return a.lat>=45.6-e&&b.lat<=30.9+e&&a.lng<=129.4+e&&b.lng>=145.9-e})()");
      A(`${name}: the main islands in the frame, the card, no position asked`, x.japan && islands && (await geo()) === 0 && (await shown("locate")) && !(await shown("place")) && (await calls()).length === 0, JSON.stringify([x.zoom, islands]));
      A(`${name}: nothing asked of the map API, no mark, no zone`, mapApi.seen.length === 0 && mapApi.lists.length === 0 && (await js("document.querySelectorAll('#around .leaflet-marker-icon,#around-map path').length")) === 0 && !(await shown("around-locate")));
      A(`${name}: the words on the map`, (await js("document.getElementById('around-japan').textContent")) === (setting === "denied" ? "日本全体" : "日本全体（位置情報の許可前）"));
      if (name === "prompt") {
        await shot(s, `80-ui4a-first-${w}.png`, w);
        const b = await box();
        await hold(b.x + b.w / 2, b.y + b.h / 2);
        A("held on all of Japan: told to zoom in, nothing asked", (await js("document.getElementById('around-press-msg').textContent")) === "地図を拡大してから長押ししてください" && (await calls()).length === 0);
      }
      if (name === "denied") {
        await click("locate");
        A("denied, pressed: the message, the coordinates opened", (await settled(s)) === "position_failed" && (await stateText(s)).includes("許可されていません") && (await shown("lat")) && (await st()).japan);
      }
    }

    // allowed already: the position by itself, once
    await permission(P.ui5, "granted");
    let x = await page(P.ui5);
    A("granted: asked by itself, once, and answered", (await settled(s)) === "done" && (await geo()) === 1 && (await calls()).join() === "?lat=8&lon=139.767125");
    await sleep(900);
    x = await st();
    A("granted: the map at the point, zoom 16, the dot and its accuracy, no pin", x.center[0] === 8 && x.center[1] === 139.767125 && x.zoom === 16 && (await js("document.querySelectorAll('#around .u4-gps').length===1&&document.querySelectorAll('#around .u4-accuracy').length===1")) && (await pins()) === "");
    A("granted: the zones of the new view are asked", mapApi.seen.length > 0 && (await js("document.querySelectorAll('#around .leaflet-u3-flood-zones-pane path').length")) > 0);
    const fold = await js("({map:Math.round(document.querySelector('.u3-map').getBoundingClientRect().height),nav:Math.round(document.getElementById('nav').getBoundingClientRect().bottom),note:Math.round(document.getElementById('nav-note').getBoundingClientRect().bottom),scroll:scrollY})");
    if (w === 390) A("granted: map, summary and the four tiles on the first screen (390 x 844)", fold.map === 360 && fold.nav <= 844 && fold.scroll === 0, JSON.stringify(fold));
    else A("two columns, the map on top of the right one", fold.map === 400 && (await js("(()=>{const a=document.getElementById('sel').getBoundingClientRect(),b=document.getElementById('around').getBoundingClientRect(),c=document.getElementById('place').getBoundingClientRect();return a.right<b.left&&Math.abs(a.top-b.top)<2&&b.bottom<=c.top&&document.getElementById('sel').contains(document.getElementById('first'))})()")) && !(await shown("bar-coords")), JSON.stringify(fold));
    A("tag 現在地; no line about another point", (await js("document.getElementById('loc-origin').textContent")) === "現在地" && !(await shown("back-current")) && !(await js("!!document.querySelector('.u4-rel')")));
    A("the classes of each source on the tile, in its own words; the note; the whole text read out",
      (await js("[...document.querySelectorAll('.u3-nav.hz-flood .u4-line')].map(l=>[...l.children].map(x=>x.textContent).join(' ')).join('|')")) === "東京都 0.5m以上3.0m未満|国土交通省 関東地方整備局 3.0m以上5.0m未満" &&
      (await js("document.querySelector('.u3-nav.hz-flood').getAttribute('aria-label')")) === "洪水、区域内 2、東京都 0.5m以上3.0m未満、国土交通省 関東地方整備局 3.0m以上5.0m未満" && (await shown("nav-note")) && (await js("document.querySelectorAll('.u4-lines').length")) === 1);
    A("the class itself is not cut on the tile", await js("[...document.querySelectorAll('.u4-line b')].every(b=>b.scrollWidth<=b.clientWidth)"));
    await view(`81-ui4a-current-${w}.png`);
    await shot(s, `81-ui4a-current-full-${w}.png`, w);

    // what is not a press: nothing asked
    let b = await box(), n0 = (await calls()).length;
    const cx = Math.round(b.x + b.w * 0.4), cy = Math.round(b.y + b.h * 0.6);
    await hold(cx, cy, 250);
    A("let go before half a second: nothing asked, the ring is gone", (await calls()).length === n0 && (await js("document.querySelectorAll('.u4-press').length")) === 0);
    if (w === 1280) await mouse("mouseMoved", cx, cy);
    await down(cx, cy); await sleep(150);
    const ring = await js("document.querySelectorAll('.u4-press').length+document.querySelector('.u4-press-label').textContent");
    if (w === 390) await touch("touchMove", [[cx + 14, cy]]); else await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: cx + 14, y: cy, button: "left", buttons: 1 }, s);
    await sleep(700); await up(cx + 14, cy); await sleep(700);
    A("moved: the ring was there, nothing asked", ring === "1そのまま押し続けると、この地点を調べます" && (await calls()).length === n0 && (await js("document.querySelectorAll('.u4-press').length")) === 0, ring);
    if (w === 390) {
      await touch("touchStart", [[cx, cy]]); await sleep(100); await touch("touchStart", [[cx, cy], [cx + 70, cy]]); await sleep(700); await touch("touchEnd", []); await sleep(700);
      A("a second finger: nothing asked", (await calls()).length === n0);
    }
    for (const q of ["#around-panel-btn", "#around .leaflet-control-zoom-in"]) {
      const r = await js(`(()=>{const r=document.querySelector('${q}').getBoundingClientRect();return [r.left+r.width/2,r.top+r.height/2]})()`);
      await hold(...r);
      await sleep(500);
    }
    A("held on the buttons of the map: nothing asked", (await calls()).length === n0);
    if (await js("document.getElementById('around').classList.contains('u4-panel-open')")) await click("around-panel-btn");

    // held: the ring, then the point
    b = await box();
    const px = Math.round(b.x + b.w * 0.7), py = Math.round(b.y + b.h * 0.62);
    const want = await js(`(()=>{const c=window.HereRiskMap.around.pointToLatLng(${px - b.x},${py - b.y});return window.HereRiskView.mapCoordinate(c.lat,c.lng)})()`);
    if (w === 1280) await mouse("mouseMoved", px, py);
    const was = await st(), unmoved = (v) => v.zoom === was.zoom && Math.abs(v.center[0] - was.center[0]) < 1e-9 && Math.abs(v.center[1] - was.center[1]) < 1e-9;
    const tip = () => js("(()=>{const r=document.querySelector('#around .hr-map-pin-selected').getBoundingClientRect();return [r.left+14,r.top+38]})()");
    await down(px, py); await sleep(300);
    const early = (await calls()).length, inside = await js("(()=>{const l=document.querySelector('.u4-press-label span').getBoundingClientRect(),m=document.getElementById('around-map').getBoundingClientRect();return l.left>=m.left&&l.right<=m.right&&l.bottom<=m.bottom&&!document.querySelector('.hr-map-pin-selected')})()");
    await view(`82-ui4a-press-${w}.png`);
    await sleep(500); await up(px, py);
    A("held: asked after half a second, not before", early === n0 && inside && (await settled(s)) === "done" && (await calls()).length === n0 + 1);
    const sent = new URLSearchParams((await calls()).pop());
    A("held: that point is asked, 6 digits", Math.abs(sent.get("lat") - want.lat) < 2e-5 && Math.abs(sent.get("lon") - want.lon) < 2e-5 && /^\d+\.\d{1,6}$/.test(sent.get("lat")), JSON.stringify([want, sent.toString()]));
    const there = await st();
    const at = await tip();
    A("held: the map does not move, the pin where it was held, the way to the centre offered", unmoved(there) && Math.hypot(at[0] - px, at[1] - py) < 2.5 && (await shown("around-recenter")), JSON.stringify([at, px, py]));
    await click("refresh"); await settled(s); await sleep(100);
    A("再取得 of that point: the map does not move either", unmoved(await st()) && (await pins()) === "選択地点");
    A("held: the pin 選択地点, the dot stays, the tag, where it is", (await pins()) === "選択地点" && (await js("document.querySelectorAll('.u4-gps').length")) === 1 && (await js("document.getElementById('loc-origin').textContent")) === "選択地点" &&
      /^現在地から(北|北東|東|南東|南|南西|西|北西)へ約\d+m・まだ現在地の結果ではありません$/.test(await js("document.querySelector('.u4-rel').textContent")), await js("document.querySelector('.u4-rel').textContent"));
    A("held once: the words about holding are gone", !(await shown("around-tip")));
    await sleep(900);
    await view(`83-ui4a-selected-${w}.png`);

    // back to the current position's answer: nothing asked
    const n1 = (await calls()).length, g1 = await geo();
    await js("document.getElementById('back-current').focus()"); await click("back-current"); await sleep(300);
    x = await st();
    A("現在地の結果に戻る: the answer before, the map there, nothing asked", (await calls()).length === n1 && (await geo()) === g1 && (await js("document.getElementById('loc-origin').textContent")) === "現在地" && Math.abs(x.center[0] - 8) < 2e-5 && (await pins()) === "" && (await js("document.activeElement.id")) === "refresh");

    // the heights
    const size = { s: w === 390 ? 200 : 280, m: w === 390 ? 360 : 400, l: 600 }, seen = [];
    for (const h of ["l", "s", "m"]) {
      await js(`document.querySelector('#heights [data-h=${h}]').click()`); await sleep(100);
      const y = await st();
      seen.push([h, await js("Math.round(document.querySelector('.u3-map').getBoundingClientRect().height)") === size[h], Math.abs(y.center[0] - 8) < 2e-5 && Math.abs(y.center[1] - 139.767125) < 2e-5, (await js("localStorage.getItem('hererisk.mapHeight')")) === h,
        (await js("[...document.querySelectorAll('#heights button')].filter(b=>b.getAttribute('aria-pressed')==='true').map(b=>b.dataset.h).join()")) === h]);
      if (h === "l" && w === 390) {
        A("大: one line and the states only in place of the summary", (await shown("strip")) && (await shown("mini")) && !(await shown("place")) && !(await shown("relation")) && (await js("[...document.querySelectorAll('#mini a')].map(a=>a.textContent).join('|')")) === "洪水 区域内 2|津波 区域外 1|高潮 利用不可|土砂災害 利用不可");
        await view("84-ui4a-large-390.png");
      }
      if (h === "l" && w === 1280) A("大: the summary stays on a wide screen", !(await shown("strip")) && (await shown("place")) && (await shown("relation")));
      if (h === "s") await view(`86-ui4a-small-${w}.png`);
    }
    A("小・標準・大: the height, the point in the centre, the step kept", seen.every((v) => v.slice(1).every(Boolean)), JSON.stringify(seen));
    const steps = [];
    for (let i = 0; i < 3; i++) { await click("height-next"); steps.push(await js("localStorage.getItem('hererisk.mapHeight')")); }
    A("the handle: the next step, round", steps.join() === "l,s,m", steps.join());
    const tops = [];
    for (let i = 0; i < 3; i++) {                                  // the buttons at the top: which are there, none over another
      tops.push(await js(`(()=>{const r=['around-panel-btn','around-full'].map(i=>document.getElementById(i)).concat([...document.querySelectorAll('#around .leaflet-bar a')]).map(e=>e.getBoundingClientRect()),on=r.filter(x=>x.width);
        return (r[1].width>0)+' '+on.length+' '+on.every((a,i)=>on.every((b,j)=>i===j||a.right<=b.left+1||b.right<=a.left+1||a.bottom<=b.top+1||b.bottom<=a.top+1))})()`));
      await click("height-next"); await sleep(100);
    }
    A("the full-screen button: on a PC, not on a phone; no button over another", tops.every((v) => v === (w === 1280 ? "true 4 true" : "false 3 true")), tops.join());
    if (w === 390) {
      const move = async () => { const r = await box(), x0 = r.x + r.w / 2, y0 = r.y + r.h * 0.6; await touch("touchStart", [[x0, y0]]); for (let i = 1; i <= 8; i++) { await touch("touchMove", [[x0, y0 - i * 12]]); await sleep(16); } await touch("touchEnd", []); await sleep(700); };
      for (const name of ["標準", "大", "小"]) {
        const c = (await st()).center; await move();
        A(`${name}: one finger moves the map, the page stays`, (await js("scrollY")) === 0 && (await st()).center[0] < c[0] - 1e-5);
        await click("height-next"); await sleep(200);
      }
      const b = await box(), x0 = b.x + 100, y0 = Math.min(b.y + b.h + 150, 780), c = (await st()).center;
      await touch("touchStart", [[x0, y0]]); for (let i = 1; i <= 8; i++) { await touch("touchMove", [[x0, y0 - i * 12]]); await sleep(16); } await touch("touchEnd", []); await sleep(700);
      A("標準: one finger below the map scrolls the page", (await js("scrollY")) > 20 && (await st()).center[0] === c[0]);
      await js("scrollTo({top:0,behavior:'instant'})"); await click("height-next"); await sleep(200);
      const r = await box(), fx = r.x + 60, fy = r.y + 300, n2 = (await calls()).length;
      await touch("touchStart", [[fx, fy]]); // as a finger: a move every frame, not waiting for the answers (Leaflet glides only on two moves in the last 50 ms)
      const moves = []; for (let i = 1; i <= 12; i++) { moves.push(touch("touchMove", [[fx + i * 16, fy]])); await sleep(16); }
      moves.push(touch("touchEnd", [])); await Promise.all(moves);
      const gliding = (await st()).moving;
      await hold(fx + 60, fy + 60); await sleep(500);
      A("held while the map still glides: nothing asked", gliding && (await calls()).length === n2, String(gliding));
      await js("document.getElementById('around-recenter').click()"); await sleep(400);
      await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] }, s);
      await touch("touchStart", [[fx + 60, fy + 60]]); await sleep(120);
      A("reduced motion: the ring is whole and still", (await js("(()=>{const g=getComputedStyle(document.querySelector('.u4-ring'));return g.animationName+parseFloat(g.strokeDashoffset)})()")) === "none0");
      await touch("touchEnd", []); await send("Emulation.setEmulatedMedia", { features: [] }, s);
      A("holding opens no menu and selects no words", await js("(()=>{const m=document.getElementById('around-map');return !m.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))&&getComputedStyle(m).userSelect==='none'})()"));
      await js("document.querySelectorAll('#mini a')[1].click()"); await sleep(900);
      A("大: a chip leads to its card, and back", (await js("document.activeElement.id")) === "hz-tsunami" && (await js("document.querySelector('#hz-tsunami .u3-back').click();document.activeElement.parentElement.id")) === "mini");
    } else await click("height-next");
    await click("around-full"); await sleep(200);
    A("full screen: the panel is its own part, the steps are away", (await shown("around-panel")) && !(await shown("heights")) && !(await shown("around-panel-btn")));
    const nf = (await calls()).length, fb = await box(), hx = Math.round(fb.x + fb.w * 0.6), hy = Math.round(fb.y + fb.h * 0.55);
    const told = () => js("document.getElementById('around-press-msg').hidden?'':document.getElementById('around-press-msg').textContent");
    await hold(hx, hy); await settled(s); await sleep(150);
    A("full screen: held: the point is asked, the pin set, full screen stays and tells where the result is", (await calls()).length === nf + 1 && (await st()).full && (await pins()) === "選択地点" && Math.hypot((await tip())[0] - hx, (await tip())[1] - hy) < 2.5 && (await told()) === "判定結果を、レイヤーの欄に表示しました");
    A("full screen: the point's result beside the map is that of the page", (await shown("around-result")) && (await js("document.getElementById('around-result-head').textContent")) === "選択地点の判定結果" &&
      (await js("[...document.querySelectorAll('#around-result-list li')].map(x=>x.textContent).join()")) === (await js("[...document.querySelectorAll('#mini a')].map(x=>x.textContent).join()")));
    await view(`89-ui4a-full-selected-${w}.png`);
    await js("window.__fetch=window.fetch;window.fetch=(u,o)=>String(u).includes('/api/v1/location')?Promise.reject(new TypeError('x')):window.__fetch(u,o);true");
    await hold(hx, hy); await settled(s); await sleep(150);
    A("full screen: no answer: told on the map, full screen stays", (await st()).full && (await told()).startsWith("結果を取得できませんでした") && (await js("document.querySelectorAll('.u4-press').length")) === 0);
    await js("window.fetch=window.__fetch;true");
    await click("around-close"); await sleep(200);
    A("full screen closed: the failure and 再取得 are there", (await shown("retry")));
    await click("retry"); await settled(s); await sleep(100);
    A("full screen closed: the point held there is the one on the page", (await js("document.getElementById('loc-origin').textContent")) === "選択地点" && (await js("!!document.getElementById('back-current')")) && (await shown(w === 390 ? "strip" : "place")));      // a phone at 「大」: one line
    A("full screen closed: the step before", (await st()).height === "l" && (await js("Math.round(document.querySelector('.u3-map').getBoundingClientRect().height)")) === 600);
    await open(s, P.ui5); await settled(s); await sleep(200);
    A("opened again: the same step, nothing else kept", (await st()).height === "l" && (await js("Object.keys(localStorage).join()")) === "hererisk.mapHeight");

    // the panel of layers
    await js("document.querySelector('#heights [data-h=m]').click()"); await sleep(1200);
    A("panel: closed at first; the words about holding are there", !(await shown("around-panel")) && (await shown("around-tip")));
    await click("around-panel-btn"); await sleep(50);
    A("panel: over the map, with the sources and the legend; the words about holding make room", (await shown("around-panel")) && !(await shown("around-tip")) && (await js("document.querySelectorAll('#around-panel .u3-zn').length")) === 2 && (await js("(()=>{const p=document.getElementById('around-panel').getBoundingClientRect(),m=document.querySelector('.u3-map').getBoundingClientRect();return p.top>=m.top&&p.bottom<=m.bottom&&p.left>=m.left&&p.right<=m.right})()")));
    await view(`85-ui4a-panel-${w}.png`);
    await click("around-panel-btn");
    if (w === 390) {
      await click("bar-places");
      A("header: 登録地点 opens right below it, and closes", (await shown("places")) && !(await shown("lat")) && (await js("document.getElementById('places').getBoundingClientRect().top<120")));
      await click("bar-coords");
      A("header: 座標 in its place, with the other ways to choose", (await shown("lat")) && !(await shown("places")) && (await shown("other-map")) && (await shown("other-locate")));
      await click("bar-coords");
      A("header: pressed again: closed", !(await shown("lat")) && !(await shown("sel")));
    }
    // a point without a current position: no way back is offered
    await permission(P.ui5, "prompt");
    await page(P.ui5); await ask(s, "4", "139.8"); await sleep(200);
    A("without a current position: no line, no way back, the pin has its name", !(await js("!!document.querySelector('.u4-rel')")) && !(await shown("back-current")) && !(await shown("around-locate")) && (await pins()) === "指定地点");
    A("three zones of two sources: two lines, then the number of the rest", (await js("[...document.querySelectorAll('.u3-nav.hz-flood .u4-line')].map(l=>l.textContent).join('|')")) === "東京都3.0m以上5.0m未満|関東地方整備局0.5m以上3.0m未満|ほか 1件");
    // the Location API fails after a press: the failure, the card again
    b = await box(); await permission(P.ui3, "prompt");
    A("no horizontal scroll, no CSP violation", (await noHScroll(s)) && (await js("window.__csp.length")) === 0, await js("window.__csp.join(' | ')"));

    // the storage throws: 標準, no error
    await page(P.ui5, { script: "Object.defineProperty(window,'localStorage',{get(){throw new DOMException('no','SecurityError')}});" });
    A("no storage: 標準, the steps still work", (await st()).height === "m" && (await js("document.querySelector('#heights [data-h=s]').click();window.HereRiskMap.around.state().height")) === "s");

    // an automatic request that fails: all of Japan and the card, tried once
    await permission(P.ui5, "granted");
    s = null;
    await page(P.ui5, { at: {} });
    A("granted but no position: the failure, all of Japan, the card, tried once", (await settled(s)) === "position_failed" && (await geo()) === 1 && (await st()).japan && (await shown("locate")) && !(await js("!!document.activeElement&&document.activeElement.id==='lat'")));

    // synthetic data: told on the map and above it
    await permission(P.ui1, "granted");
    await page(P.ui1, { at: { latitude: 35.681236, longitude: 139.767125, accuracy: 30 } });
    await settled(s); await sleep(700);
    A("sample: the badge on the map and the banner", (await shown("around-badge")) && (await js("document.getElementById('banners').innerText")).includes("合成データ"));
    await view(`87-ui4a-sample-current-${w}.png`);
    b = await box(); await hold(Math.round(b.x + b.w * 0.7), Math.round(b.y + b.h * 0.65)); await settled(s); await sleep(500);
    await view(`88-ui4a-sample-selected-${w}.png`);
    A("sample: no CSP violation", (await js("window.__csp.length")) === 0);

    // with --real-api (a UI server that relays both real APIs): the same on real data, for screenshots
    if (REAL) for (const [name, latitude, longitude] of [["chichijima", 27.095, 142.192], ["tokyo", 35.681236, 139.767125]]) {
      await permission(P.ui4, "granted");
      await page(P.ui4, { at: { latitude, longitude, accuracy: 25 } });
      const state = await settled(s);
      for (let i = 0; i < 200; i++) { x = await st(); if (x.zones.length && x.zones.every((z) => !z.loading && z.kind)) break; await sleep(50); }
      const bottom = await js("Math.round(document.getElementById('nav').getBoundingClientRect().bottom)");
      A(`real data, ${name}: answered, the zones drawn, no badge${w === 390 ? ", the tiles on the first screen" : ""}`, state === "done" && x.zones.length > 0 && !(await shown("around-badge")) && (w === 1280 || bottom <= 844), `${bottom} ${x.zones.map((z) => z.dataset + ":" + z.kind)}`);
      await view(`90-ui4a-real-${name}-${w}.png`);
      b = await box(); const ex = Math.round(b.x + b.w * 0.6), ey = Math.round(b.y + b.h * 0.6);
      if (w === 1280) await mouse("mouseMoved", ex, ey);
      await down(ex, ey); await sleep(350); await view(`91-ui4a-real-${name}-press-${w}.png`); await sleep(400); await up(ex, ey);
      await settled(s); await sleep(1800);
      await view(`92-ui4a-real-${name}-selected-${w}.png`);
      await js("document.querySelector('#heights [data-h=l]').click()"); await sleep(1800);
      await view(`93-ui4a-real-${name}-large-${w}.png`);
      await js("document.querySelector('#heights [data-h=m]').click()"); await click("around-panel-btn"); await sleep(300);
      await view(`94-ui4a-real-${name}-panel-${w}.png`);
    }

    // the Location API is down: the failure above the map, no ring, no pin left; the map goes on
    await permission(P.ui3, "granted");
    await page(P.ui3);
    A("the API is down: told, 再取得 offered, no mark left", (await settled(s)) === "api_failed" && (await shown("retry")) && (await shown("around-map")) && (await js("document.querySelectorAll('.u4-press,.hr-map-pin-selected').length")) === 0 && (await shown("locate")));
  }

  // the official zones on the surroundings map (Phase MAP-1C), from the fake map display API
  if (part("zones")) for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]].filter((x) => !WIDTH || x[1] === WIDTH)) {
    const A = (name, ok, detail) => check(`[${w}] zones: ${name}`, ok, detail);
    const js = (e) => evaluate(s, e), click = (id) => js(`document.getElementById('${id}').click()`);
    const shown = (id) => js(`document.getElementById('${id}').getClientRects().length>0`);
    const st = () => js("(()=>{const x=window.HereRiskMap.around.state();return {...x,center:x.center&&[x.center.lat,x.center.lng]}})()");
    const idle = async () => { await sleep(700); for (let i = 0; i < 200; i++) { const x = await st(); if (x.loaded && Object.values(x.lists).every((l) => !l.on || (!l.loading && l.kind)) && x.zones.every((z) => !z.loading && z.kind)) return x; await sleep(25); } return st(); };
    // the panel of layers: closed (if it is open), then open
    const panel = () => js("(async()=>{const a=document.getElementById('around'),b=document.getElementById('around-panel-btn');if(a.classList.contains('u4-panel-open')){b.click();await new Promise(r=>setTimeout(r,100))}b.click()})()");
    const rows = () => js("[...document.querySelectorAll('.u3-zn')].map(e=>e.dataset.kind+'|'+e.innerText).join('\\n')");
    const paths = () => js("['zones','pending'].map(p=>document.querySelectorAll('.leaflet-u3-flood-'+p+'-pane path').length).join()");
    const calls = () => js("performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/v1/location')).length");
    // n times 240 px to the east (Shift + arrow), each as soon as the last has come to rest; -> the rows right then
    const right = (n = 1) => js(`(async()=>{const c=()=>window.HereRiskMap.around.state().center.lng,frame=()=>new Promise(r=>requestAnimationFrame(r));
      document.getElementById('around-map').focus({preventScroll:true});
      for(let i=0;i<${n};i++){const from=c();document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',code:'ArrowRight',keyCode:39,shiftKey:true,bubbles:true}));
        let last=from;for(let k=0;k<600;k++){await frame();const now=c();if(now!==from&&now===last)break;last=now}}
      return [...document.querySelectorAll('.u3-zn')].map(e=>e.dataset.kind+'|'+e.innerText).join(' ')})()`);
    tiles.mode = "ok"; mapApi.mode = "available"; mapApi.seen = []; mapApi.lists = []; mapApi.list = LIST_DEFAULT; mapApi.delays = []; mapApi.most = 0; mapApi.tsunami = TSUNAMI_NONE; mapApi.tsunamiMode = "available";
    s = await newPage(metrics);
    await open(s, P.ui5);
    const before0 = mapApi.seen.length + mapApi.lists.length;
    await ask(s, "8", "139.767125");
    await sleep(400);
    A("before a point nothing is asked", before0 === 0);
    A("asked with the answer; the panel is closed", mapApi.lists.length === 1 && !(await shown("around-panel")), String(mapApi.lists.length));
    await click("around-panel-btn");
    let x = await idle();
    const q = mapApi.seen.map((u) => new URL(u, "http://x").searchParams);
    A("opening asks each data set once, the view and a margin", q.length === 2 && q.map((p) => p.get("dataset")).sort().join() === "local-a31a-2025-13,local-a31a-2025-83" && q.every((p) => p.get("zoom") === "16") &&
      ((b) => b[0] < 139.767125 && b[2] > 139.767125 && b[1] < 8 && b[3] > 8)(q[0].get("bbox").split(",").map(Number)), mapApi.seen.join(" "));
    A("areas filled by class, pending as lines only", (await paths()) === "6,2" && (await js("[...document.querySelectorAll('.leaflet-u3-flood-zones-pane path')].map(p=>p.getAttribute('fill')).join()")) ===
      "#D3EBF7,#55A3D6,#B9BBBE,#D3EBF7,#55A3D6,#B9BBBE" && (await js("[...document.querySelectorAll('.leaflet-u3-flood-pending-pane path')].every(p=>p.getAttribute('fill')==='none')")), await paths());
    const notice = () => js("(()=>{const b=document.getElementById('around-pending');return b.getClientRects().length?b.textContent:''})()");
    A("undecided zones: told under the map, over nothing of it", (await notice()) === "この範囲には、区域の内外を確定できない形状が含まれます。色のない場所も「区域外」とは限りません。" &&
      (await js("document.getElementById('around-pending').getBoundingClientRect().top>=document.querySelector('#around .u3-map').getBoundingClientRect().bottom-1")), await notice());
    await js("document.querySelectorAll('.u3-ly')[0].click()"); const off = await notice(); await js("document.querySelectorAll('.u3-ly')[0].click()"); await idle();
    A("undecided zones: not told while that layer is off, told again when on", off === "" && (await notice()) !== "");
    let t = await rows();
    A("told per source: areas, pending drawn, pending that cannot be drawn", (t.match(/区域を3件表示しています/g) || []).length === 2 && t.includes("判定保留1件は") && t.includes("地図に表示できない判定保留が1件") && t.includes("東京都管理河川") && t.includes("国土交通省 関東地方整備局") && mapApi.lists.length === 1, t);
    A("no synthetic zone or badge; only the flood and tsunami layers; the source and the notices", x.layers.length === 0 && !(await shown("around-badge")) && (await js("[...document.querySelectorAll('.u3-ly')].filter(b=>b.getClientRects().length).map(b=>b.dataset.hazard).join()")) === "flood,tsunami" &&
      (await js("document.getElementById('around-cite').innerText")).includes("試験の出典") && (await js("document.getElementById('around-none').innerText")) === "高潮・土砂災害の区域の表示は準備中です。");
    await click("around-legend-btn");
    const legend = await js("document.getElementById('around-legend').innerText");
    A("the legend: the source's classes, lines, pending; not the synthetic text", ["浸水深 0.5～3.0m未満", "破線", "判定保留（線だけを表示", "公式データ自体の誤りを意味するものではありません", "出典ごとに表示を切り替えて", "深さや正確さの順ではありません"].every((v) => legend.includes(v)) && !legend.includes("合成"), legend);
    await js("document.getElementById('around').scrollIntoView({block:'center',behavior:'instant'})");
    await shot(s, `80-map1c-available-${w}.png`, w);
    await click("around-legend-btn");

    const n0 = await calls(), place = await js("document.getElementById('place').innerText");
    let n = mapApi.seen.length;
    A("as soon as the view has left the fetched box, the zones are told to be old", (await right(3)).includes("まだ前の表示範囲"));
    x = await idle();
    A("quick moves: one request per source after the last; the Location API is not asked, the result stays", mapApi.seen.length === n + 2 && (await calls()) === n0 && (await js("document.getElementById('place').innerText")) === place, `${mapApi.seen.length - n}`);

    n = mapApi.seen.length; const before = await st();
    await click("around-full"); await idle(); const nf = mapApi.seen.length;
    await click("around-close"); await idle(); await click("around-full"); await idle(); await click("around-close"); await idle();
    await panel(); await idle();
    A("full screen asks for the larger view once; back, again and the panel reuse it", nf <= n + 2 && mapApi.seen.length === nf && (await st()).zoom === before.zoom && (await paths()) === "6,2", `${nf - n} ${mapApi.seen.length - nf}`);

    // each source on its own (the two data sets lie on the same places here)
    const T = "local-a31a-2025-13", K = "local-a31a-2025-83";
    const flip = (id) => js(`document.querySelector('.u3-zn[data-dataset="${id}"] input').click()`);
    const layer = () => js("document.querySelector('.u3-ly[data-hazard=flood]').click()");
    const drawn = () => js(`['${T}','${K}'].map(d=>document.querySelectorAll('.leaflet-u3-src-'+d+'-pane path').length).join()+'/'+document.querySelectorAll('.leaflet-u3-flood-pending-pane path').length`);
    const boxes = () => js("[...document.querySelectorAll('.u3-zn input')].map(b=>b.checked).join()");
    const told = (id) => js(`document.querySelector('.u3-zn[data-dataset="${id}"]').innerText`);
    const result = () => js("['place','relation','hazards'].map(i=>document.getElementById(i).innerText).join()");
    const r0 = await result(), c0 = await calls(); n = mapApi.seen.length;
    A("sources: both on at first, the pending lines too", (await boxes()) === "true,true" && (await drawn()) === "3,3/2");
    A("sources: the order of drawing: source after source, each by its own classes", (await js("[...document.querySelector('.leaflet-u3-flood-zones-pane').children].map(p=>p.className.match(/2025-\\d+/)[0]+':'+[...p.querySelectorAll('path')].map(x=>x.getAttribute('fill')).join()).join(' ')")) ===
      "2025-13:#D3EBF7,#55A3D6,#B9BBBE 2025-83:#D3EBF7,#55A3D6,#B9BBBE");
    await flip(K);
    A("sources: only Tokyo: the other's areas and pending line are gone, told as off", (await drawn()) === "3,0/1" && (await told(K)).includes("表示をOFFにしています") && (await told(T)).includes("区域を3件表示しています"));
    await click("around-full"); await idle(); const inFull = [await boxes(), await drawn(), await js("document.querySelectorAll('.u3-zn input')[1].getClientRects().length>0")].join();
    A("full screen: the point's result: the states of the page's buttons", (await shown("around-result")) && (await js("[...document.querySelectorAll('#around-result-list li')].map(x=>x.textContent).join()")) === (await js("[...document.querySelectorAll('#mini a')].map(x=>x.textContent).join()")) &&
      (await shown("around-result-hold")) === (await js("document.getElementById('around-result-list').textContent.includes('判定保留')")), await js("document.getElementById('around-result').innerText"));
    await shot(s, `82-map1c-tokyo-only-full-${w}.png`, w);
    await click("around-close"); await idle(); await panel(); await idle();
    A("in the page the panel starts with the layers: the result is right below the map", !(await shown("around-result")));
    A("sources: kept in full screen, and with the panel closed and opened", inFull === "true,false,3,0/1,true" && (await boxes()) === "true,false" && (await drawn()) === "3,0/1", inFull);
    const m0 = mapApi.seen.length; await right(3); await idle(); await js("document.querySelector('#around .leaflet-control-zoom-in').click()"); await idle();
    A("sources: kept after a move and a zoom; the hidden one is not asked", (await boxes()) === "true,false" && (await drawn()) === "3,0/1" && mapApi.seen.length === m0 + 2 && mapApi.seen.slice(m0).every((u) => u.includes(T)), `${mapApi.seen.length - m0}`);
    await layer(); const offAll = await drawn(); await layer(); await idle();
    A("sources: the layer off hides all, on again brings back each as it was", offAll === "0,0/0" && (await boxes()) === "true,false" && (await drawn()) === "3,0/1", offAll);
    await flip(T);
    A("sources: both off: nothing drawn, told that it is the display that is off", (await drawn()) === "0,0/0" && (await js("document.getElementById('around-off-flood').innerText")).includes("洪水区域の表示をすべてOFFにしています") && !(await js("document.getElementById('around-zones-flood').innerText")).includes("該当する区域はありません"));
    await shot(s, `83-map1c-both-off-${w}.png`, w);
    await flip(K); await idle();
    A("sources: only the national rivers", (await drawn()) === "0,3/1" && (await boxes()) === "false,true" && !(await shown("around-off-flood")));
    await flip(T); await idle(); const m1 = mapApi.seen.length;
    for (const id of [T, K, T, K]) { await flip(id); await sleep(20); }
    await sleep(500);
    A("sources: switching on and off in one view asks nothing again", mapApi.seen.length === m1 && (await drawn()) === "3,3/2");
    A("sources: the result of the point and the Location API are not touched", (await result()) === r0 && (await calls()) === c0);
    await js("document.querySelector('.u3-zn input').focus()"); await pressKey(s, " ", "Space", 32);
    A("sources: by the keyboard, the focus stays", (await boxes()) === "false,true" && (await js("document.activeElement===document.querySelector('.u3-zn input')")));
    await flip(T);
    await js("document.querySelector('#around .leaflet-control-zoom-out').click()"); await idle();
    mapApi.delays = [700, 0]; await right(3); await idle();       // one source answers late: the order of drawing stays
    A("sources: the order of drawing does not depend on who answers first", (await js("[...document.querySelector('.leaflet-u3-flood-zones-pane').children].map(p=>p.className.match(/2025-\\d+/)[0]+p.querySelectorAll('path').length).join()")) === "2025-133,2025-833");

    // an old answer arriving late: the first request is slow and says something else
    mapApi.delays = [2500, 2500]; mapApi.mode = "empty"; n = mapApi.seen.length;
    await right(2); for (let i = 0; i < 60 && mapApi.seen.length < n + 2; i++) await sleep(50);
    mapApi.mode = "available";
    await right(2); x = await idle(); await sleep(2600);
    A("a late answer to an older view is not used", mapApi.seen.length === n + 4 && (await st()).zones.every((z) => z.kind === "available") && (await paths()) === "6,2", JSON.stringify([(mapApi.seen.length - n), (await st()).zones.map((z) => z.kind)]));
    // folded while asking
    mapApi.delays = [800, 800]; n = mapApi.seen.length;
    await right(2); for (let i = 0; i < 60 && mapApi.seen.length < n + 2; i++) await sleep(50);
    await js("document.querySelector('.u3-ly[data-hazard=flood]').click()"); await sleep(1000);
    A("the layer off gives up the request under way and asks nothing", mapApi.seen.length === n + 2 && (await st()).zones.every((z) => !z.loading));
    await js("document.querySelector('.u3-ly[data-hazard=flood]').click()"); await idle();
    A("shown again: asked for the present view", mapApi.seen.length === n + 4 && (await paths()) === "6,2", `${mapApi.seen.length - n}`);

    for (const [mode, kind, words, retry, left] of [
      ["empty", "empty", "この範囲に該当する区域はありません。安全を意味するものではありません。", false, "0,0"],
      ["unknown", "unknown", "区域がないとは言えません", false, "0,2"],
      ["not_prepared", "not_prepared", "未整備です（対象地域は東京都）", false, "0,0"],
      ["partial", "available", "対象地域（東京都）の外（海を含む）が含まれます", false, "6,2"],
      ["limit_exceeded", "too_wide", "表示範囲が広すぎます。地図を拡大してください。", false, "0,0"],
      ["busy", "busy", "混み合っているため", true, "0,0"],
      ["broken", "failed", "区域を取得できませんでした", true, "0,0"],
      ["read_failed", "failed", "区域を取得できませんでした", true, "0,0"]]) {
      mapApi.mode = mode;
      await right();
      x = await idle(); t = await rows();
      A(`${mode}: told, and only what belongs to it is drawn`, x.zones.every((z) => z.kind === kind) && t.includes(words) && (await paths()) === left && (await js("[...document.querySelectorAll('.u3-zn button')].filter(b=>b.getClientRects().length).length")) === (retry ? 2 : 0), `${await paths()} ${t}`);
      if (["not_prepared", "limit_exceeded", "read_failed", "unknown"].includes(mode)) await shot(s, `81-map1c-${mode}-${w}.png`, w);
    }
    mapApi.mode = "available"; await js("document.querySelector('.u3-zn button').click()"); await idle();
    A("再試行 asks again and shows the zones", (await paths()) === "6,2");

    // the list of data sets (MAP-1D): more of them than requests at once, outside the view, not usable, not to be had
    const head = () => js("(()=>{const e=document.getElementById('around-list-flood');return e.hidden?'':e.dataset.kind+'|'+e.innerText})()");
    const visible = () => js("[...document.querySelectorAll('.u3-zn')].filter(e=>e.getClientRects().length).map(e=>e.dataset.dataset).join()");
    const MORE = ["local-a31a-2025-50", "local-x-1", "local-x-2"];
    mapApi.list = { ids: [...LIST_DEFAULT.ids, ...MORE], down: [] }; mapApi.most = 0; mapApi.delays = Array(5).fill(150); n = mapApi.seen.length;
    await right(3); await idle();
    A("list: five data sets: each asked once, two at a time, all drawn in the order of their ids", mapApi.seen.length === n + 5 && mapApi.most === 2 && (await paths()) === "15,5" &&
      (await js("[...document.querySelector('.leaflet-u3-flood-zones-pane').children].map(p=>p.dataset.source).join()")) === [T, "local-a31a-2025-50", K, "local-x-1", "local-x-2"].join(), `${mapApi.seen.length - n} at most ${mapApi.most} ${await paths()}`);
    A("list: the first four have a line of their own", (await js("new Set([...document.querySelectorAll('.u3-zn-pick line')].map(l=>l.getAttribute('stroke-dasharray'))).size")) === 4 && (await noHScroll(s)));
    await js("document.getElementById('around').scrollIntoView({block:'center',behavior:'instant'})");
    await shot(s, `84-map1d-five-${w}.png`, w);
    mapApi.delays = Array(5).fill(700); n = mapApi.seen.length;
    await right(3); for (let i = 0; i < 60 && mapApi.seen.length < n + 2; i++) await sleep(50);
    x = await st(); await js("document.querySelector('.u3-ly[data-hazard=flood]').click()"); await sleep(1600);
    A("list: the layer off cancels the requests that wait: they are never sent", x.queue.running === 2 && x.queue.waiting === 3 && mapApi.seen.length === n + 2 && (await st()).queue.waiting === 0, JSON.stringify([x.queue, mapApi.seen.length - n]));
    mapApi.delays = []; await js("document.querySelector('.u3-ly[data-hazard=flood]').click()"); await idle();
    await flip("local-x-1");
    mapApi.list = LIST_DEFAULT; await right(3); await idle();
    A("list: outside the view: the rows and zones are gone, told as outside and not as deleted", (await visible()) === [T, K].join() && (await paths()) === "6,2" && (await head()).includes("対象外のデータ：3件（表示の設定は保持しています）"), await head());
    mapApi.list = { ids: [...LIST_DEFAULT.ids, ...MORE], down: ["local-x-2"] }; n = mapApi.seen.length; await right(3); await idle();
    A("list: back in the view: what was off stays off; one not usable is told, not asked", (await told("local-x-1")).includes("表示をOFFにしています") && (await told("local-x-2")).includes("現在利用できません") &&
      mapApi.seen.length === n + 3 && (await paths()) === "9,3" && (await boxes()) === "true,true,true,false,true", `${mapApi.seen.length - n} ${await paths()} ${await boxes()}`);
    await flip("local-x-1"); await idle();
    mapApi.list = { ids: LIST_DEFAULT.ids, down: LIST_DEFAULT.ids }; n = mapApi.seen.length; await right(3); await idle();
    A("list: all of them not usable: told for all and for each, nothing asked or drawn", (await head()).includes("すべて現在利用できません") && (await head()).includes("区域がないという意味ではありません") && (await visible()) === [T, K].join() && mapApi.seen.length === n && (await paths()) === "0,0", await head());
    await shot(s, `85-map1d-none-usable-${w}.png`, w);
    mapApi.list = { ids: [], down: [], region: { prefectures: [{ prefecture_code: "14", prefecture_name: "神奈川県", registration: "none_registered" }] } }; await right(3); await idle();
    A("list: nothing registered there", (await head()).includes("神奈川県の洪水の区域データは登録されていません") && (await visible()) === "" && (await paths()) === "0,0" && !(await shown("around-off-flood")), await head());
    for (const [code, kind, words] of [["region_undetermined", "region", "地域を判定できませんでした"], ["read_failed", "failed", "データの一覧を取得できませんでした"]]) {
      mapApi.list = code; n = mapApi.seen.length; await right(3); await idle();
      A(`list: ${code}: told, no fixed list in its place`, (await head()).startsWith(kind) && (await head()).includes(words) && (await visible()) === "" && mapApi.seen.length === n && (await paths()) === "0,0" && (await shown("around-list-again-flood")), await head());
    }
    await shot(s, `86-map1d-list-failed-${w}.png`, w);
    mapApi.list = LIST_DEFAULT; await click("around-list-again-flood"); await idle();
    A("list: 再試行 brings the sources and the zones", (await visible()) === [T, K].join() && (await paths()) === "6,2" && (await boxes()).startsWith("true,"));

    n = mapApi.seen.length; let nl = mapApi.lists.length;
    await js("document.querySelector('.u3-ly[data-hazard=flood]').click()"); await right(); await right(); await sleep(600);
    A("the layer off: nothing drawn or asked, told as off", (await paths()) === "0,0" && !(await shown("around-zones-flood")) && (await js("document.getElementById('around-off-flood').innerText")).includes("区域がないという意味でも、安全という意味でもありません") && mapApi.seen.length === n && mapApi.lists.length === nl);
    await js("document.querySelector('.u3-ly[data-hazard=flood]').click()"); await idle();
    A("the layer on: asked for the present view", mapApi.seen.length === n + 2 && (await paths()) === "6,2");
    await js("document.querySelector('#around .leaflet-control-zoom-out').click()"); await sleep(500); await js("document.querySelector('#around .leaflet-control-zoom-out').click()"); await idle();
    n = mapApi.seen.length;
    await js("document.querySelector('#around .leaflet-control-zoom-out').click()"); x = await idle();
    A("zoom 13: not asked, told to zoom in, no old zone", x.zoom === 13 && mapApi.seen.length === n && (await rows()).includes("地図を拡大してください") && (await paths()) === "0,0");

    // tsunami with flood (MAP-1E-C): the same places in both, so every pair of classes overlaps somewhere
    const W = TSUNAMI_ID, wave = () => js("document.querySelector('.u3-ly[data-hazard=tsunami]').click()");
    const count = () => js("['flood-zones','tsunami-zones','tsunami-hatch','flood-pending','tsunami-pending'].map(p=>document.querySelectorAll('.leaflet-u3-'+p+'-pane path').length).join()");
    const part1 = (h) => js(`document.querySelector('.u3-hzg[data-hazard=${h}]').innerText`);
    mapApi.tsunami = TSUNAMI_ON; mapApi.mode = "available";
    await js("document.querySelector('#around .leaflet-control-zoom-in').click()"); await sleep(500); await js("document.querySelector('#around .leaflet-control-zoom-in').click()"); await sleep(500);
    await js("document.querySelector('#around .leaflet-control-zoom-in').click()"); await idle(); mapApi.most = 0; mapApi.delays = Array(3).fill(250); await right(3); await idle();
    A("tsunami: listed by the server, drawn under the flood zones, one path of hatching above both", (await count()) === "6,3,1,2,1" && (await part1("tsunami")).includes("東京都\n津波浸水想定（試験）") && mapApi.most === 2 &&
      (await js("[...document.querySelector('.leaflet-u3-official-pane').children].map(p=>p.className.match(/u3-(\\w+)-zones/)[1]).join()")) === "tsunami,flood" &&
      (await js("['official','tsunami-hatch','flood-pending','tsunami-pending'].map(p=>getComputedStyle(document.querySelector('.leaflet-u3-'+p+'-pane')).zIndex).join()")) === "431,432,435,435", `${await count()} at most ${mapApi.most}`);
    const tints = await js("[...document.querySelectorAll('.leaflet-u3-tsunami-zones-pane path')].map(p=>p.getAttribute('fill')).join()");
    A("tsunami: colours by the order, grey for a wording without one and for one not listed", tints === "#6F85D3,#B9BBBE,#B9BBBE", tints);
    A("tsunami: the caution of the source, pending told", ((t) => t.includes("原典の注意書き：想定よりも大きい場合があります。") && t.includes("判定保留1件は") && t.includes("表示できない判定保留が1件"))(await part1("tsunami")), await part1("tsunami"));
    A("overlap: the hatching covers the zones of both turns, not the hole; not the places without a zone", (await js(`(()=>{const p=document.querySelector('.leaflet-u3-tsunami-hatch-pane path'),b=p.getBBox(),svg=p.ownerSVGElement;
      // the box of the path: x from 0.1 to 0.8 of the answer, y likewise (north is up)
      const at=(u,v)=>{const q=svg.createSVGPoint();q.x=b.x+b.width*(u-0.1)/0.7;q.y=b.y+b.height*(0.8-v)/0.7;return p.isPointInFill(q)};
      return [getComputedStyle(p).fillRule,p.getAttribute('fill'),at(0.5,0.3),at(0.7,0.7),at(0.5,0.5),at(0.28,0.28),at(0.7,0.3)].join()})()`)).replace(/["']/g, "") === "nonzero,url(#u3-pt-hatch),true,true,true,false,false");
    await click("around-legend-btn");
    const both = await js("document.getElementById('around-legend').innerText");
    A("overlap: the legend: both hazards, the wording as it is, what an overlap looks like", [...WORDS, "原典の別の表記（表示順を確認していない区分）", "浸水深 0.5～3.0m未満", "津波（斜線）", "洪水の区分の色の上に津波の斜線", "危険度や信頼性の順ではありません"].every((v) => both.includes(v)), both);
    await js("document.getElementById('around').scrollIntoView({block:'start',behavior:'instant'})");
    await shot(s, `87-map1ec-overlap-${w}.png`, w);
    await click("around-legend-btn");
    const c1 = await calls(), r1 = await result(); n = mapApi.seen.length; nl = mapApi.tsunamiSeen.length;
    await layer(); await sleep(400);
    A("flood off: tsunami alone, unchanged", (await count()) === "0,3,1,0,1" && (await part1("flood")).includes("洪水区域の表示をすべてOFF") && !(await part1("tsunami")).includes("OFF"), await count());
    await shot(s, `88-map1ec-tsunami-only-${w}.png`, w);
    await layer(); await idle(); await wave(); await sleep(400);
    A("tsunami off: flood alone, unchanged", (await count()) === "6,0,0,2,0" && (await part1("tsunami")).includes("津波区域の表示をすべてOFF"), await count());
    await wave(); await idle(); await flip(W); await flip(K); await layer(); await wave(); await layer(); await wave(); await idle();
    A("each hazard off and on again: every source as it was", (await count()) === "3,0,0,1,0" && (await told(W)).includes("表示をOFFにしています") && (await told(W)).includes("原典の注意書き"), await count());
    await flip(W); await flip(K); await idle();
    A("both on again: nothing asked twice, the point's result stays", (await count()) === "6,3,1,2,1" && mapApi.seen.length === n && mapApi.tsunamiSeen.length === nl && (await result()) === r1 && (await calls()) === c1, await count());
    await click("around-full"); await idle(); await click("around-close"); await idle(); await panel(); await idle();
    A("both through full screen and the panel", (await count()) === "6,3,1,2,1");

    for (const [set, kind, words, left] of [
      [() => { mapApi.tsunamiMode = "read_failed"; }, "tsunami", "区域を取得できませんでした", "6,0,0,2,0"],
      [() => { mapApi.tsunamiMode = "available"; mapApi.mode = "read_failed"; }, "flood", "区域を取得できませんでした", "0,3,1,0,1"],
      [() => { mapApi.mode = "available"; mapApi.tsunami = "read_failed"; }, "tsunami", "データの一覧を取得できませんでした", "6,0,0,2,0"],
      [() => { mapApi.tsunami = TSUNAMI_ON; mapApi.list = "read_failed"; }, "flood", "データの一覧を取得できませんでした", "0,3,1,0,1"],
      [() => { mapApi.list = LIST_DEFAULT; mapApi.tsunami = { ids: [TSUNAMI_ID], down: [TSUNAMI_ID] }; }, "tsunami", "現在利用できません", "6,0,0,2,0"],
      [() => { mapApi.tsunami = { ids: [], down: [], region: { prefectures: [{ prefecture_code: "14", prefecture_name: "神奈川県", registration: "none_registered" }] } }; }, "tsunami", "神奈川県の津波の区域データは登録されていません。区域がないという意味ではありません。", "6,0,0,2,0"]]) {
      set(); await right(3); await idle();
      const other = kind === "flood" ? "tsunami" : "flood";
      A(`only ${kind}: ${words}`, (await count()) === left && (await part1(kind)).includes(words) && !(await part1(other)).includes(words) && (await part1(other)).includes("区域を3件表示しています"), `${await count()} ${await part1(kind)}`);
    }
    mapApi.tsunami = TSUNAMI_ON; mapApi.tsunamiMode = "empty"; await right(3); await idle();
    t = await part1("tsunami");
    A("no tsunami zone here: the words of the server, HereRisk's check, the source's caution, each as such", [TSUNAMI.empty_notice, "収録状況（HereRiskによる登録データの確認、2026-12-20）：島しょ部の周辺にあります。", "原典の注意書き：想定よりも大きい場合があります。"].every((v) => t.includes(v)) && !t.includes("この範囲に該当する区域はありません"), t);
    mapApi.tsunamiMode = "available"; mapApi.delays = Array(3).fill(700); n = mapApi.seen.length; nl = mapApi.tsunamiSeen.length;
    await right(3); for (let i = 0; i < 60 && mapApi.seen.length < n + 2; i++) await sleep(50);
    x = await st(); await wave(); await sleep(1600);
    A("tsunami off while its request waits behind flood: never sent, flood comes", x.queue.running === 2 && x.queue.waiting === 1 && mapApi.tsunamiSeen.length === nl && (await count()) === "6,0,0,2,0", JSON.stringify(x.queue));
    mapApi.delays = []; await wave(); await idle();
    A("tsunami on again: asked for the present view", mapApi.tsunamiSeen.length === nl + 1 && (await count()) === "6,3,1,2,1");
    A("no horizontal scroll, no CSP violation", (await noHScroll(s)) && (await js("window.__csp.length")) === 0);

    // a sample answer: the synthetic zones only, even where a map display API is connected
    n = mapApi.seen.length; nl = mapApi.lists.length;
    s = await newPage(metrics);
    await open(s, P.ui6); await ask(s, "35.681236", "139.767125"); await click("around-panel-btn");
    for (let i = 0; i < 100 && (await st()).layers.length < 4; i++) await sleep(50);
    await sleep(500);
    A("a sample answer: the synthetic zones, nothing asked", (await st()).layers.length === 4 && (await shown("around-badge")) && (await paths()) === "0,0" && mapApi.seen.length === n && mapApi.lists.length === nl && !(await shown("around-official")) && !(await shown("around-zones-flood")) && !(await shown("around-off-flood")) && !(await shown("around-cite")));
  }

  if (part("screen")) {
  // 5. the Location API is down
  s = await newPage();
  await open(s, P.ui3);
  await submit(s, "35.6", "139.7");
  check("API unreachable: banner only", (await settled(s)) === "api_failed" && (await stateText(s)).includes("接続できませんでした") && (await noResult(s)));
  check("API unreachable: button label restored", (await evaluate(s, "document.getElementById('coords-submit').textContent")) === "この地点で調べる");
  check("API unreachable: 再取得 next to the message asks again", await evaluate(s, "(()=>{document.getElementById('retry').click();return document.getElementById('state').dataset.state==='fetching'})()") && (await settled(s)) === "api_failed");
  await shot(s, "06-api-down-390.png", 390);
  }

  // 6. a real Location API (screenshots for the owner's review; the same points as UI-1)
  if (REAL) {
    for (const [name, lat, lon] of [["30-real-tokyo-station", "35.681236", "139.767125"], ["31-real-komae-kawasaki-border", "35.623307", "139.573312"]]) {
      for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]]) {
        s = await newPage(metrics);
        await open(s, P.ui4);
        const st = await ask(s, lat, lon);
        check(`real ${name} [${w}] shown`, st === "done", st);
        check(`real ${name} [${w}] no horizontal scroll`, await noHScroll(s));
        await shot(s, `${name}-${w}.png`, w);
        writeFileSync(join(OUT, `${name}-${w}.txt`), await text(s));
      }
    }
  }

  check("no console error or CSP report in any page", consoleErrors.length === 0, consoleErrors.slice(0, 5).join(" | "));
  writeFileSync(join(OUT, "results.json"), JSON.stringify(results, null, 1));
  console.log(`screenshots: ${OUT}`);
}

let code = 0;
try { await main(); } catch (e) { console.error(e); code = 1; }
finally { for (const p of procs) { try { p.kill(); } catch {} } }
if (results.some((r) => !r.ok)) code = 1;
process.exit(code);

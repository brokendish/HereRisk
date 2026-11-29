// Phase UI-1 / UI-2 browser checks of the result screen: headless Chrome driven over the DevTools protocol (no
// extra package), at a phone width (390 px) and a desktop width (1280 px). Test only.
//   node tests/ui/browser_check.mjs [--out DIR] [--chrome PATH] [--real-api http://127.0.0.1:PORT]
// Starts: the Location API skeleton in sample mode, a fake Location API (tests/ui/fake_location_api.py), and
// UI servers (to the sample API, to the fake one, to a port where nothing listens; with --real-api also one to
// an already running real Location API, for screenshots only). Exit 1 on a failure.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, existsSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const OUT = resolve(opt("--out", join(tmpdir(), "hererisk-ui-check")));
const CHROME = opt("--chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome");
const REAL = opt("--real-api", null);
const PY = process.env.PYTHON || resolve(".venv/bin/python");
const ENV = { ...process.env, PYTHONPATH: resolve("src"), PYTHONDONTWRITEBYTECODE: "1" };
mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const port0 = 20000 + Math.floor(Math.random() * 20000);
const P = { sample: port0, fake: port0 + 1, ui1: port0 + 2, ui2: port0 + 3, ui3: port0 + 4, dead: port0 + 5, ui4: port0 + 6 };
const PHONE = { width: 390, height: 844, deviceScaleFactor: 2, mobile: true };
const DESKTOP = { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false };
const procs = [];
const results = [];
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
      if (/Content Security Policy|Refused to/i.test(t) || (m.params.entry.level === "error" && !/Failed to load resource|ERR_CONNECTION/.test(t))) consoleErrors.push(t);
    }
    if (m.method === "Runtime.exceptionThrown") consoleErrors.push(m.params.exceptionDetails.text);
  };
}
async function newPage(metrics = PHONE) {
  const { targetId } = await send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
  await send("Page.enable", {}, sessionId);
  await send("Runtime.enable", {}, sessionId);
  await send("Log.enable", {}, sessionId);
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
const RESULT_TEXT = "['banners','place','hazards','foot-notes'].map(id=>document.getElementById(id).innerText).join('\\n')";
const text = (s) => evaluate(s, RESULT_TEXT);
const cardText = (s, kind) => evaluate(s, `document.querySelector('.hr-hz[data-kind=${kind}]').innerText`);
const chips = (s, kind) => evaluate(s, `[...document.querySelectorAll('.hr-hz[data-kind=${kind}] .hr-hz-head .hr-chip')].map(c=>c.className.replace('hr-chip ','')+':'+c.textContent)`);
const stateText = (s) => evaluate(s, "document.getElementById('state').textContent");
const noResult = (s) => evaluate(s, "document.getElementById('place').hidden && document.getElementById('hazards').hidden");
const ask = async (s, lat, lon) => { await evaluate(s, `window.HereRiskApp.requestLocation(${JSON.stringify(lat)},${JSON.stringify(lon)},'typed')`); return settled(s); };
const submit = (s, lat, lon) => evaluate(s, `(()=>{document.getElementById('coord-box').open=true;document.getElementById('lat').value=${JSON.stringify(lat)};` +
  `document.getElementById('lon').value=${JSON.stringify(lon)};document.getElementById('coords-submit').click();})()`);
const noHScroll = (s) => evaluate(s, "document.documentElement.scrollWidth <= window.innerWidth");
const allClosed = (s) => evaluate(s, "[...document.querySelectorAll('#place details, #hazards details')].every(d=>!d.open)");
async function layout(s) {
  return evaluate(s, `(()=>{const r=(q)=>document.querySelector(q).getBoundingClientRect();
    const m=r('.hr-col-main .hr-ops'),h=r('#hazards .hr-hz'),p=r('#place .hr-loc'),f=r('#foot'),w=r('.hr-wrap');
    return {twoCols: h.left >= m.right && h.top < p.bottom, footAfterHazards: f.top >= h.bottom,
            hazardsBelowPlace: h.top >= p.bottom, wrap: Math.round(w.width), wrapLeft: Math.round(w.left)};})()`);
}
async function pressKey(s, key, code, vk) {
  await send("Page.bringToFront", {}, s);
  const text = key === "Enter" ? "\r" : key;
  await send("Input.dispatchKeyEvent", { type: "keyDown", key, code, text, unmodifiedText: text, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk }, s);
  await send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk }, s);
}

async function main() {
  start(PY, ["-m", "hererisk.location.server", "--port", String(P.sample), "--sample-data"]);
  start(PY, ["tests/ui/fake_location_api.py", "--port", String(P.fake)]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui1), "--location-api", `http://127.0.0.1:${P.sample}`]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui2), "--location-api", `http://127.0.0.1:${P.fake}`]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui3), "--location-api", `http://127.0.0.1:${P.dead}`]);
  if (REAL) start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui4), "--location-api", REAL]);
  for (const p of [P.ui1, P.ui2, P.ui3, ...(REAL ? [P.ui4] : [])]) await waitHttp(p);
  await waitHttp(P.sample).catch(() => {});
  await launchChrome();
  const origin1 = `http://127.0.0.1:${P.ui1}`;

  // 0. initial screen
  let s = await newPage();
  await open(s, P.ui1);
  check("initial state", (await evaluate(s, "document.getElementById('state').dataset.state")) === "initial" &&
    (await noResult(s)) && (await evaluate(s, "document.getElementById('refresh').disabled")) &&
    !(await evaluate(s, "document.getElementById('coord-box').open")));
  await shot(s, "01-initial-390.png", 390);

  // 1. typed coordinates -> the sample API (synthetic everywhere)
  await submit(s, "35.681236", "139.767125");
  check("typed coordinates: shown", (await settled(s)) === "done");
  let t = await text(s);
  check("sample: synthetic banner", t.includes("合成データ（画面確認用）"));
  check("hazard order and states", JSON.stringify(await evaluate(s, "[...document.querySelectorAll('.hr-hz')].map(c=>c.dataset.kind+':'+c.dataset.state)")) ===
    JSON.stringify(["flood:in", "tsunami:out", "storm_surge:hold", "landslide:na"]));
  check("typed coordinates labelled 指定地点", t.includes("指定地点（推定住所）"));
  check("no_match keeps the API notice (not safe), emphasised", await evaluate(s,
    "[...document.querySelectorAll('.hr-hz[data-kind=tsunami] .hr-note.strong')].some(n=>n.textContent.includes('安全であることを意味しません'))"));
  check("coordinates shown as typed", t.includes("35.681236, 139.767125"));
  check("refresh enabled after a result", !(await evaluate(s, "document.getElementById('refresh').disabled")));
  check("icons from the sprite (use href)", (await evaluate(s, "[...document.querySelectorAll('.hr-hz-icon use')].map(u=>u.getAttribute('href')).join()")) ===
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
  check("current position labelled 現在地", t.includes("現在地（推定住所）"));
  check("button label restored after the answer", (await evaluate(s, "document.getElementById('locate').textContent")) === "現在地を取得" &&
    !(await evaluate(s, "document.getElementById('locate').disabled")));
  await send("Browser.setPermission", { permission: { name: "geolocation" }, setting: "denied", origin: origin1 });
  await evaluate(s, "document.getElementById('coord-box').open=false; document.getElementById('locate').click()");
  check("position denied: own message, no result", (await settled(s)) === "position_failed" &&
    (await stateText(s)).includes("許可されていません") && (await noResult(s)));
  check("position denied: coordinates opened, focus in the latitude field",
    await evaluate(s, "document.getElementById('coord-box').open && document.activeElement && document.activeElement.id === 'lat'"));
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
    if (w === 1280) check(`[${w}] two columns, centred (max 1040)`, lay.twoCols && lay.wrap <= 1040 && lay.wrapLeft > 0, JSON.stringify(lay));
    else check(`[${w}] one column; the footer after the hazard cards`, !lay.twoCols && lay.hazardsBelowPlace && lay.footAfterHazards, JSON.stringify(lay));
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

  // 4b. saved places (Phase UI-3A): register, reload, choose, rapid switching, rename, delete, broken / failing storage
  let savedDoc = null;        // the list registered at 390 px, given again at 1280 px (same origin, same storage)
  for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]]) {
    s = await newPage(metrics);
    await open(s, P.ui2);
    const names = () => evaluate(s, "[...document.querySelectorAll('#places-list .hr-place-pick')].map(b=>b.textContent)");
    const msg = () => evaluate(s, "document.getElementById('places-msg').hidden ? '' : document.getElementById('places-msg').textContent");
    const rowButton = (name, label) => evaluate(s, `(()=>{const li=[...document.querySelectorAll('#places-list li')].find(l=>l.querySelector('.hr-place-pick')&&l.querySelector('.hr-place-pick').textContent===${JSON.stringify(name)});` +
      `const b=[...li.querySelectorAll('button')].find(b=>b.textContent===${JSON.stringify(label)});b.click();return true})()`);
    const lastUrl = () => evaluate(s, "(()=>{const e=performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/v1/location'));return e.length?new URL(e[e.length-1].name).search:''})()");
    const register = async (name) => {
      await evaluate(s, "document.getElementById('save-place').click()");
      const suggested = await evaluate(s, "document.getElementById('save-name').value");
      await evaluate(s, `document.getElementById('save-name').value=${JSON.stringify(name)};document.querySelector('#save-form button[type=submit]').click()`);
      return suggested;
    };
    const reload = async () => { await open(s, P.ui2); };

    if (w === 390) {
      check("places: empty state shown, register hidden before a result", (await evaluate(s, "!document.getElementById('places-empty').hidden && document.getElementById('save-box').hidden")) &&
        (await evaluate(s, "document.querySelector('.hr-places-note').textContent")).includes("このブラウザの中だけに保存"));
      await shot(s, "40-places-empty-390.png", 390);
      await ask(s, "8", "139.767125");
      check("places: register offered after a result", !(await evaluate(s, "document.getElementById('save-box').hidden")));
      const suggested = await register("自宅");
      check("places: the estimated address is suggested as the name (editable)", suggested === "テスト県テスト市本町一丁目付近", suggested);
      check("places: registered", JSON.stringify(await names()) === JSON.stringify(["自宅"]) && (await msg()).includes("「自宅」を登録しました"));
      await ask(s, "4", "139.8"); await register("職場");
      await ask(s, "2", "0"); await register("遅い場所");
      await ask(s, "3", "0"); await register("速い場所");
      await ask(s, "6", "139"); await register("<img src=x onerror=window.__xss=3>");
      savedDoc = await evaluate(s, "localStorage.getItem('hererisk.places')");
      const stored = JSON.parse(savedDoc);
      check("places: stored versioned, only id / name / lat / lon (no result)", stored.format === "hererisk-places" && stored.version === 1 &&
        stored.places.length === 5 && stored.places.every((p) => JSON.stringify(Object.keys(p).sort()) === '["id","lat","lon","name"]') &&
        stored.places[0].lat === "8" && stored.places[0].lon === "139.767125");
      await shot(s, "41-places-list-390.png", 390);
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
    check(`[${w}] places: heading is the saved name`, t.includes("自宅（推定住所）") && !t.includes("指定地点（推定住所）"));
    check(`[${w}] places: the UI-2 result screen (chips, classes)`, JSON.stringify(await chips(s, "flood")) === JSON.stringify(["in:区域内 2"]) &&
      (await cardText(s, "flood")).includes("隅田川 · 想定最大規模"));
    check(`[${w}] places: no GPS started, register not offered for a saved place`, (await evaluate(s, "window.__geo")) === 0 &&
      (await evaluate(s, "document.getElementById('save-box').hidden")) &&
      (await evaluate(s, "document.querySelector('#places-list li.selected .hr-place-pick').getAttribute('aria-current')")) === "true");
    check(`[${w}] places: no horizontal scroll`, await noHScroll(s));
    await shot(s, `42-place-result-${w}.png`, w);

    // rapid switching: a slow answer for the first place never replaces the second's
    await rowButton("遅い場所", "遅い場所");
    await rowButton("速い場所", "速い場所");
    await sleep(2500);
    t = await text(s);
    check(`[${w}] places: rapid switching shows only the newest`, t.includes("新しい応答") && !t.includes("古い応答") && t.includes("速い場所（推定住所）"));

    if (w === 390) {
      // rename (the shown heading follows), cancel and confirm a delete, reload
      await rowButton("速い場所", "名前を変更");
      check("places: rename form opens with the current name", (await evaluate(s, "document.querySelector('#place-edit .hr-place-input').value")) === "速い場所");
      await shot(s, "43-place-rename-390.png", 390);
      await evaluate(s, "document.querySelector('#place-edit .hr-place-input').value='  '; document.querySelector('#place-edit form button[type=submit]').click()");
      check("places: an empty name is refused", (await msg()).includes("1〜40文字"));
      await evaluate(s, "document.querySelector('#place-edit .hr-place-input').value='駅前'; document.querySelector('#place-edit form button[type=submit]').click()");
      check("places: renamed by id; the heading follows", JSON.stringify((await names()).slice(2, 4)) === JSON.stringify(["遅い場所", "駅前"]) &&
        (await text(s)).includes("駅前（推定住所）"));
      await rowButton("職場", "削除");
      check("places: delete asks first", (await evaluate(s, "document.querySelector('.hr-place-confirm-text').textContent")) === "「職場」を削除しますか？");
      await shot(s, "44-place-delete-confirm-390.png", 390);
      await evaluate(s, "[...document.querySelectorAll('.hr-place-confirm button')].find(b=>b.textContent==='やめる').click()");
      check("places: cancel keeps it", (await names()).includes("職場"));
      await rowButton("職場", "削除");
      await evaluate(s, "[...document.querySelectorAll('.hr-place-confirm button')].find(b=>b.textContent==='削除する').click()");
      check("places: deleted", !(await names()).includes("職場") && (await msg()).includes("「職場」を削除しました"));
      await reload();
      check("places: rename and delete kept after a reload", JSON.stringify(await names()) ===
        JSON.stringify(["自宅", "遅い場所", "駅前", "<img src=x onerror=window.__xss=3>"]));

      // a failing storage: the message, nothing claimed as saved
      await ask(s, "6", "139");
      await evaluate(s, "Storage.prototype.setItem=function(){throw new DOMException('full','QuotaExceededError')}; true");
      await register("保存できない場所");
      check("places: save failure reported, list unchanged", (await msg()).includes("保存できませんでした") && (await names()).length === 4);
      await rowButton("自宅", "名前を変更");
      await evaluate(s, "document.querySelector('#place-edit .hr-place-input').value='新しい名前'; document.querySelector('#place-edit form button[type=submit]').click()");
      check("places: rename failure reported, the old name kept", (await msg()).includes("保存できませんでした"));
      await shot(s, "45-place-save-failed-390.png", 390);
      await reload();
      check("places: after a failure the stored list is unchanged", JSON.stringify((await names()).slice(0, 1)) === JSON.stringify(["自宅"]) && (await names()).length === 4);

      // broken data: reported, the page works, a new registration replaces it
      await evaluate(s, "localStorage.setItem('hererisk.places', '{broken'); true");
      await reload();
      check("places: broken data reported, nothing listed", (await msg()).includes("読み込めませんでした") && (await names()).length === 0 &&
        !(await evaluate(s, "document.getElementById('places-empty').hidden")));
      await shot(s, "46-places-broken-390.png", 390);
      await ask(s, "8", "139.767125");
      await register("新しい自宅");
      check("places: a new registration replaces broken data", JSON.stringify(await names()) === JSON.stringify(["新しい自宅"]) &&
        JSON.parse(await evaluate(s, "localStorage.getItem('hererisk.places')")).places.length === 1);
    } else {
      await shot(s, "41-places-list-1280.png", 1280);
    }
    check(`[${w}] places: no CSP violation`, (await evaluate(s, "window.__csp.length")) === 0);
  }

  // 4c. the saved-places list (Phase UI-3A.1): 1-3 rows use their own height; 4-30 keep 3 rows and scroll inside
  for (const [metrics, w] of [[PHONE, 390], [DESKTOP, 1280]]) {
    s = await newPage(metrics);
    await open(s, P.ui2);
    const seed = async (n) => {
      const places = Array.from({ length: n }, (_, i) => ({ id: `p-${String(i).padStart(8, "0")}`,
        name: i === n - 1 && n >= 2 ? "とても長い名前の場所（駅の東口を出て右側にある公園の入口付近）" : `場所${i + 1}`, lat: "8", lon: String(139 + i / 100) }));
      await evaluate(s, `localStorage.setItem('hererisk.places', ${JSON.stringify(JSON.stringify({ format: "hererisk-places", version: 1, places }))}); true`);
      await open(s, P.ui2);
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
    check(`[${w}] list rows: one height for every row`, [1, 2, 3, 4, 30].every((n) => heights[n].rows.slice(1).every((h) => h === 52)) && heights[1].rows[0] === 51,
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
      `(()=>{const b=document.getElementById('places-list').lastElementChild.querySelector('.hr-place-pick');const sp=b.querySelector('.hr-place-label');return b.title===${JSON.stringify(longName)}&&sp.textContent===${JSON.stringify(longName)}&&sp.scrollWidth>sp.clientWidth})()`));
    await evaluate(s, "document.getElementById('places-list').lastElementChild.querySelector('.hr-place-pick').click()");
    check(`[${w}] list 30: choosing the last place asks the API and shows its full name`, (await settled(s)) === "done" &&
      (await evaluate(s, "document.getElementById('loc-name').textContent")) === longName);
    check(`[${w}] list 30: no horizontal scroll`, await noHScroll(s));
    // keyboard: focus moves the list to the focused row; Enter chooses it
    await evaluate(s, "document.getElementById('places-list').scrollTop = 0; document.getElementById('places-list').children[20].querySelector('.hr-place-pick').focus(); true");
    check(`[${w}] keyboard: a focused row is scrolled into view`, (await evaluate(s, "document.getElementById('places-list').scrollTop")) > 0);
    await pressKey(s, "Enter", "Enter", 13);
    check(`[${w}] keyboard: Enter chooses the focused place`, (await settled(s)) === "done" && (await evaluate(s, "document.getElementById('loc-name').textContent")) === "場所21");
    // rename / delete of a row deep in the list: the form is below the list, whole, usable
    await evaluate(s, "document.getElementById('places-list').children[25].querySelector('.hr-place-actions button').click(); true");
    await sleep(50);
    const edit = await evaluate(s, `(()=>{const e=document.getElementById('place-edit'),l=document.getElementById('places-list');const r=e.getBoundingClientRect();
      return {shown:!e.hidden, outside:!l.contains(e), below:r.top>=l.getBoundingClientRect().bottom, h:Math.round(r.height), focus:document.activeElement===e.querySelector('input'),
              value:e.querySelector('input')&&e.querySelector('input').value, listH:Math.round(l.getBoundingClientRect().height)}})()`);
    check(`[${w}] rename: the form below the list, whole, focused`, edit.shown && edit.outside && edit.below && edit.h > 100 && edit.focus && edit.value === "場所26" &&
      edit.listH === heights[3].h, JSON.stringify(edit));
    await shot(s, `51-places-rename-${w}.png`, w);
    await evaluate(s, "document.querySelector('#place-edit .hr-place-input').value='名前を変えた場所'");
    await pressKey(s, "Enter", "Enter", 13);
    check(`[${w}] rename with the keyboard (Enter)`, (await evaluate(s, "[...document.querySelectorAll('#places-list .hr-place-pick')][25].textContent")) === "名前を変えた場所" &&
      (await evaluate(s, "document.getElementById('place-edit').hidden")));
    await evaluate(s, "[...document.getElementById('places-list').children[29].querySelectorAll('.hr-place-actions button')][1].click(); true");
    await sleep(50);
    check(`[${w}] delete: the confirmation below the list, focused on 削除する`, await evaluate(s,
      "!document.getElementById('place-edit').hidden && document.activeElement.textContent==='削除する' && document.querySelector('.hr-place-confirm-text').textContent.startsWith('「とても長い名前')"));
    await shot(s, `52-places-delete-${w}.png`, w);
    await pressKey(s, "Enter", "Enter", 13);
    check(`[${w}] delete with the keyboard: 29 left, still 3 rows`, (await evaluate(s, "document.getElementById('places-list').children.length")) === 29 &&
      (await geo()).h === heights[3].h && JSON.parse(await evaluate(s, "localStorage.getItem('hererisk.places')")).places.length === 29);
    check(`[${w}] list: no horizontal scroll`, await noHScroll(s));
  }

  // 5. the Location API is down
  s = await newPage();
  await open(s, P.ui3);
  await submit(s, "35.6", "139.7");
  check("API unreachable: banner only", (await settled(s)) === "api_failed" && (await stateText(s)).includes("接続できませんでした") && (await noResult(s)));
  check("API unreachable: button label restored", (await evaluate(s, "document.getElementById('coords-submit').textContent")) === "この地点で調べる");
  await shot(s, "06-api-down-390.png", 390);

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

// Phase UI-1 browser checks of the result screen: headless Chrome driven over the DevTools protocol (no extra
// package), phone-sized viewport. Test only.
//   node tests/ui/browser_check.mjs [--out DIR] [--chrome PATH]
// Starts: the Location API skeleton in sample mode, a fake Location API (tests/ui/fake_location_api.py), and
// three UI servers (to the sample API, to the fake one, to a port where nothing listens). Exit 1 on a failure.
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, existsSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const OUT = resolve(opt("--out", join(tmpdir(), "hererisk-ui-check")));
const CHROME = opt("--chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome");
const PY = process.env.PYTHON || resolve(".venv/bin/python");
const ENV = { ...process.env, PYTHONPATH: resolve("src"), PYTHONDONTWRITEBYTECODE: "1" };
mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const port0 = 20000 + Math.floor(Math.random() * 20000);
const P = { sample: port0, fake: port0 + 1, ui1: port0 + 2, ui2: port0 + 3, ui3: port0 + 4, dead: port0 + 5 };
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
  ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { const { res, rej } = pending.get(m.id); pending.delete(m.id); m.error ? rej(new Error(m.error.message)) : res(m.result); } };
}
async function newPage() {
  const { targetId } = await send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
  await send("Page.enable", {}, sessionId);
  await send("Runtime.enable", {}, sessionId);
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true }, sessionId);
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
async function settled(s, timeout = 8000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeout) {
    const st = await evaluate(s, "document.getElementById('state').dataset.state");
    if (["done", "api_failed", "position_failed"].includes(st)) return st;
    await sleep(50);
  }
  return "timeout";
}
async function shot(s, name) {
  const m = await send("Page.getLayoutMetrics", {}, s);
  const h = Math.ceil(m.cssContentSize.height);
  const r = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true,
    clip: { x: 0, y: 0, width: 390, height: Math.max(h, 844), scale: 1 } }, s);
  writeFileSync(join(OUT, name), Buffer.from(r.data, "base64"));
}
const text = (s) => evaluate(s, "document.getElementById('result').innerText");
const stateText = (s) => evaluate(s, "document.getElementById('state').textContent");
const submit = (s, lat, lon) => evaluate(s, `(()=>{document.getElementById('lat').value=${JSON.stringify(lat)};` +
  `document.getElementById('lon').value=${JSON.stringify(lon)};document.querySelector('#coords button').click();})()`);

async function main() {
  start(PY, ["-m", "hererisk.location.server", "--port", String(P.sample), "--sample-data"]);
  start(PY, ["tests/ui/fake_location_api.py", "--port", String(P.fake)]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui1), "--location-api", `http://127.0.0.1:${P.sample}`]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui2), "--location-api", `http://127.0.0.1:${P.fake}`]);
  start(PY, ["-m", "hererisk.ui.server", "--port", String(P.ui3), "--location-api", `http://127.0.0.1:${P.dead}`]);
  for (const p of [P.ui1, P.ui2, P.ui3]) await waitHttp(p);
  await waitHttp(P.sample).catch(() => {});
  await launchChrome();
  const origin1 = `http://127.0.0.1:${P.ui1}`;

  // 0. initial screen
  let s = await newPage();
  await open(s, P.ui1);
  check("initial state", (await evaluate(s, "document.getElementById('state').dataset.state")) === "initial" &&
    (await evaluate(s, "document.getElementById('result').hidden")) && (await evaluate(s, "document.getElementById('refresh').disabled")));
  await shot(s, "01-initial.png");

  // 1. typed coordinates -> the sample API (synthetic everywhere)
  await submit(s, "35.681236", "139.767125");
  check("typed coordinates: shown", (await settled(s)) === "done");
  let t = await text(s);
  check("sample: synthetic banner", t.includes("合成データ（画面確認用）"));
  check("hazard order and labels", /洪水[\s\S]*区域内[\s\S]*津波[\s\S]*区域外[\s\S]*高潮[\s\S]*判定保留[\s\S]*土砂災害[\s\S]*情報を利用できません/.test(t));
  check("no_match keeps the API notice (not safe)", t.includes("安全であることを意味しません"));
  check("coordinates echoed unrounded", t.includes("35.681236, 139.767125"));
  check("refresh enabled after a result", !(await evaluate(s, "document.getElementById('refresh').disabled")));
  await shot(s, "02-sample-result.png");

  // 2. current position (granted, overridden) and denied
  await send("Browser.grantPermissions", { origin: origin1, permissions: ["geolocation"] });
  await send("Emulation.setGeolocationOverride", { latitude: 35.68123612345678, longitude: 139.76712512345678, accuracy: 5 }, s);
  await evaluate(s, "document.getElementById('locate').click()");
  check("current position: shown", (await settled(s)) === "done");
  t = await text(s);
  // the browser's own doubles, printed as JavaScript prints them (139.76712512345678 is the double 139.7671251234568)
  check("position sent without rounding", t.includes(`${35.68123612345678}, ${139.76712512345678}`), t.match(/[\d.]+, [\d.]+/)?.[0]);
  await send("Browser.setPermission", { permission: { name: "geolocation" }, setting: "denied", origin: origin1 });
  await evaluate(s, "document.getElementById('locate').click()");
  check("position denied: own message, no result", (await settled(s)) === "position_failed" &&
    (await stateText(s)).includes("許可されていません") && (await evaluate(s, "document.getElementById('result').hidden")));
  await shot(s, "03-position-denied.png");

  // 3. invalid input: refused before the request; the API's 422 when sent anyway
  await submit(s, "91", "0");
  check("invalid input refused in the page", (await settled(s)) === "api_failed" && (await stateText(s)).includes("-90〜90"));
  await evaluate(s, "window.HereRiskApp.requestLocation('91','0')");
  check("HTTP 422: the API's message", (await settled(s)) === "api_failed" && (await stateText(s)).includes("十進数で指定してください"));

  // 4. the fake API: XSS, several sources, section failures, elevation 0 / negative, answer order
  s = await newPage();
  await open(s, P.ui2);
  await evaluate(s, "window.HereRiskApp.requestLocation('1','0')");
  await settled(s);
  t = await text(s);
  const imgs = await evaluate(s, "document.querySelectorAll('#result img, #result script').length");
  const xss = await evaluate(s, "window.__xss === undefined");
  check("XSS: payload shown as text, never run", imgs === 0 && xss && t.includes("<img src=x onerror="), `elements ${imgs}`);
  await evaluate(s, "window.HereRiskApp.requestLocation('4','139.8')");
  await settled(s);
  const n = await evaluate(s, "document.querySelectorAll('.hazard')[0].querySelectorAll('li.result').length");
  t = await text(s);
  check("several results kept apart (3 flood results)", n === 3 && t.includes("隅田川") && t.includes("荒川") && t.includes("中川"));
  check("tsunami result with the source caution", t.includes("5m以上 ～ 10m未満") && t.includes("大きい場合があります"));
  check("per-source counts, not merged", t.includes("このソースの該当: 区域 2・判定保留の区域 1"));
  await shot(s, "04-several-sources.png");
  await evaluate(s, "window.HereRiskApp.requestLocation('5','139')");
  await settled(s);
  t = await text(s);
  check("section failures shown per card", t.includes("2件の項目を取得できませんでした") && t.includes("取得失敗") &&
    t.includes("住所を取得できませんでした") && t.includes("取得できませんでした"));
  check("unknown with its reasons", t.includes("判定保留") && t.includes("境界線上"));
  await shot(s, "05-section-failures.png");
  await evaluate(s, "window.HereRiskApp.requestLocation('6','139')"); await settled(s);
  check("elevation 0 m", (await text(s)).includes("0 m"));
  await evaluate(s, "window.HereRiskApp.requestLocation('7','139')"); await settled(s);
  check("elevation negative", (await text(s)).includes("-2.5 m"));
  await evaluate(s, "window.HereRiskApp.requestLocation('2','0'); window.HereRiskApp.requestLocation('3','0'); true");
  await sleep(2500);
  t = await text(s);
  check("an older answer never replaces a newer one", t.includes("新しい応答") && !t.includes("古い応答"));

  // 5. the Location API is down
  s = await newPage();
  await open(s, P.ui3);
  await submit(s, "35.6", "139.7");
  check("API unreachable", (await settled(s)) === "api_failed" && (await stateText(s)).includes("接続できませんでした") &&
    (await evaluate(s, "document.getElementById('result').hidden")));
  await shot(s, "06-api-down.png");

  // 6. desktop width: centred, not stretched
  await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false }, s);
  const w = await evaluate(s, "document.querySelector('main').getBoundingClientRect().width");
  check("desktop: centred column", w <= 560, `main width ${w}`);

  writeFileSync(join(OUT, "results.json"), JSON.stringify(results, null, 1));
  console.log(`screenshots: ${OUT}`);
}

let code = 0;
try { await main(); } catch (e) { console.error(e); code = 1; }
finally { for (const p of procs) { try { p.kill(); } catch {} } }
if (results.some((r) => !r.ok)) code = 1;
process.exit(code);

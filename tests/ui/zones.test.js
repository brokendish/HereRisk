// Phase MAP-1C / MAP-1D: zones.js without a browser. node --test tests/ui/zones.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const Z = require("../../src/hererisk/ui/static/zones.js");

const VIEW = { west: 139.76, south: 35.67, east: 139.77, north: 35.68, width: 400, height: 300, zoom: 16 };
const moved = (d, v = VIEW) => ({ ...v, west: v.west + d, east: v.east + d });
const tick = () => new Promise((r) => setImmediate(r));
const CLASSES = { attribute: "A31a_205", scheme_id: "ksj-a31a-water-depth-rank", classes: [{ code: "1", label: "一" }, { code: "2", label: "二" }] };
const doc = (more = {}) => ({ schema_version: "map-features-v0.1", status: "available", dataset: { classification: CLASSES },
  coverage: { view: "inside", service_prefectures: ["13"] }, counts: { features: 1, areas: 1, pending: 0, pending_without_outline: 0 }, features: [{}], ...more });
const text = (kind, data) => Z.describe({ loading: false, result: { kind, data } }).lines.join("");

test("a request: the view with a margin, within the API's limits; too wide is not asked", () => {
  const r = Z.request(VIEW);
  assert.deepEqual(r, { zoom: 16, box: [139.759, 35.669, 139.771, 35.681] });
  assert.ok(Z.covers(r, VIEW) && Z.covers(r, moved(0.0005)));
  assert.ok(!Z.covers(r, moved(0.002)) && !Z.covers(r, { ...VIEW, zoom: 15 }) && !Z.covers(null, VIEW));
  const wide = Z.request({ ...VIEW, width: 2000 });                     // 10 % would be above 2048 px
  assert.ok((wide.box[2] - wide.box[0]) / 0.01 * 2000 <= 2048 && Z.covers(wide, VIEW));
  assert.ok(Z.request({ ...VIEW, zoom: 13 }).tooWide && Z.request({ ...VIEW, width: 2100 }).tooWide);
  assert.equal(Z.address({ dataset: "local-a31a-2025-13" }, r), "/api/v1/map/features?dataset=local-a31a-2025-13&bbox=139.759,35.669,139.771,35.681&zoom=16");
});

test("an answer that does not hold together is a failure, never 'no zone'", () => {
  assert.equal(Z.read(200, doc()).kind, "available");
  assert.equal(Z.read(200, doc({ status: "not_prepared", features: null })).kind, "not_prepared");
  for (const bad of [null, {}, doc({ schema_version: "x" }), doc({ status: "ok" }), doc({ features: [] }), doc({ features: null }), doc({ counts: null }),
                     doc({ status: "not_prepared" })]) assert.equal(Z.read(200, bad).kind, "failed");
  const err = (status, code) => Z.read(status, { error: { code } }).kind;
  assert.deepEqual([err(422, "limit_exceeded"), err(422, "view_too_large"), err(503, "busy"), err(404, "ui_map_not_configured"), err(503, "dataset_unavailable"), err(404, "dataset_not_found"),
    err(422, "invalid_input"), err(502, "ui_upstream_unreachable"), Z.read(500, null).kind], ["too_wide", "too_wide", "busy", "not_configured", "unavailable", "gone", "failed", "failed", "failed"]);
});

test("the words keep 'none', 'unknown', 'not prepared' and 'failed' apart", () => {
  const none = { features: 0, areas: 0, pending: 0, pending_without_outline: 0 };
  assert.match(text("empty", doc({ counts: none })), /該当する区域はありません。安全を意味するものではありません/);
  assert.match(text("not_prepared", doc()), /未整備です（対象地域は東京都）。区域がないという意味ではありません/);
  const u = text("unknown", doc({ counts: { features: 3, areas: 0, pending: 3, pending_without_outline: 1 }, coverage: { view: "partial", service_prefectures: ["13", "47"] } }));
  for (const w of ["ないとは言えません", "判定保留2件は", "表示できない判定保留が1件", "対象地域（東京都・沖縄県）の外（海を含む）が含まれます"]) assert.ok(u.includes(w), u);
  assert.equal(text("too_wide").startsWith("表示範囲が広すぎます。地図を拡大してください。"), true);
  for (const k of ["too_wide", "busy", "failed"]) assert.ok(text(k).includes("区域は表示していません"));
  assert.equal(Z.describe({ loading: false, result: { kind: "failed" } }).retry, true);
  assert.match(Z.describe({ loading: true, result: { kind: "available", data: doc() } }).lines[0], /前の表示範囲/);
});

test("undecided zones are told for the whole view, only when an answer on the map has some; the source is not blamed", () => {
  const n = (pending, pending_without_outline = 0) => doc({ counts: { features: pending, areas: 0, pending, pending_without_outline } });
  const said = "この範囲には、区域の内外を確定できない形状が含まれます。色のない場所も「区域外」とは限りません。";
  assert.deepEqual([[], [n(0)], [n(0), {}], [n(0), n(2)], [n(1, 1)]].map(Z.pendingNotice), ["", "", "", said, said]);
  assert.ok(!text("unknown", n(2)).includes("問題") && text("unknown", n(2)).includes("HereRiskの判定規則"));
});

test("classes follow the source; an unknown one is not put into another class", () => {
  const f = (v) => ({ properties: { source_attributes: { A31a_205: v } } });
  const d = { classification: CLASSES };
  assert.deepEqual([1, "2", 7, null, undefined].map((v) => Z.classifier(d).indexOf(f(v))), [0, 1, 2, 2, 2]);
  assert.deepEqual(Z.classesOf(d).map((c) => c.label), ["一", "二", "区分を確認できない区域"]);
  assert.equal(new Set(Z.classesOf({ classification: { ...CLASSES, scheme_id: "other" } }).map((c) => c.fill)).size, 1);    // no colour guessed
  assert.equal(Z.classesOf({}).length, 1);
});

test("tsunami: the source's own wording by the very same text, colours only from the checked order (MAP-1E-C)", () => {
  const f = (v) => ({ properties: { source_attributes: { A40_003: v } } });
  const of = (labels) => ({ classification: { attribute: "A40_003", scheme_id: "ksj-a40-source-wording", labels } });
  const words = ["～0.3m未満", "0.3m以上 ～ 0.5m未満", "0.5m以上 ～ 1m未満", "1m以上 ～ 3m未満", "3m以上 ～ 5m未満", "5m以上 ～ 10m未満", "10m以上 ～ 20m未満", "20m以上"];
  const d = of(words.map((label, i) => ({ label, display_order: i + 1 })));
  assert.deepEqual(Z.classesOf(d).map((c) => c.label), [...words, "区分を確認できない区域"]);
  assert.deepEqual(Z.classesOf(d).map((c) => c.fill), ["#DCE3F8", "#BFCBF0", "#9FB0E6", "#7E93DA", "#6077CB", "#465DB6", "#31459A", "#1F2D72", "#B9BBBE"]);
  // another wave dash, another space, a number, nothing: not put into the class that looks alike
  assert.deepEqual([words[1], "0.3m以上 〜 0.5m未満", "0.3m以上～0.5m未満", 3, null, undefined].map((v) => Z.classifier(d).indexOf(f(v))), [1, 8, 8, 8, 8, 8]);
  const unknown = Z.classesOf(of([{ label: "5m以上", display_order: null }, { label: "１ｍ", display_order: null }]));
  assert.deepEqual(unknown.slice(0, 2).map((c) => [c.code, c.label, c.fill]), [["5m以上", "5m以上（表示順を確認していない区分）", "#B9BBBE"], ["１ｍ", "１ｍ（表示順を確認していない区分）", "#B9BBBE"]]);
  assert.equal(new Set(Z.classesOf(of(Array.from({ length: 12 }, (_, i) => ({ label: `区分${i}`, display_order: i + 1 })))).map((c) => c.fill)).size, 13);
});

test("tsunami: no zone here is told in the server's words, the check of HereRisk as such", () => {
  const none = { features: 0, areas: 0, pending: 0, pending_without_outline: 0 };
  const dataset = { empty_notice: "区域は、この範囲にありません。影響がないことを意味しません。", holdings_note: { checked_on: "2026-12-20", text: "登録は島の周辺です。" } };
  const lines = (d, kind = "empty") => Z.describe({ loading: false, result: { kind, data: doc({ counts: none, dataset: d }) } }).lines;
  assert.deepEqual(lines(dataset), [dataset.empty_notice, "収録状況（HereRiskによる登録データの確認、2026-12-20）：登録は島の周辺です。"]);
  assert.deepEqual(lines({ empty_notice: dataset.empty_notice }), [dataset.empty_notice]);
  for (const kind of ["unknown", "not_prepared"]) assert.ok(!lines(dataset, kind).join("").includes("島の周辺"));
});

// ---- the list and the queue (Phase MAP-1D)
const item = (id, more = {}, dataset = {}) => ({ dataset: { dataset_id: id, hazard: "flood", organization: `主体${id}`, title: "題名", generation: "g1", ...dataset },
  usability: { state: "usable" }, coverage: { view: "inside", service_prefectures: ["13"] }, ...more });
const region = (more = {}) => ({ admin_coverage: "partial", unidentified_area: false, prefectures: [{ prefecture_code: "13", prefecture_name: "東京都", registration: "registered" }], ...more });
const listDoc = (ids, more = {}) => ({ schema_version: "map-datasets-v0.1", hazard: "flood", region: region(), datasets: ids.map((i) => (typeof i === "string" ? item(i) : i)), ...more });
const DOWN = { usability: { state: "unavailable", reason: "index_check_failed" } };

function harness() {
  const asked = [], lists = [];
  const fetcher = (u, { signal }) => new Promise((resolve, reject) => {
    signal.addEventListener("abort", () => reject(new Error("aborted")));
    (u.includes("/datasets?") ? lists : asked).push({ u, signal, id: new URL(u, "http://x").searchParams.get("dataset"),
      answer: (d, status = 200) => { resolve({ status, json: async () => d }); return tick(); }, fail: () => { reject(new Error("net")); return tick(); } });
  });
  const loader = Z.createLoader("flood", fetcher, () => {});
  return { asked, lists, loader, on: () => true, entry: (id) => loader.entries.find((e) => e.source.dataset === id) };
}
/* one data set, listed for VIEW, its zones under way */
async function one() {
  const h = harness();
  h.loader.update(VIEW, h.on);
  await h.lists[0].answer(listDoc(["aaa"]));
  return { ...h, e: h.entry("aaa") };
}

test("a newer view replaces the older request; a late answer is not used", async () => {
  const { asked, lists, loader, e, on } = await one();
  loader.update(moved(0.0002), on);                                     // inside what is being asked: the same request
  assert.deepEqual([asked.length, lists.length], [1, 1]);
  loader.update(moved(0.01), on);
  assert.ok(asked[0].signal.aborted && lists.length === 2 && asked.length === 1);      // the list of the new view first
  await lists[1].answer(listDoc(["aaa"]));
  await asked[1].answer(doc({ tag: "new" })); await asked[0].answer(doc({ tag: "old" }));
  assert.equal(e.result.data.tag, "new");
  loader.update(moved(0.0101), on);
  assert.deepEqual([asked.length, lists.length], [2, 2]);               // inside the answers' box: reused
  loader.update({ ...moved(0.0101), zoom: 17 }, on);
  assert.deepEqual([asked.length, lists.length], [3, 2]);               // another zoom: the zones again, not the list
});

test("failure and limit keep nothing; folded or layer off asks nothing", async () => {
  const none = harness();
  none.loader.update(null, none.on);
  assert.equal(none.lists.length, 0);
  const { asked, lists, loader, e, on } = await one();
  await asked[0].answer(doc());
  loader.moved(moved(0.01)); assert.ok(e.outside && loader.list.outside);
  loader.moved(VIEW); assert.ok(!e.outside && !loader.list.outside);
  loader.update(moved(0.01), on);
  assert.equal(Z.describe(e).kind === "loading" && e.result.kind, "available");        // the old zones, told as old
  await lists[1].answer(listDoc(["aaa"])); await asked[1].fail();
  assert.deepEqual([e.result, e.request], [{ kind: "failed" }, null]);
  loader.update(moved(0.01), on);                                       // 再試行
  assert.deepEqual([asked.length, lists.length], [3, 2]);
  await asked[2].answer({ error: { code: "limit_exceeded" } }, 422);
  assert.deepEqual([e.result, e.request], [{ kind: "too_wide" }, null]);
  loader.update({ ...VIEW, zoom: 12 }, on);
  assert.deepEqual([asked.length, lists.length], [3, 2]);
  loader.update(VIEW, on); await lists[2].answer(listDoc(["aaa"])); loader.update(null, on);         // folded while asking
  assert.ok(asked[3].signal.aborted && !e.loading);
});

test("at most two at once, in order; what waits and is not needed any more is never sent", async () => {
  const { asked, lists, loader, on, entry } = harness();
  const ids = ["aaa", "bbb", "ccc", "ddd", "eee"], off = new Set();
  const isOn = (s) => !off.has(s.dataset), sent = () => asked.map((a) => a.id).join();
  loader.update(VIEW, on); await lists[0].answer(listDoc(ids));
  assert.equal(sent(), "aaa,bbb");
  assert.deepEqual(loader.gate.counts(), { running: 2, waiting: 3 });
  assert.ok(ids.every((i) => Z.describe(entry(i)).kind === "loading"));
  off.add("ccc"); loader.update(VIEW, isOn);                            // switched off while waiting
  assert.equal(loader.gate.counts().waiting, 2);
  await asked[0].answer(doc());
  assert.equal(sent(), "aaa,bbb,ddd");                                  // ccc was skipped
  loader.update(moved(0.01), isOn);                                     // another view: bbb, ddd given up, eee never sent
  await tick();
  assert.ok(asked[1].signal.aborted && asked[2].signal.aborted && lists.length === 2);
  assert.deepEqual([sent(), loader.gate.counts().waiting], ["aaa,bbb,ddd", 0]);
  await lists[1].answer(listDoc(ids));
  assert.equal(sent(), "aaa,bbb,ddd,aaa,bbb");
  loader.update(null, isOn); await tick();                              // folded
  assert.deepEqual([loader.gate.counts(), asked.length], [{ running: 0, waiting: 0 }, 5]);
  loader.update(moved(0.01), isOn); await tick();                       // opened again: the list is still good
  assert.deepEqual([lists.length, asked.length], [2, 7]);
  for (let i = 5; i < asked.length; i++) await asked[i].answer(doc());
  assert.equal(sent().split(",").slice(5).join(), "aaa,bbb,ddd,eee");
  assert.deepEqual(loader.gate.counts(), { running: 0, waiting: 0 });
});

test("outside the view is not deleted; coming back keeps the entry", async () => {
  const { asked, lists, loader, on, entry } = harness();
  loader.update(VIEW, on); await lists[0].answer(listDoc(["aaa", "bbb"]));
  await asked[0].answer(doc()); await asked[1].answer(doc());
  const b = entry("bbb");
  loader.update(moved(0.01), on); await lists[1].answer(listDoc(["aaa", "ccc"]));
  assert.deepEqual([b.present, b.result, entry("ccc").present], [false, null, true]);
  assert.match(Z.describeList(loader.list, loader.entries).lines.join(), /対象外のデータ：1件（表示の設定は保持/);
  assert.ok(!asked.slice(2).some((a) => a.id === "bbb"));
  loader.update(VIEW, on); await tick();                                // the list waits for the two given up
  await lists[2].answer(listDoc(["aaa", "bbb"]));
  assert.ok(b === entry("bbb") && b.present && b.loading);
});

test("not usable: told for each and for all, never asked; a failed list leaves nothing and is not replaced", async () => {
  const { asked, lists, loader, on, entry } = harness();
  const words = () => Z.describeList(loader.list, loader.entries);
  loader.update(VIEW, on); await lists[0].answer(listDoc(["aaa", item("bbb", DOWN), item("ccc", { usability: { state: "new-state" } })]));
  assert.deepEqual([asked.map((a) => a.id), Z.describe(entry("bbb")).kind, Z.describe(entry("ccc")).kind, words().lines], [["aaa"], "unavailable", "unavailable", []]);
  loader.update(moved(0.01), on); await lists[1].answer(listDoc([item("aaa", DOWN), item("bbb", DOWN)]));
  assert.ok(asked.length === 1 && asked[0].signal.aborted && entry("aaa").present);
  assert.match(words().lines.join(), /登録されている洪水のデータは、すべて現在利用できません。区域がないという意味ではありません/);
  loader.update(moved(0.02), on); await lists[2].answer(listDoc(["aaa"]));
  assert.equal(entry("aaa").loading, true);                             // usable again
  for (const [status, code, kind, text] of [[503, "region_undetermined", "region", /地域を判定できませんでした/], [503, "busy", "busy", /混み合って/], [500, "read_failed", "failed", /一覧を取得できませんでした/]]) {
    loader.update(moved(0.03), on); await lists.at(-1).answer({ error: { code } }, status);
    assert.deepEqual([words().kind, words().retry, loader.entries.some((e) => e.present || e.result || e.loading)], [kind, true, false]);
    assert.match(words().lines.join(), text);
  }
  loader.update(moved(0.03), on); await lists.at(-1).answer(listDoc(["aaa"]));      // 再試行
  assert.ok(entry("aaa").present);
});

test("the list's words: not registered and not known are told apart; a broken list is a failure", () => {
  const say = (r) => Z.describeList({ hazard: "flood", result: { kind: "listed", data: listDoc([], { region: region(r) }) } }, []).lines.join("");
  assert.match(say({ prefectures: [{ prefecture_name: "神奈川県", registration: "none_registered" }] }), /^神奈川県の洪水の区域データは登録されていません。区域がないという意味ではありません。$/);
  assert.match(say({ prefectures: [], unidentified_area: true }), /^この範囲は都道府県を確認できません（海、または未登録の地域）/);
  assert.match(say({ prefectures: [], unidentified_area: true, admin_coverage: "national" }), /（海など）/);
  const kind = (d) => Z.readList(200, d, "flood").kind;
  assert.equal(kind(listDoc(["aaa"])), "listed");
  for (const bad of [null, {}, listDoc(["aaa", "aaa"]), listDoc(["../x"]), listDoc([item("aaa", {}, { hazard: "tsunami" })]), listDoc([], { hazard: "tsunami" }), listDoc([], { datasets: null }), listDoc([item("aaa", { usability: null })])])
    assert.equal(kind(bad), "failed");
});

test("a list older than the zones is asked again once, not for ever", async () => {
  const { asked, lists, loader, on, entry } = harness();
  const of = (g) => doc({ dataset: { classification: CLASSES, generation: g } });
  loader.update(VIEW, on); await lists[0].answer(listDoc(["aaa"]));
  await asked[0].answer(of("g2"));
  assert.deepEqual([entry("aaa").result.kind, lists.length], ["available", 2]);        // shown, and the list again
  await lists[1].answer(listDoc([item("aaa", {}, { generation: "g2" })]));
  assert.deepEqual([asked.length, lists.length], [1, 2]);
  const x = harness();
  x.loader.update(VIEW, x.on); await x.lists[0].answer(listDoc(["aaa"]));
  await x.asked[0].answer({ error: { code: "dataset_not_found" } }, 404);
  await x.lists[1].answer(listDoc(["aaa"])); await x.asked[1].answer({ error: { code: "dataset_not_found" } }, 404);
  assert.deepEqual([x.asked.length, x.lists.length, Z.describe(x.entry("aaa")).kind], [2, 2, "failed"]);
  const y = harness();
  y.loader.update(VIEW, y.on); await y.lists[0].answer(listDoc(["aaa"]));
  await y.asked[0].answer({ error: { code: "dataset_unavailable" } }, 503);
  y.loader.update(VIEW, y.on);                                          // listed as usable, but the server says no: believed
  assert.deepEqual([y.asked.length, y.lists.length, Z.describe(y.entry("aaa")).kind], [1, 1, "unavailable"]);
});

test("two hazards: one queue of two, separate lists and failures (MAP-1E-C)", async () => {
  const open = [], gate = Z.createGate(Z.MAX_AT_ONCE);
  const fetcher = (u, { signal }) => new Promise((resolve, reject) => {
    signal.addEventListener("abort", () => reject(new Error("aborted")));
    open.push({ u, signal, answer: (d, status = 200) => { resolve({ status, json: async () => d }); return tick(); } });
  });
  const flood = Z.createLoader("flood", fetcher, () => {}, () => {}, gate), tsunami = Z.createLoader("tsunami", fetcher, () => {}, () => {}, gate);
  const on = () => true, list = (hazard, ids) => listDoc(ids.map((i) => item(i, {}, { hazard })), { hazard });
  flood.update(VIEW, on); tsunami.update(VIEW, on);
  assert.deepEqual(open.map((a) => a.u.match(/hazard=(\w+)/)[1]), ["flood", "tsunami"]);
  await open[0].answer(list("flood", ["aaa", "bbb"]));
  assert.deepEqual([open.length, gate.counts()], [3, { running: 2, waiting: 1 }]);           // aaa; bbb waits behind the tsunami list
  await open[1].answer({ error: { code: "read_failed" } }, 500);
  assert.equal(Z.describeList(tsunami.list, tsunami.entries).lines[0], "データの一覧を取得できませんでした。区域は表示していません。");
  await open[2].answer(doc()); await open[3].answer(doc());
  assert.deepEqual(flood.entries.map((e) => e.result.kind), ["available", "available"]);       // flood is not touched by it
  tsunami.update(VIEW, on); await open[4].answer(list("tsunami", ["ttt"]));
  flood.update(moved(0.01), on); tsunami.update(moved(0.01), on);                              // ttt is given up, both lists asked
  assert.ok(open[5].signal.aborted); await tick();
  assert.deepEqual([open.length, gate.counts()], [8, { running: 2, waiting: 0 }]);
  await open[6].answer(list("flood", ["aaa", "bbb"])); await open[7].answer(list("tsunami", ["ttt"]));
  assert.deepEqual([open.length, gate.counts()], [10, { running: 2, waiting: 1 }]);            // ttt waits
  tsunami.update(null, on);                                                                    // tsunami off: never sent
  await open[8].answer(doc()); await open[9].answer({ error: { code: "busy" } }, 503);
  assert.deepEqual([open.length, gate.counts()], [10, { running: 0, waiting: 0 }]);
  assert.deepEqual(flood.entries.map((e) => e.result.kind), ["available", "busy"]);
  assert.ok(!tsunami.entries[0].loading);
});

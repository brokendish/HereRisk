// Phase MAP-1C: zones.js without a browser. node --test tests/ui/zones.test.js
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
  assert.equal(Z.address(Z.SOURCES[0], r), "/api/v1/map/features?dataset=local-a31a-2025-13&bbox=139.759,35.669,139.771,35.681&zoom=16");
});

test("an answer that does not hold together is a failure, never 'no zone'", () => {
  assert.equal(Z.read(200, doc()).kind, "available");
  assert.equal(Z.read(200, doc({ status: "not_prepared", features: null })).kind, "not_prepared");
  for (const bad of [null, {}, doc({ schema_version: "x" }), doc({ status: "ok" }), doc({ features: [] }), doc({ features: null }), doc({ counts: null }),
                     doc({ status: "not_prepared" })]) assert.equal(Z.read(200, bad).kind, "failed");
  const err = (status, code) => Z.read(status, { error: { code } }).kind;
  assert.deepEqual([err(422, "limit_exceeded"), err(422, "view_too_large"), err(503, "busy"), err(404, "ui_map_not_configured"), err(503, "dataset_unavailable"),
    err(422, "invalid_input"), err(502, "ui_upstream_unreachable"), Z.read(500, null).kind], ["too_wide", "too_wide", "busy", "not_configured", "failed", "failed", "failed", "failed"]);
});

test("the words keep 'none', 'unknown', 'not prepared' and 'failed' apart", () => {
  const none = { features: 0, areas: 0, pending: 0, pending_without_outline: 0 };
  assert.match(text("empty", doc({ counts: none })), /該当する区域はありません。安全を意味するものではありません/);
  assert.match(text("not_prepared", doc()), /未整備です（対象地域は東京都）。区域がないという意味ではありません/);
  const u = text("unknown", doc({ counts: { features: 3, areas: 0, pending: 3, pending_without_outline: 1 }, coverage: { view: "partial", service_prefectures: ["13", "47"] } }));
  for (const w of ["ないとは言えません", "判定保留2件は", "表示できない判定保留が1件", "対象地域（東京都・沖縄県）の外が含まれます"]) assert.ok(u.includes(w), u);
  assert.equal(text("too_wide").startsWith("表示範囲が広すぎます。地図を拡大してください。"), true);
  for (const k of ["too_wide", "busy", "failed"]) assert.ok(text(k).includes("区域は表示していません"));
  assert.equal(Z.describe({ loading: false, result: { kind: "failed" } }).retry, true);
  assert.match(Z.describe({ loading: true, result: { kind: "available", data: doc() } }).lines[0], /前の表示範囲/);
});

test("classes follow the source; an unknown one is not put into another class", () => {
  const f = (v) => ({ properties: { source_attributes: { A31a_205: v } } });
  const d = { classification: CLASSES };
  assert.deepEqual([1, "2", 7, null, undefined].map((v) => Z.classIndex(d, f(v))), [0, 1, 2, 2, 2]);
  assert.deepEqual(Z.classesOf(d).map((c) => c.label), ["一", "二", "区分を確認できない区域"]);
  assert.equal(new Set(Z.classesOf({ classification: { ...CLASSES, scheme_id: "other" } }).map((c) => c.fill)).size, 1);    // no colour guessed
  assert.equal(Z.classesOf({}).length, 1);
});

function harness() {
  const asked = [], changes = [];
  const fetcher = (u, { signal }) => new Promise((resolve, reject) => {
    signal.addEventListener("abort", () => reject(new Error("aborted")));
    asked.push({ u, signal, answer: (d, status = 200) => resolve({ status, json: async () => d }), fail: () => reject(new Error("net")) });
  });
  const loader = Z.createLoader([Z.SOURCES[0]], fetcher, (e) => changes.push(e.loading));
  return { asked, loader, e: loader.entries[0], on: () => true };
}

test("a newer view replaces the older request; a late answer is not used", async () => {
  const { asked, loader, e, on } = harness();
  loader.update(VIEW, on);
  loader.update(moved(0.0002), on);                                     // inside what is being asked: the same request
  assert.equal(asked.length, 1);
  loader.update(moved(0.01), on);
  assert.equal(asked.length, 2);
  assert.ok(asked[0].signal.aborted);
  asked[1].answer(doc({ tag: "new" })); await tick();
  asked[0].answer(doc({ tag: "old" })); await tick();
  assert.equal(e.result.data.tag, "new");
  loader.update(moved(0.0101), on);
  assert.equal(asked.length, 2);                                        // inside the answer's box: reused
});

test("failure and limit keep nothing; folded or layer off asks nothing", async () => {
  const { asked, loader, e, on } = harness();
  loader.update(null, on); loader.update(VIEW, () => false);
  assert.equal(asked.length, 0);
  loader.update(VIEW, on); asked[0].answer(doc()); await tick();
  loader.moved(moved(0.01)); assert.equal(e.outside, true);
  loader.moved(VIEW); assert.equal(e.outside, false);
  loader.update(moved(0.01), on);
  assert.equal(e.loading && e.result.kind, "available");                // the old zones, told as old
  asked[1].fail(); await tick();
  assert.deepEqual([e.result, e.request], [{ kind: "failed" }, null]);
  loader.update(moved(0.01), on);                                       // 再試行
  assert.equal(asked.length, 3);
  asked[2].answer({ error: { code: "limit_exceeded" } }, 422); await tick();
  assert.deepEqual([e.result, e.request], [{ kind: "too_wide" }, null]);
  loader.update({ ...VIEW, zoom: 12 }, on);
  assert.equal(asked.length, 3);
  loader.update(VIEW, on); loader.update(null, on);                     // folded while asking
  assert.ok(asked[3].signal.aborted && !e.loading);
});

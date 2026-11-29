// Phase UI-1: the result screen's view model (src/hererisk/ui/static/view.js). node --test tests/ui
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const V = require("../../src/hererisk/ui/static/view.js");

const src = (n) => ({ source_id: `s${n}`, organization: `機関${n}`, title: `データ${n}`, data_version: "2025" });
const base = (over = {}) => ({
  schema_version: "location-v0.1", mode: "local", location: { lat: 35.1, lon: 139.2 },
  address: { provider: "a", synthetic: false, status: "available", notice: "推定です",
             result: { display_name: "東京都千代田区丸の内一丁目付近", is_confirmed_address: false, distance_m: 41.5 },
             source: src(9) },
  elevation: { provider: "e", synthetic: false, status: "available", result: { elevation_m: 3.2, unit: "m" } },
  hazards: {
    flood: { provider: "f", synthetic: false, status: "no_match", results: [], searched_sources: ["s1"], notice: "安全であることを意味しません" },
    tsunami: { provider: "t", synthetic: false, status: "not_available", results: null, reason: "outside_service_region" },
    storm_surge: { provider: "storm_surge", synthetic: false, status: "not_available" },
    landslide: { provider: "landslide", synthetic: false, status: "not_available" },
  },
  notice: "公式情報の提示です。", evaluated_at: "2026-11-29T09:00:00Z", ...over,
});
const hz = (doc, k) => V.screenView(doc).hazards.find((h) => h.kind === k);

test("a normal document: every section, the fixed hazard order", () => {
  const v = V.screenView(base());
  assert.equal(v.ok, true);
  assert.deepEqual(v.hazards.map((h) => h.name), ["洪水", "津波", "高潮", "土砂災害"]);
  assert.equal(v.address.title, "東京都千代田区丸の内一丁目付近");
  assert.equal(v.address.estimated, true);
  assert.equal(v.elevation.title, "3.2 m");
  assert.equal(v.sample, false);
  assert.equal(v.sectionErrors, 0);
});

test("the five states: labels only from status; no_match is never safe", () => {
  const labels = {};
  for (const s of ["available", "no_match", "unknown", "not_available", "error"]) {
    const sec = { provider: "f", synthetic: false, status: s, results: s === "available" ? [{ source: src(1), original_class: { label: "x" } }] : s === "no_match" ? [] : null,
                  searched_sources: ["s1"], error: s === "error" ? { code: "provider_failed", message: "情報の取得処理に失敗しました。" } : undefined };
    labels[s] = hz(base({ hazards: { ...base().hazards, flood: sec } }), "flood").label;
  }
  assert.deepEqual(labels, { available: "区域内", no_match: "区域外", unknown: "判定保留",
                             not_available: "情報を利用できません", error: "取得失敗" });
  for (const l of Object.values(labels)) assert.ok(!/安全|危険|影響なし|浸水しない/.test(l));
});

test("unknown: reasons are explained only when the API gives them; never assumed to be a boundary", () => {
  const withReasons = hz(base({ hazards: { ...base().hazards, flood: { provider: "f", synthetic: false, status: "unknown", results: null,
    reasons: ["zone_boundary_contact", "service_region_boundary", "pending_geometry_zone"] } } }), "flood");
  assert.equal(withReasons.label, "判定保留");
  assert.equal(withReasons.details.length, 3);
  const bare = hz(base({ hazards: { ...base().hazards, storm_surge: { provider: "x", synthetic: true, status: "unknown", results: null,
    reason: "invalid_geometry_in_source" } } }), "storm_surge");
  assert.equal(bare.label, "判定保留");
  assert.deepEqual(bare.details, []);                          // an unknown reason gets no invented words
});

test("not_available: '未整備' is never assumed; a defined reason is explained", () => {
  const plain = hz(base(), "landslide");
  assert.equal(plain.label, "情報を利用できません");
  assert.deepEqual(plain.details, []);
  assert.match(hz(base(), "tsunami").details[0], /対象地域の外/);
});

test("error: the API's public message; never shown as outside", () => {
  const e = hz(base({ hazards: { ...base().hazards, flood: { provider: "f", synthetic: false, status: "error",
    error: { code: "timeout", message: "情報の取得が時間内に終わりませんでした。" } } } }), "flood");
  assert.equal(e.label, "取得失敗");
  assert.deepEqual(e.details, ["情報の取得が時間内に終わりませんでした。"]);
  assert.equal(V.screenView(base({ hazards: { ...base().hazards, flood: e } })).ok, true);
});

test("available with several sources: each result kept, nothing merged or ranked", () => {
  const flood = { provider: "f", synthetic: false, status: "available", results: [
    { source: { ...src(1), scenario: "maximum" }, feature_ref: "z1", original_class: { code: "3", label: "3.0m以上5.0m未満" }, river_name_in_source: "荒川" },
    { source: src(2), feature_ref: "z2", original_class: { code: "2", label: "0.5m以上3.0m未満" } },
    { source: src(2), feature_ref: "z3", original_class: { code: "5", label: "10.0m以上20.0m未満" } }],
    sources: [{ ...src(1), service_region_relation: "inside", zones: [{}], boundary_contacts: [], unknowns: [{}],
                attribution: { text: "出典1" } },
              { ...src(2), service_region_relation: "boundary", zones: [{}, {}], boundary_contacts: [], unknowns: [] }] };
  const v = hz(base({ hazards: { ...base().hazards, flood } }), "flood");
  assert.equal(v.results.length, 3);
  assert.deepEqual(v.results.map((r) => r.classLabel), ["3.0m以上5.0m未満", "0.5m以上3.0m未満", "10.0m以上20.0m未満"]);
  assert.match(v.results[0].source, /機関1/);
  assert.equal(v.sources.length, 2);
  assert.equal(v.sources[0].zones, 1);
  assert.equal(v.sources[0].unknowns, 1);
  assert.equal(v.sources[1].relation, "対象地域の境界付近");
  assert.equal(v.sources[0].attribution, "出典1");
});

test("tsunami available: the source text and attribute kept", () => {
  const tsunami = { provider: "t", synthetic: false, status: "available", results: [
    { source: src(5), feature_ref: "loc-tz-1", original_class: { code: null, label: "5m以上 ～ 10m未満" }, source_attribute: "A40_003" }],
    source_caution: "実際の津波はこの津波浸水想定よりも大きい場合があります。" };
  const v = hz(base({ hazards: { ...base().hazards, tsunami } }), "tsunami");
  assert.equal(v.label, "区域内");
  assert.equal(v.results[0].classLabel, "5m以上 ～ 10m未満");
  assert.equal(v.results[0].classCode, null);
  assert.ok(v.cautions.includes("実際の津波はこの津波浸水想定よりも大きい場合があります。"));
});

test("address: available / unknown with candidates / not_available / error", () => {
  const a = (sec) => V.screenView(base({ address: sec })).address;
  assert.equal(a({ provider: "a", synthetic: false, status: "not_available", result: null, reason: "out_of_coverage" }).title, "住所の情報を利用できません");
  const u = a({ provider: "a", synthetic: false, status: "unknown", result: null, reason: "municipality_boundary_ambiguous",
                candidates: [{ prefecture: "東京都", municipality: "狛江市" }, { prefecture: "神奈川県", municipality: "川崎市多摩区" }] });
  assert.match(u.title, /市区町村の境界付近/);
  assert.deepEqual(u.lines, ["候補: 東京都狛江市", "候補: 神奈川県川崎市多摩区"]);
  assert.match(a({ provider: "a", synthetic: false, status: "error", error: { code: "provider_failed", message: "情報の取得処理に失敗しました。" } }).lines[0], /失敗/);
});

test("elevation: 0 m and negative values are values; a missing one is not 0", () => {
  const e = (sec) => V.screenView(base({ elevation: sec })).elevation.title;
  assert.equal(e({ provider: "e", synthetic: false, status: "available", result: { elevation_m: 0, unit: "m" } }), "0 m");
  assert.equal(e({ provider: "e", synthetic: false, status: "available", result: { elevation_m: -1.25, unit: "m" } }), "-1.25 m");
  assert.equal(e({ provider: "e", synthetic: false, status: "not_available", result: null }), "取得できませんでした");
  assert.equal(e({ provider: "e", synthetic: false, status: "unknown", result: { elevation_m: null } }), "取得できませんでした");
  assert.equal(e({ provider: "e", synthetic: false, status: "error", error: { code: "timeout", message: "m" } }), "取得できませんでした");
});

test("sample and synthetic are flagged", () => {
  assert.equal(V.screenView(base({ mode: "sample" })).sample, true);
  const doc = base();
  doc.elevation.synthetic = true;
  const v = V.screenView(doc);
  assert.equal(v.sample, false);
  assert.equal(v.anySynthetic, true);
  assert.equal(v.elevation.synthetic, true);
});

test("HTTP answers: 422 keeps the API's message, 502 / 504 mean the API could not be reached", () => {
  assert.equal(V.httpProblem(200, {}), null);
  assert.match(V.httpProblem(422, { error: { code: "invalid_input", message: "緯度（lat）・経度（lon）を十進数で指定してください。" } }), /十進数/);
  assert.equal(V.httpProblem(502, { error: { code: "ui_upstream_unreachable", message: "x" } }), "Location APIに接続できませんでした。");
  assert.match(V.httpProblem(500, null), /HTTP 500/);
  assert.equal(V.screenView({ error: { code: "x" } }).ok, false);
  assert.equal(V.screenView({ schema_version: "location-v9", hazards: {} }).ok, false);
});

test("geolocation failures: denied / unavailable / timeout", () => {
  assert.match(V.geolocationProblem(1), /許可されていません/);
  assert.match(V.geolocationProblem(2), /取得できませんでした/);
  assert.match(V.geolocationProblem(3), /時間内/);
});

test("coordinates: sent as printed (no rounding) when the API accepts them, else cut to 15 fraction digits", () => {
  assert.equal(V.coordinateText(35.681236), "35.681236");
  assert.equal(V.coordinateText(139.76712512345678), String(139.76712512345678));   // as JavaScript prints it
  assert.equal(V.coordinateText(35.12345678901234), "35.12345678901234");          // 14 digits: unchanged
  assert.equal(V.coordinateText(0.1234567890123456789), "0.123456789012346");       // 16+ digits -> 15
  assert.equal(V.coordinateText(1e-7), "0.0000001");                                 // exponent form -> plain
  assert.equal(V.coordinateText(-0), "0");
  assert.equal(V.coordinateText(NaN), null);
  for (const v of [35.681236, -33.8688197, 139.76712512345678, -179.99999999999997, 1e-7, 0.1234567890123456789]) {
    assert.ok(V.validCoordinateText("0", V.coordinateText(v)), v);                 // every printed value is accepted
  }
  assert.equal(V.validCoordinateText("35.6", "139.7"), true);
  for (const [a, b] of [["91", "0"], ["0", "181"], [" 35", "139"], ["1e3", "0"], ["+1", "0"], ["", "0"], ["0x10", "0"],
                        ["35.1234567890123456", "0"], ["NaN", "0"]]) {
    assert.equal(V.validCoordinateText(a, b), false, `${a},${b}`);
  }
});

test("no_match: a searched source id is named from the same section's sources, else kept as the id", () => {
  const flood = { provider: "f", synthetic: false, status: "no_match", results: [], searched_sources: ["s1", "s-unknown"],
                  sources: [{ ...src(1), service_region_relation: "inside", zones: [], boundary_contacts: [], unknowns: [] }] };
  const v = hz(base({ hazards: { ...base().hazards, flood } }), "flood");
  assert.deepEqual(v.searched, ["機関1 データ1 （2025）", "s-unknown"]);
});

test("the same source text of two prefectures is shown once", () => {
  const a = V.screenView(base({ address: { provider: "a", synthetic: false, status: "unknown", result: null,
    reason: "municipality_boundary_ambiguous", candidates: [], sources: [src(9), src(9)] } })).address;
  assert.equal(a.source, "機関9 データ9 （2025）");
});

// Phase UI-1 / UI-2: the result screen's view model (src/hererisk/ui/static/view.js). node --test tests/ui
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const V = require("../../src/hererisk/ui/static/view.js");
const M = require("../../src/hererisk/ui/static/map.js");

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
  assert.equal(v.address.tag, "推定・付近");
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
                             not_available: "利用できません", error: "取得失敗" });
  for (const l of Object.values(labels)) assert.ok(!/安全|危険|影響なし|浸水しない/.test(l));
});

test("unknown: reasons are explained only when the API gives them; never assumed to be a boundary", () => {
  const withReasons = hz(base({ hazards: { ...base().hazards, flood: { provider: "f", synthetic: false, status: "unknown", results: null,
    reasons: ["zone_boundary_contact", "service_region_boundary", "pending_geometry_zone"] } } }), "flood");
  assert.equal(withReasons.label, "判定保留");
  assert.equal(withReasons.reasons.length, 3);                   // no sources: every defined reason on the card
  const bare = hz(base({ hazards: { ...base().hazards, storm_surge: { provider: "x", synthetic: true, status: "unknown", results: null,
    reason: "invalid_geometry_in_source" } } }), "storm_surge");
  assert.equal(bare.label, "判定保留");
  assert.deepEqual(bare.reasons, []);                          // an unknown reason gets no invented words
});

test("not_available: '未整備' is never assumed; a defined reason is explained", () => {
  const plain = hz(base(), "landslide");
  assert.equal(plain.label, "利用できません");
  assert.equal(plain.compact, true);
  assert.deepEqual(plain.notes, []);                           // no reason, no notice: nothing invented
  assert.match(hz(base(), "tsunami").notes[0].text, /対象地域の外/);
});

test("error: the API's public message; never shown as outside", () => {
  const e = hz(base({ hazards: { ...base().hazards, flood: { provider: "f", synthetic: false, status: "error",
    error: { code: "timeout", message: "情報の取得が時間内に終わりませんでした。" } } } }), "flood");
  assert.equal(e.label, "取得失敗");
  assert.deepEqual(e.reasons, [{ text: "情報の取得が時間内に終わりませんでした。", err: true }]);
  assert.equal(e.retry, true);
  assert.equal(V.screenView(base({ hazards: { ...base().hazards, flood: e } })).ok, true);
});

test("available with several sources: results go to their source in API order, nothing merged or ranked", () => {
  const flood = { provider: "f", synthetic: false, status: "available", results: [
    { source: { ...src(1), scenario: "maximum" }, feature_ref: "z1", original_class: { code: "3", label: "3.0m以上5.0m未満" }, river_name_in_source: "荒川" },
    { source: src(2), feature_ref: "z2", original_class: { code: "2", label: "0.5m以上3.0m未満" } },
    { source: src(2), feature_ref: "z3", original_class: { code: "5", label: "10.0m以上20.0m未満" } }],
    searched_sources: ["s1", "s2"],
    sources: [{ ...src(1), scenario: "maximum", scenario_label: "想定最大規模", service_region_relation: "inside", zones: [{}], boundary_contacts: [], unknowns: [{}],
                attribution: { text: "出典1" } },
              { ...src(2), service_region_relation: "boundary", zones: [{}, {}], boundary_contacts: [], unknowns: [] }],
    data_use_notice: "利用条件は確認中です。" };
  const v = hz(base({ hazards: { ...base().hazards, flood } }), "flood");
  assert.equal(v.rows.length, 2);
  assert.deepEqual(v.rows.map((r) => r.zones.map((z) => z.value)), [["3.0m以上5.0m未満"], ["0.5m以上3.0m未満", "10.0m以上20.0m未満"]]);
  assert.equal(v.rows[0].zones[0].sub, "荒川 · 想定最大規模");      // the scenario name from the same section's source
  assert.equal(v.rows[0].name, "機関1");
  assert.match(v.rows[0].reason, /判定保留の区域が1件あります。この地点が区域の内側か外側かを確定できません（.*HereRiskの判定規則/);
  assert.match(v.details[0].kv.find(([k]) => k === "判定保留について")[1], /公式データ自体の誤りを意味するものではありません/);
  assert.equal(v.details[1].kv.some(([k]) => k === "判定保留について"), false);
  assert.match(v.rows[1].reason, /対象地域の境界付近/);
  assert.equal(v.summaryNote !== null, true);
  // details: per source, with the per-source counts, the attribution and the data use notice
  assert.equal(v.details.length, 2);
  assert.deepEqual(v.details[0].kv.find(([k]) => k === "想定"), ["想定", "想定最大規模（maximum）"]);
  assert.deepEqual(v.details[0].kv.find(([k]) => k === "該当"), ["該当", "区域 1件・判定保留の区域 1件"]);
  assert.ok(v.details[0].cite.includes("出典1") && v.details[0].cite.includes("利用条件は確認中です。"));
  assert.deepEqual(v.details[0].kv.filter(([k]) => k === "原典の分類"), [["原典の分類", "3.0m以上5.0m未満（コード 3）"]]);
});

test("tsunami available: the class label and attribute kept; the same caution sentence shown once", () => {
  const caution = "実際の津波はこの津波浸水想定よりも大きい場合があります。";
  const tsunami = { provider: "t", synthetic: false, status: "available", results: [
    { source: src(5), feature_ref: "loc-tz-1", original_class: { code: null, label: "5m以上 ～ 10m未満" }, source_attribute: "A40_003" }],
    notice: "公式データの情報があります。分類は原典の表記のままです。", source_caution: caution };
  const v = hz(base({ hazards: { ...base().hazards, tsunami } }), "tsunami");
  assert.equal(v.label, "区域内");
  assert.deepEqual(v.chips, [{ state: "in", label: "区域内", count: null }]);   // no sources list: one chip, no count
  assert.equal(v.rows[0].zones[0].value, "5m以上 ～ 10m未満");
  assert.equal(v.rows[0].zones[0].code, null);
  assert.equal(v.rows[0].zones[0].sub, "データ5（2025）");
  assert.ok(v.notes.some((n) => n.text === caution));
  const out = hz(base({ hazards: { ...base().hazards, tsunami: { provider: "t", synthetic: false, status: "no_match", results: [],
    searched_sources: ["s5"], sources: [{ ...src(5), service_region_relation: "inside", zones: [], boundary_contacts: [], unknowns: [] }],
    notice: "検索したデータの区域に含まれませんでした。安全であることを意味しません。",
    scope_notice: "登録されている津波浸水想定の区域に該当しませんでした。" + caution, source_caution: caution } } }), "tsunami");
  assert.equal(out.notes.map((n) => n.text).join("").split(caution).length - 1, 1);   // once, not twice
  assert.equal(out.notes[0].strong, true);                        // the no_match notice ("not safe") is emphasised
  assert.equal(out.notes.length, 2);                              // different sentences all stay
});

test("address: available / unknown with candidates / not_available / error", () => {
  const a = (sec) => V.screenView(base({ address: sec })).address;
  const ok = a(base().address);
  assert.equal(ok.tag, "推定・付近");
  assert.equal(ok.muted, false);
  assert.deepEqual(ok.kv, [["推定の方式", "推定です"], ["代表点との距離", "約41.5m"]]);
  const na = a({ provider: "a", synthetic: false, status: "not_available", result: null, reason: "out_of_coverage", notice: "このデータはまだ利用できません。" });
  assert.equal(na.title, "住所の情報を利用できません");
  assert.equal(na.chip, "na");
  assert.deepEqual(na.notes, ["この地点は住所データの範囲外です。", "このデータはまだ利用できません。"]);
  const u = a({ provider: "a", synthetic: false, status: "unknown", result: null, reason: "municipality_boundary_ambiguous",
                candidates: [{ prefecture: "東京都", municipality: "狛江市" }, { prefecture: "神奈川県", municipality: "川崎市多摩区" }] });
  assert.match(u.title, /市区町村の境界付近/);
  assert.equal(u.chip, "hold");
  assert.equal(u.tag, null);
  assert.deepEqual(u.candidates, ["候補：東京都狛江市", "候補：神奈川県川崎市多摩区"]);
  const e = a({ provider: "a", synthetic: false, status: "error", error: { code: "provider_failed", message: "情報の取得処理に失敗しました。" },
                notice: "情報を取得できませんでした。安全・危険のどちらも示しません。" });
  assert.equal(e.chip, "err");
  assert.equal(e.title, "住所を取得できませんでした");
  assert.deepEqual(e.notes, ["情報の取得処理に失敗しました。", "情報を取得できませんでした。安全・危険のどちらも示しません。"]);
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

test("no_match: every searched source is a row named from the section's sources; counted as 区域外", () => {
  const flood = { provider: "f", synthetic: false, status: "no_match", results: [], searched_sources: ["s1", "s2"],
                  sources: [{ ...src(1), service_region_relation: "inside", zones: [], boundary_contacts: [], unknowns: [] },
                            { ...src(2), service_region_relation: "inside", zones: [], boundary_contacts: [], unknowns: [] }] };
  const v = hz(base({ hazards: { ...base().hazards, flood } }), "flood");
  assert.deepEqual(v.chips, [{ state: "out", label: "区域外", count: 2 }]);
  assert.deepEqual(v.rows.map((r) => [r.name, r.plain, r.states]), [["機関1", "検索した区域に含まれませんでした", []],
                                                                       ["機関2", "検索した区域に含まれませんでした", []]]);
  // the sample shape: searched sources given as objects, no sources list -> rows, but no count
  const sample = hz(base({ hazards: { ...base().hazards, flood: { provider: "f", synthetic: true, status: "no_match", results: [],
    searched_sources: [src(3)] } } }), "flood");
  assert.deepEqual(sample.chips, [{ state: "out", label: "区域外", count: null }]);
  assert.equal(sample.rows[0].name, "機関3");
});

test("the same source text of two prefectures is shown once", () => {
  const a = V.screenView(base({ address: { provider: "a", synthetic: false, status: "unknown", result: null,
    reason: "municipality_boundary_ambiguous", candidates: [], sources: [src(9), src(9)] } })).address;
  assert.equal(a.source, "機関9 データ9 （2025）");
});

// ---- Phase UI-2: the state rules (instruction section 5) -------------------------------------------------
const S = (id, over = {}) => ({ ...src(id), service_region_relation: "inside", zones: [], boundary_contacts: [], unknowns: [], ...over });
const sec = (over) => ({ provider: "f", synthetic: false, results: null, ...over });
const flood = (over) => hz(base({ hazards: { ...base().hazards, flood: sec(over) } }), "flood");

test("hazard-level state: every row of the table", () => {
  const st = (s) => V.hazardState(s);
  assert.equal(st({ status: "available" }), "in");
  assert.equal(st({ status: "unknown", reasons: ["zone_boundary_contact"] }), "edge");
  assert.equal(st({ status: "unknown", reasons: ["service_region_boundary"] }), "edge");
  assert.equal(st({ status: "unknown", reasons: ["zone_boundary_contact", "service_region_boundary"] }), "edge");
  assert.equal(st({ status: "unknown", reasons: ["pending_geometry_zone", "zone_boundary_contact"] }), "hold");
  assert.equal(st({ status: "unknown", reasons: [] }), "hold");                       // no reason
  assert.equal(st({ status: "unknown" }), "hold");
  assert.equal(st({ status: "unknown", reasons: ["zone_boundary_contact", "something_new"] }), "hold");   // an unknown reason
  assert.equal(st({ status: "unknown", reason: "invalid_geometry_in_source" }), "hold");
  assert.equal(st({ status: "no_match" }), "out");
  assert.equal(st({ status: "not_available" }), "na");
  assert.equal(st({ status: "error" }), "err");
  assert.equal(st({ status: "weird" }), "err");                                       // a malformed answer
  assert.equal(st(null), "err");
  assert.equal(st("x"), "err");
});

test("source-level state: every row of the table", () => {
  const searched = new Set(["s1"]);
  const ss = (over) => V.sourceStates(S(1, over), searched);
  assert.deepEqual(ss({ zones: [{}] }), ["in"]);
  assert.deepEqual(ss({ boundary_contacts: [{}] }), ["edge"]);
  assert.deepEqual(ss({ service_region_relation: "boundary" }), ["edge"]);
  assert.deepEqual(ss({ unknowns: [{}] }), ["hold"]);
  assert.deepEqual(ss({ unknowns: [{}], boundary_contacts: [{}] }), ["hold"]);        // edge only with no unknowns
  assert.deepEqual(ss({ unknowns: [{}], service_region_relation: "boundary" }), ["hold"]);
  assert.deepEqual(ss({ zones: [{}], unknowns: [{}] }), ["in", "hold"]);              // both: counted in both
  assert.deepEqual(ss({}), ["out"]);                                                  // searched, nothing else
  assert.deepEqual(V.sourceStates(S(2), searched), []);                               // not searched: no state
});

test("counts are numbers of sources (never zones), in the order in -> edge -> hold -> out", () => {
  const v = flood({ status: "available", searched_sources: ["s1", "s2", "s3"],
    results: [{ source: src(1), original_class: { label: "a" } }, { source: src(2), original_class: { label: "b" } },
              { source: src(2), original_class: { label: "c" } }],
    sources: [S(1, { zones: [{}] }), S(2, { zones: [{}, {}], unknowns: [{}, {}, {}, {}] }), S(3)] });
  assert.deepEqual(v.chips.map((c) => [c.label, c.count]), [["区域内", 2], ["判定保留", 1], ["区域外", 1]]);
  assert.equal(v.multi, true);
  assert.deepEqual(v.rows.map((r) => r.states), [["in"], ["in", "hold"], ["out"]]);  // small chips: several states
  assert.match(v.rows[1].reason, /判定保留の区域が4件あります。/);
  // one source with a zone and pending zones -> 区域内 1 / 判定保留 1
  const one = flood({ status: "available", searched_sources: ["s1"], results: [{ source: src(1), original_class: { label: "a" } }],
    sources: [S(1, { zones: [{}, {}], unknowns: [{}, {}, {}] })] });
  assert.deepEqual(one.chips.map((c) => [c.label, c.count]), [["区域内", 1], ["判定保留", 1]]);
});

test("one state on a card: no small chips on the rows", () => {
  const v = flood({ status: "available", searched_sources: ["s1", "s2"],
    results: [{ source: src(1), original_class: { label: "a" } }, { source: src(2), original_class: { label: "b" } }],
    sources: [S(1, { zones: [{}] }), S(2, { zones: [{}] })] });
  assert.deepEqual(v.chips.map((c) => [c.label, c.count]), [["区域内", 2]]);
  assert.equal(v.multi, false);
  assert.deepEqual(v.rows.map((r) => r.states), [[], []]);
});

test("unknown: boundary-only reasons -> 境界付近 counts; pending -> 判定保留; reasons not on a row are on the card", () => {
  const edge = flood({ status: "unknown", reasons: ["zone_boundary_contact", "service_region_boundary"], searched_sources: ["s1"],
    sources: [S(1, { boundary_contacts: [{}], service_region_relation: "boundary" })] });
  assert.equal(edge.state, "edge");
  assert.deepEqual(edge.chips.map((c) => [c.label, c.count]), [["境界付近", 1]]);
  assert.deepEqual(edge.reasons, []);                            // both explained on the row
  assert.match(edge.rows[0].reason, /境界線上の区域が1件あります。想定区域の境界線上にあります/);
  const hold = flood({ status: "unknown", reasons: ["pending_geometry_zone", "service_region_boundary"], searched_sources: ["s1", "s2"],
    sources: [S(1, { service_region_relation: "boundary" }), S(2, { unknowns: Array(9).fill({}), service_region_relation: "boundary" })] });
  assert.equal(hold.state, "hold");
  assert.deepEqual(hold.chips.map((c) => [c.label, c.count]), [["境界付近", 1], ["判定保留", 1]]);
  assert.match(hold.rows[1].reason, /判定保留の区域が9件あります。.*対象地域の境界付近/);
  // a region boundary no source shows (SR-8): the API's state stays on the header, its reason on the card
  const sr8 = flood({ status: "unknown", reasons: ["service_region_boundary"], searched_sources: ["s1"], sources: [S(1)] });
  assert.deepEqual(sr8.chips.map((c) => [c.label, c.count]), [["境界付近", null], ["区域外", 1]]);
  assert.deepEqual(sr8.reasons.map((r) => r.text), ["登録データの対象地域の境界付近です（隣接する地域を検索していない可能性があります）。"]);
});

test("no sources list: no counts, a single hazard chip", () => {
  for (const [over, label] of [[{ status: "unknown", reasons: ["zone_boundary_contact"] }, "境界付近"],
                               [{ status: "unknown", reasons: ["pending_geometry_zone"] }, "判定保留"],
                               [{ status: "available", results: [{ source: src(1), original_class: { label: "a" } }] }, "区域内"],
                               [{ status: "not_available" }, "利用できません"],
                               [{ status: "error", error: { code: "timeout", message: "m" } }, "取得失敗"]]) {
    assert.deepEqual(flood(over).chips, [{ state: V.hazardState(sec(over)), label, count: null }], label);
  }
  const bad = hz(base({ hazards: { ...base().hazards, flood: { status: "weird" } } }), "flood");
  assert.deepEqual(bad.chips.map((c) => c.label), ["取得失敗"]);
  assert.match(bad.reasons[0].text, /形式/);
  assert.equal(V.screenView(base({ hazards: { ...base().hazards, flood: { status: "weird" } } })).sectionErrors, 1);
});

test("results are split by source without changing their order or number; no representative value", () => {
  const results = [["s2", "x2"], ["s1", "x1"], ["s2", "y2"], ["s9", "z9"], ["s1", "y1"]].map(([id, label]) =>
    ({ source: { ...src(Number(id.slice(1))), source_id: id }, original_class: { label } }));
  const v = flood({ status: "available", results, searched_sources: ["s1", "s2"],
    sources: [S(1, { zones: [{}, {}] }), S(2, { zones: [{}, {}] })] });
  assert.deepEqual(v.rows.map((r) => r.zones.map((z) => z.value)), [["x1", "y1"], ["x2", "y2"], ["z9"]]);   // listed sources first
  assert.equal(v.rows.flatMap((r) => r.zones).length, results.length);
  assert.ok(!JSON.stringify(v).match(/最大|代表|最も/));
});

test("notes: the same sentence from several fields once; different sentences all kept", () => {
  assert.deepEqual(V.uniqueNotes([{ text: "A文です。B文です。" }, { text: "B文です。" }, { text: "C文です。" }, { text: "" }, { text: null }])
    .map((n) => n.text), ["A文です。B文です。", "C文です。"]);
  const v = flood({ status: "no_match", results: [], searched_sources: ["s1"], sources: [S(1)],
    notice: "検索したデータの区域に含まれませんでした。安全であることを意味しません。",
    scope_notice: "登録されている浸水想定区域に該当しませんでした。浸水しないことを意味しません。",
    data_use_notice: "公式データの利用条件は確認中です。" });
  assert.equal(v.notes.length, 2);
  assert.ok(!v.notes.some((n) => n.text.includes("利用条件")));   // data use: in the source's citation and the footer
  assert.ok(v.details[0].cite.includes("公式データの利用条件は確認中です。"));
  const doc = base({ hazards: { ...base().hazards, flood: sec({ status: "no_match", results: [], searched_sources: ["s1"], sources: [S(1)],
    data_use_notice: "公式データの利用条件は確認中です。" }), tsunami: sec({ status: "no_match", results: [], searched_sources: ["s1"],
    sources: [S(1)], data_use_notice: "公式データの利用条件は確認中です。" }) } });
  assert.deepEqual(V.screenView(doc).footNotes, ["公式情報の提示です。", "公式データの利用条件は確認中です。"]);
});

// ---- Phase UI-3A: saved places (localStorage only; id, name, lat, lon) ------------------------------------
const P = V.places;
function memStorage(init = {}, { failSet = false, failGet = false } = {}) {
  const m = new Map(Object.entries(init));
  return { getItem: (k) => { if (failGet) throw new Error("SecurityError"); return m.has(k) ? m.get(k) : null; },
           setItem: (k, v) => { if (failSet) { const e = new Error("quota"); e.name = "QuotaExceededError"; throw e; } m.set(k, String(v)); },
           dump: () => m };
}
const ID = (n) => `p-${String(n).padStart(8, "0")}`;

test("places: empty, add, save and load back (versioned, only the four fields)", () => {
  const st = memStorage();
  assert.deepEqual(P.load(st), { places: [], problem: null, broken: false });
  let r = P.add([], "  自宅  ", "35.681236", "139.767125", ID(1));
  assert.deepEqual(r.place, { id: ID(1), name: "自宅", lat: "35.681236", lon: "139.767125" });
  r = P.add(r.places, "実家", "-33.8688197", "151.2093", ID(2));
  assert.equal(P.save(st, r.places), null);
  const doc = JSON.parse(st.dump().get(P.KEY));
  assert.equal(doc.format, "hererisk-places");
  assert.equal(doc.version, 1);
  assert.deepEqual(Object.keys(doc.places[0]).sort(), ["id", "lat", "lon", "name"]);   // no result, no address
  const back = P.load(st);
  assert.equal(back.problem, null);
  assert.deepEqual(back.places, r.places);
});

test("places: rename and remove find a place by its id only", () => {
  const list = [{ id: ID(1), name: "同じ名前", lat: "1", lon: "2" }, { id: ID(2), name: "同じ名前", lat: "3", lon: "4" }];
  const renamed = P.rename(list, ID(2), "職場").places;
  assert.deepEqual(renamed.map((p) => p.name), ["同じ名前", "職場"]);
  assert.deepEqual(renamed[1], { id: ID(2), name: "職場", lat: "3", lon: "4" });
  assert.deepEqual(P.remove(renamed, ID(1)).places.map((p) => p.id), [ID(2)]);
  assert.ok(P.rename(list, ID(9), "x").problem);
});

test("places: names are free text, 1-40 characters; coordinates must follow the API rule", () => {
  assert.equal(P.placeName("<img src=x onerror=alert(1)>"), "<img src=x onerror=alert(1)>");   // text, shown as text
  assert.equal(P.placeName("   "), null);
  assert.equal(P.placeName("a".repeat(41)), null);
  assert.equal(P.placeName("あ".repeat(40)), "あ".repeat(40));
  assert.equal(P.placeName("改\n行"), "改行");
  assert.ok(P.add([], "", "1", "2").problem);
  assert.ok(P.add([], "x", "91", "2").problem);
  assert.ok(P.add([], "x", "35.1234567890123456", "2").problem);
  const full = Array.from({ length: P.MAX }, (_, i) => ({ id: ID(i), name: `n${i}`, lat: "1", lon: "1" }));
  assert.equal(P.add(full, "x", "1", "1").problem, P.MSG.full);
});

test("places: broken or foreign data is reported, never shown as places", () => {
  for (const raw of ["{not json", "[]", "null", JSON.stringify({ format: "hererisk-places", version: 2, places: [] }),
                     JSON.stringify({ format: "other", version: 1, places: [] }), JSON.stringify({ format: "hererisk-places", version: 1 })]) {
    const r = P.load(memStorage({ [P.KEY]: raw }));
    assert.deepEqual(r.places, [], raw);
    assert.equal(r.broken, true, raw);
    assert.equal(r.problem, P.MSG.unreadable);
  }
  const mixed = JSON.stringify({ format: "hererisk-places", version: 1, places: [
    { id: ID(1), name: "ok", lat: "35.1", lon: "139.2", result: { flood: "区域内" } },   // an extra field is dropped
    { id: ID(1), name: "dup", lat: "1", lon: "1" }, { id: "x", name: "short id", lat: "1", lon: "1" },
    { id: ID(3), name: "", lat: "1", lon: "1" }, { id: ID(4), name: "bad", lat: 35.1, lon: "1" }, "junk"] });
  const r = P.load(memStorage({ [P.KEY]: mixed }));
  assert.deepEqual(r.places, [{ id: ID(1), name: "ok", lat: "35.1", lon: "139.2" }]);
  assert.equal(r.problem, P.MSG.partly);
  assert.equal(r.broken, false);
});

test("places: storage unavailable or full -> a clear message, nothing claimed as saved", () => {
  assert.equal(P.load(null).problem, P.MSG.unavailable);
  assert.equal(P.load(memStorage({}, { failGet: true })).problem, P.MSG.unavailable);
  assert.equal(P.save(memStorage({}, { failSet: true }), [{ id: ID(1), name: "x", lat: "1", lon: "1" }]), P.MSG.save_failed);
  assert.equal(P.save(null, []), P.MSG.unavailable);
});

// ---- Phase UI-3B: a tapped map position -> the coordinate text sent (and shown) ---------------------------
test("map: 6 fraction digits, exactly the text shown and sent; longitude wrapped; API rule kept", () => {
  assert.deepEqual(V.mapCoordinate(35.68123612345678, 139.76712598765432), { lat: "35.681236", lon: "139.767126" });
  assert.deepEqual(V.mapCoordinate(35.5, 139.25), { lat: "35.5", lon: "139.25" });          // no padding zeros
  assert.deepEqual(V.mapCoordinate(35, 499.5), { lat: "35", lon: "139.5" });                 // panned around the world
  assert.deepEqual(V.mapCoordinate(-0.0000001, -0.0000004), { lat: "0", lon: "0" });         // no "-0"
  assert.deepEqual(V.mapCoordinate(91, 180), { lat: "90", lon: "180" });
  assert.equal(V.mapCoordinate(NaN, 1), null);
  assert.equal(V.mapCoordinate("35", 139), null);
  for (const [a, b] of [[35.1, 139.1], [-33.86881, 151.20929], [26.2123456789, 127.6798765], [45.5, -179.9999999]]) {
    const c = V.mapCoordinate(a, b);
    assert.ok(V.validCoordinateText(c.lat, c.lon), `${a},${b}`);
  }
});

// ---- Phase UI-3C: the buttons of 「公式の想定区域との関係」 and the synthetic zones ----
const navOf = (sec) => hz(base({ hazards: { ...base().hazards, flood: sec } }), "flood");
const words = (h) => h.nav.items.map((i) => (i.count == null ? i.label : `${i.label} ${i.count}`));
const listed = (n, over) => ({ ...src(n), service_region_relation: "inside", zones: [], boundary_contacts: [], unknowns: [], ...over });
const result = (n) => ({ source: src(n), original_class: { label: "x" } });

test("nav: every status, with and without a reason, and a malformed answer", () => {
  const rows = [
    [{ status: "available", results: [result(1), result(2)] }, "in", ["区域内"], "原典2件"],
    [{ status: "available", results: [result(1), result(1)] }, "in", ["区域内"], "原典1件"],
    [{ status: "available", results: [{ original_class: { label: "x" } }] }, "in", ["区域内"], null],
    [{ status: "available", results: [result(1), result(2)], sources: [listed(1, { zones: [{}] }), listed(2, { zones: [{}] })] }, "in", ["区域内 2"], "原典2件"],
    [{ status: "no_match", results: [], searched_sources: ["s1"] }, "out", ["区域外"], "安全の意味ではありません"],
    [{ status: "unknown", reasons: ["zone_boundary_contact"] }, "edge", ["境界付近"], "区域の境界付近"],
    [{ status: "unknown", reasons: ["pending_geometry_zone"] }, "hold", ["判定保留"], "理由を確認"],
    [{ status: "unknown" }, "hold", ["判定保留"], "理由を確認"],
    [{ status: "not_available", reason: "outside_service_region" }, "na", ["利用不可"], "対象地域の外"],
    [{ status: "not_available", reason: "out_of_coverage" }, "na", ["利用不可"], "住所データの範囲外"],
    [{ status: "not_available" }, "na", ["利用不可"], "詳細を確認"],
    [{ status: "not_available", reason: "something_else" }, "na", ["利用不可"], "詳細を確認"],
    [{ status: "error", error: { message: "x" } }, "err", ["取得失敗"], "再取得できます"],
    [{ status: "nonsense" }, "err", ["取得失敗"], "再取得できます"],
    [undefined, "err", ["取得失敗"], "再取得できます"],
  ];
  for (const [sec, state, label, note] of rows) {
    const h = navOf(sec);
    assert.deepEqual([h.nav.state, words(h), h.nav.note], [state, label, note], JSON.stringify(sec));
  }
});

test("nav: several states are all shown with their counts, no help line", () => {
  const h = navOf({ status: "available", results: [result(1)], searched_sources: ["s1", "s2"],
                    sources: [listed(1, { zones: [{}] }), listed(2, { unknowns: [{}] })] });
  assert.deepEqual([h.nav.state, words(h), h.nav.note], ["in", ["区域内 1", "判定保留 1"], null]);
});

test("nav: the same states and counts as the card's chips", () => {
  for (const sec of [
    { status: "available", results: [result(1)], searched_sources: ["s1", "s2"], sources: [listed(1, { zones: [{}], unknowns: [{}] }), listed(2)] },
    { status: "unknown", reasons: ["service_region_boundary"], searched_sources: ["s1"], sources: [listed(1)] },
    { status: "no_match", results: [], searched_sources: ["s1"], sources: [listed(1)] },
    { status: "not_available" }, { status: "error" }, undefined]) {
    const h = navOf(sec);
    assert.deepEqual(h.nav.items.map((i) => [i.state, i.count]), h.chips.map((c) => [c.state, c.count]));
    for (const [i, c] of h.chips.entries()) assert.equal(h.nav.items[i].label, c.state === "na" ? "利用不可" : c.label);
  }
});

test("synthetic zones: only for a sample answer, every feature says so, one entry per source", () => {
  for (const mode of ["local", "production", undefined, null]) assert.deepEqual(M.syntheticZones(mode, 35.6, 139.7), []);
  const zones = M.syntheticZones("sample", 35.6, 139.7);
  assert.deepEqual(zones.map((z) => [z.hazard, z.order]), [["flood", 0], ["flood", 1], ["tsunami", 0], ["storm_surge", 0], ["landslide", 0]]);
  for (const f of zones.flatMap((z) => z.data.features)) {
    assert.equal(f.properties.synthetic, true);
    const ring = f.geometry.coordinates[0];
    assert.deepEqual(ring[0], ring.at(-1));
    for (const [lon, lat] of ring) assert.ok(Math.abs(lon - 139.7) < 0.01 && Math.abs(lat - 35.6) < 0.01);
  }
});

// ---- Phase UI-4A: the classes on the buttons, the words about the chosen point, the kept height ----
const zoneOf = (n, original_class) => ({ source: src(n), original_class });
const linesOf = (h) => [h.nav.lines.map((l) => `${l.name} ${l.value}`), h.nav.more];
const available = (results, sources) => navOf({ status: "available", results, sources, searched_sources: sources.map((s) => s.source_id) });

test("nav lines: one per source in the source's own words, in the order of the card; no maximum, no range", () => {
  const h = available([zoneOf(1, { label: "3.0m以上5.0m未満" }), zoneOf(2, { label: "0.5m未満" })], [listed(1, { zones: [{}] }), listed(2, { zones: [{}] })]);
  assert.deepEqual(linesOf(h), [["機関1 3.0m以上5.0m未満", "機関2 0.5m未満"], 0]);
  assert.deepEqual(h.nav.lines.map((l) => l.value), h.rows.flatMap((r) => r.zones.map((z) => z.value)));
});

test("nav lines: a pending source gives none; the states stay", () => {
  const h = available([zoneOf(1, { label: "x" })], [listed(1, { zones: [{}] }), listed(2, { unknowns: [{}] })]);
  assert.deepEqual(linesOf(h), [["機関1 x"], 0]);
  assert.deepEqual(words(h), ["区域内 1", "判定保留 1"]);
});

test("nav lines: the third and later ones are counted; every zone of one source has its own", () => {
  const three = available([1, 2, 3].map((n) => zoneOf(n, { label: `c${n}` })), [1, 2, 3].map((n) => listed(n, { zones: [{}] })));
  assert.deepEqual(linesOf(three), [["機関1 c1", "機関2 c2", "機関3 c3"], 1]);
  const one = available([zoneOf(1, { label: "a" }), zoneOf(1, { label: "b" })], [listed(1, { zones: [{}, {}] })]);
  assert.deepEqual(linesOf(one), [["機関1 a", "機関1 b"], 0]);
});

test("nav lines: only a code is told as the code", () => {
  assert.deepEqual(linesOf(available([zoneOf(1, { code: 3 })], [listed(1, { zones: [{}] })])), [["機関1 コード 3"], 0]);
});

test("nav lines: none outside, pending, not available or failed", () => {
  for (const sec of [{ status: "no_match", results: [], searched_sources: ["s1"], sources: [listed(1)] }, { status: "unknown", reasons: ["zone_boundary_contact"], sources: [listed(1, { boundary_contacts: [{}] })] },
    { status: "not_available" }, { status: "error" }, undefined]) {
    const h = navOf(sec);
    assert.deepEqual([h.nav.lines, h.nav.more], [[], 0], JSON.stringify(sec));
  }
});

test("relative position: eight directions, 10 m below 1 km, 0.1 km from there", () => {
  const at = (north, east) => ({ lat: String(35 + north / 111195), lon: String(139 + east / (111195 * Math.cos(35 * Math.PI / 180))) });
  const from = { lat: "35", lon: "139" }, tail = "・まだ現在地の結果ではありません";
  for (const [n, e, d] of [[300, 0, "北"], [300, 300, "北東"], [0, 300, "東"], [-300, 300, "南東"], [-300, 0, "南"], [-300, -300, "南西"], [0, -300, "西"], [300, -300, "北西"]]) {
    assert.equal(V.relativeText(from, at(n, e)), `現在地から${d}へ約${n && e ? 420 : 300}m${tail}`);
  }
  assert.equal(V.relativeText(from, at(994, 0)), `現在地から北へ約990m${tail}`);
  assert.equal(V.relativeText(from, at(997, 0)), `現在地から北へ約1.0km${tail}`);
  assert.equal(V.relativeText(from, at(0, 12340)), `現在地から東へ約12.3km${tail}`);
  assert.equal(V.relativeText(from, from), `現在地とほぼ同じ位置${tail}`);
  assert.equal(V.relativeText({ lat: "0", lon: "179.999" }, { lat: "0", lon: "-179.999" }), `現在地から東へ約220m${tail}`);
});

test("the kept height: only s / m / l; anything else or no storage is m, without an error", () => {
  const H = V.mapHeight, box = memStorage();
  for (const h of ["s", "m", "l"]) { H.save(box, h); assert.equal(H.load(box), h); }
  assert.deepEqual(["s", "m", "l"].map(H.next), ["m", "l", "s"]);
  for (const bad of ["full", "", "S", "{}"]) { box.setItem(H.KEY, bad); assert.equal(H.load(box), "m"); }
  for (const none of [null, undefined, memStorage({}, { failGet: true, failSet: true })]) { H.save(none, "l"); assert.equal(H.load(none), "m"); }
});

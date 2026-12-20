/*
 * HereRisk UI: the official zones of the surroundings map (Phase MAP-1C). No DOM and no Leaflet here: which data
 * sets are asked, when, what an answer means in words, and how a source's classes are coloured. map.js draws.
 *
 * GET /api/v1/map/features (same origin; docs/api/map-features-api-v0.1.md), one data set per request, only while
 * the map is open and only for a real answer. The zones are for display: never the result of the point.
 * - an answer that is not for the present request is dropped (a newer view aborts the older request)
 * - an answer is kept while the view stays inside its box at the same zoom (folding, full screen: not asked again)
 * - from the moment the view leaves that box, the old zones are told to be those of an earlier view
 * - above a limit or after a failure nothing is kept: old zones never stand for the present view
 * - nothing is logged or stored
 */
(function (root) {
  "use strict";

  const PATH = "/api/v1/map/features";
  const SCHEMA = "map-features-v0.1";
  // the data sets of this check (Tokyo); later phases get this list from the server. Each is asked, told, shown and
  // hidden on its own (known by its id, never by its name). The order is the order of drawing, the last on top: fixed,
  // and no ranking of the sources (DP-11)
  const SOURCES = [
    { hazard: "flood", dataset: "local-a31a-2025-13", name: "東京都管理河川" },
    { hazard: "flood", dataset: "local-a31a-2025-83", name: "国土交通省 関東地方整備局管理河川" },
  ];
  const MIN_ZOOM = 14, MAX_PX = 2048;       // the API's own limits (a larger request would only be refused)
  const MARGIN = 0.1;                       // asked beyond each edge of the view: the cut edges stay out of sight
  const PREFECTURES = ("北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 " +
    "福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 " +
    "香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県").split(" ");

  // ---- display settings per classification scheme. One hue, light to dark in the order of the source's classes:
  // which class a zone has, not how dangerous a place is
  const FILLS = { "ksj-a31a-water-depth-rank": { 1: "#D3EBF7", 2: "#8FC8EA", 3: "#55A3D6", 4: "#2E7AB5", 5: "#1F5C96", 6: "#14386B" } };
  const NO_CLASS = { code: null, fill: "#B9BBBE", label: "区分を確認できない区域" };

  /* the classes of an answer's data set, in the source's order, then NO_CLASS */
  function classesOf(dataset) {
    const c = (dataset && dataset.classification) || {};
    const fills = FILLS[c.scheme_id] || {};
    return [...(c.classes || []).map((k) => ({ code: String(k.code), label: String(k.label), fill: fills[k.code] || NO_CLASS.fill })), NO_CLASS];
  }
  /* -> the index in classesOf(dataset) of one feature's class (the last one: none that is known) */
  function classIndex(dataset, feature) {
    const classes = classesOf(dataset);
    const v = feature.properties.source_attributes[((dataset || {}).classification || {}).attribute];
    const i = classes.findIndex((k) => k.code !== null && k.code === String(v));
    return i < 0 ? classes.length - 1 : i;
  }

  // ---- the request of a view
  /* view {west, south, east, north, width, height, zoom} (degrees, pixels) -> {box, zoom}; {tooWide} when the API
   * could only refuse it */
  function request(view) {
    if (view.zoom < MIN_ZOOM || Math.max(view.width, view.height) > MAX_PX - 8) return { tooWide: true };
    const grow = (px) => Math.min(MARGIN, ((MAX_PX - 8) / px - 1) / 2);
    const dx = (view.east - view.west) * grow(view.width), dy = (view.north - view.south) * grow(view.height);
    const r = (v) => Number(v.toFixed(6));
    return { zoom: view.zoom, box: [r(view.west - dx), r(view.south - dy), r(view.east + dx), r(view.north + dy)] };
  }
  const address = (source, req) => `${PATH}?dataset=${source.dataset}&bbox=${req.box.join(",")}&zoom=${req.zoom}`;
  const EDGE = 2e-6;                        // the box is rounded to 6 digits
  const covers = (req, view) => !!req && !req.tooWide && req.zoom === view.zoom && req.box[0] <= view.west + EDGE &&
    req.box[1] <= view.south + EDGE && req.box[2] >= view.east - EDGE && req.box[3] >= view.north - EDGE;

  /* an HTTP answer -> {kind, data}. Anything that does not hold together is a failure, never "no zone" */
  const GOOD = ["available", "empty", "unknown", "not_prepared"];
  function read(status, doc) {
    const code = doc && doc.error && doc.error.code;
    if (status !== 200 || !doc) {
      return { kind: code === "limit_exceeded" || code === "view_too_large" ? "too_wide" : code === "ui_map_not_configured" ? "not_configured"
        : code === "busy" ? "busy" : "failed" };
    }
    const whole = doc.schema_version === SCHEMA && GOOD.includes(doc.status) && doc.dataset && doc.coverage &&
      (doc.status === "not_prepared" ? doc.features === null
        : Array.isArray(doc.features) && doc.counts && doc.counts.features === doc.features.length);
    return whole ? { kind: doc.status, data: doc } : { kind: "failed" };
  }

  /* what one source's state is, in words -> {kind, lines, retry} */
  function describe(entry) {
    const r = entry.result;
    if (entry.loading || entry.outside) return { kind: "loading", lines: [r && r.data ? "区域を取得しています…（地図の区域は、まだ前の表示範囲のものです）" : "区域を取得しています…"], retry: false };
    if (!r) return null;
    const c = r.data && r.data.counts;
    const area = r.data ? r.data.coverage.service_prefectures.map((p) => PREFECTURES[Number(p) - 1] || `都道府県コード${p}`).join("・") : "";
    const pending = [];
    if (c && c.pending > c.pending_without_outline) pending.push(`判定保留${c.pending - c.pending_without_outline}件は、元データの形状に問題があるため輪郭線だけを表示しています。`);
    if (c && c.pending_without_outline) pending.push(`地図に表示できない判定保留が${c.pending_without_outline}件あります。この範囲全体が区域に含まれる可能性もあります。`);
    const beyond = r.data && r.data.coverage.view !== "inside" && r.kind !== "not_prepared"
      ? [`表示範囲に対象地域（${area}）の外が含まれます。対象地域の外は区域データが未整備です。`] : [];
    switch (r.kind) {
      case "available": return { kind: r.kind, lines: [`区域を${c.areas}件表示しています。`, ...pending, ...beyond], retry: false };
      case "empty": return { kind: r.kind, lines: ["この範囲に該当する区域はありません。安全を意味するものではありません。"], retry: false };
      case "unknown": return { kind: r.kind, lines: ["この範囲に区域がないとは言えません。", ...pending, ...beyond], retry: false };
      case "not_prepared": return { kind: r.kind, lines: [`この範囲は区域データが未整備です（対象地域は${area}）。区域がないという意味ではありません。`], retry: false };
      case "too_wide": return { kind: r.kind, lines: ["表示範囲が広すぎます。地図を拡大してください。区域は表示していません。"], retry: false };
      case "busy": return { kind: r.kind, lines: ["混み合っているため、区域を取得できませんでした。区域は表示していません。"], retry: true };
      case "not_configured": return { kind: r.kind, lines: [], retry: false };
      default: return { kind: "failed", lines: ["区域を取得できませんでした。区域は表示していません。"], retry: true };
    }
  }

  /* The state of every source. update(view, isOn): the present view, or null while nothing is to be shown; a source
   * that is not shown is not asked, and keeps its last answer.
   * onChange(entry) after each change of an entry {source, loading, result, request}. */
  function createLoader(sources, fetcher, onChange) {
    const entries = sources.map((source) => ({ source, loading: false, outside: false, result: null, request: null, pending: null, abort: null }));
    const stop = (e) => { if (e.abort) e.abort.abort(); e.abort = null; e.pending = null; e.loading = false; };
    const set = (e, result, request) => { e.outside = false; e.result = result; e.request = request; onChange(e); };

    async function load(e, req) {
      stop(e);
      const abort = e.abort = new AbortController();
      e.pending = req;
      e.loading = true;
      onChange(e);
      let result;
      try {
        const resp = await fetcher(address(e.source, req), { signal: abort.signal, cache: "no-store", credentials: "same-origin" });
        result = read(resp.status, await resp.json().catch((err) => { if (abort.signal.aborted) throw err; return null; }));
      } catch (_) {
        result = { kind: "failed" };
      }
      if (e.abort !== abort) return;                       // a newer request, or stopped: this answer is not used
      stop(e);
      set(e, result, result.data ? req : null);
    }

    function update(view, isOn) {
      for (const e of entries) {
        if (!view || !isOn(e.source)) {
          if (e.loading) { stop(e); onChange(e); }
        } else if (covers(e.request, view)) {
          if (e.loading || e.outside) { stop(e); e.outside = false; onChange(e); }
        } else if (!(e.loading && covers(e.pending, view))) {
          const req = request(view);
          if (req.tooWide) { stop(e); set(e, { kind: "too_wide" }, null); } else load(e, req);
        }
      }
    }
    /* while the map moves (nothing is asked yet): do the zones on it still belong to what is seen? */
    function moved(view) {
      for (const e of entries) {
        const outside = !!e.request && !covers(e.request, view);
        if (outside !== e.outside) { e.outside = outside; onChange(e); }
      }
    }
    function clear() { for (const e of entries) { stop(e); set(e, null, null); } }
    return { entries, update, moved, clear };
  }

  const get = (u, options) => root.fetch(u, options);
  const api = { get, SOURCES, PATH, classesOf, classIndex, request, address, covers, read, describe, createLoader };
  if (typeof module !== "undefined" && module.exports) module.exports = api;       // node --test
  else root.HereRiskZones = api;
})(typeof window !== "undefined" ? window : globalThis);

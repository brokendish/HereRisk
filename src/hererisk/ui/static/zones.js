/*
 * HereRisk UI: the official zones of the surroundings map (Phase MAP-1C, MAP-1D). No DOM and no Leaflet here: which data
 * sets are asked, when, what an answer means in words, and how a source's classes are coloured. map.js draws.
 *
 * GET /api/v1/map/datasets (which data sets there are for the view; no list is kept here, also not for a failure) and
 * /api/v1/map/features (same origin; docs/api/map-features-api-v0.1.md), one data set per request, at most two
 * requests at once, only while the map is open and only for a real answer. The zones are for display: never the result of the point.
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
  const LIST_PATH = "/api/v1/map/datasets";
  const LIST_SCHEMA = "map-datasets-v0.1";
  const LABELS = { flood: "洪水", tsunami: "津波" };          // the hazards whose official zones this page shows
  const MAX_AT_ONCE = 2;                    // requests of this page under way: what the API reads side by side
  const MIN_ZOOM = 14, MAX_PX = 2048;       // the API's own limits (a larger request would only be refused)
  const MARGIN = 0.1;                       // asked beyond each edge of the view: the cut edges stay out of sight
  const PREFECTURES = ("北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 " +
    "福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 " +
    "香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県").split(" ");

  // ---- display settings per classification scheme. One hue, light to dark in the order of the source's classes:
  // which class a zone has, not how dangerous a place is
  const FILLS = { "ksj-a31a-water-depth-rank": { 1: "#D3EBF7", 2: "#8FC8EA", 3: "#55A3D6", 4: "#2E7AB5", 5: "#1F5C96", 6: "#14386B" } };
  // a source whose classes are its own wording (tsunami, A40_003): the wording is never read as a number; the place in
  // this ramp comes from the server's display_order, a person's check. Without one: grey, with the wording
  const RAMP = ["#DCE3F8", "#BFCBF0", "#9FB0E6", "#7E93DA", "#6077CB", "#465DB6", "#31459A", "#1F2D72"];
  const UNORDERED = "（表示順を確認していない区分）";
  const NO_CLASS = { code: null, fill: "#B9BBBE", label: "区分を確認できない区域" };

  /* the colour of place `order` of 1..most: the ramp divided evenly */
  function rampColour(order, most) {
    const at = most > 1 ? (order - 1) / (most - 1) * (RAMP.length - 1) : 0, i = Math.min(Math.floor(at), RAMP.length - 2);
    const part = (hex, k) => parseInt(hex.slice(1 + 2 * k, 3 + 2 * k), 16);
    return "#" + [0, 1, 2].map((k) => Math.round(part(RAMP[i], k) + (part(RAMP[i + 1], k) - part(RAMP[i], k)) * (at - i)).toString(16).padStart(2, "0")).join("").toUpperCase();
  }
  /* the classes of an answer's data set {code, label, fill}, in the source's or the server's order, then NO_CLASS */
  function classesOf(dataset) {
    const c = (dataset && dataset.classification) || {};
    const fills = FILLS[c.scheme_id] || {}, ordered = (k) => Number.isInteger(k.display_order) && k.display_order > 0;
    const most = Math.max(0, ...(c.labels || []).filter(ordered).map((k) => k.display_order));
    return [...(c.classes || []).map((k) => ({ code: String(k.code), label: String(k.label), fill: fills[k.code] || NO_CLASS.fill })),
      ...(c.labels || []).map((k) => ({ code: String(k.label), label: ordered(k) ? String(k.label) : `${k.label}${UNORDERED}`,
        fill: ordered(k) ? rampColour(k.display_order, most) : NO_CLASS.fill })), NO_CLASS];
  }
  /* -> {classes, indexOf(feature)}: the place of a feature's class in classes, by the very same text (the last one:
   * none that is known) */
  function classifier(dataset) {
    const classes = classesOf(dataset), attribute = ((dataset || {}).classification || {}).attribute;
    const places = new Map(classes.filter((k) => k.code !== null).map((k, i) => [k.code, i]));
    return { classes, indexOf(feature) { const i = places.get(String(feature.properties.source_attributes[attribute])); return i === undefined ? classes.length - 1 : i; } };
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
  const listAddress = (hazard, req) => `${LIST_PATH}?hazard=${hazard}&bbox=${req.box.join(",")}`;
  const covers = (req, view) => holds(req, view) && req.zoom === view.zoom;
  const holds = (req, view) => !!req && !req.tooWide && req.box[0] <= view.west + EDGE &&
    req.box[1] <= view.south + EDGE && req.box[2] >= view.east - EDGE && req.box[3] >= view.north - EDGE;

  /* an HTTP answer -> {kind, data}. Anything that does not hold together is a failure, never "no zone" */
  const GOOD = ["available", "empty", "unknown", "not_prepared"];
  function read(status, doc) {
    const code = doc && doc.error && doc.error.code;
    if (status !== 200 || !doc) {
      return { kind: code === "limit_exceeded" || code === "view_too_large" ? "too_wide" : code === "ui_map_not_configured" ? "not_configured"
        : code === "busy" ? "busy" : code === "dataset_unavailable" ? "unavailable" : code === "dataset_not_found" ? "gone" : "failed" };
    }
    const whole = doc.schema_version === SCHEMA && GOOD.includes(doc.status) && doc.dataset && doc.coverage &&
      (doc.status === "not_prepared" ? doc.features === null
        : Array.isArray(doc.features) && doc.counts && doc.counts.features === doc.features.length);
    return whole ? { kind: doc.status, data: doc } : { kind: "failed" };
  }

  /* the same for the list. A state of use that is not known is not "usable" (createLoader) */
  const ID = /^[a-z0-9][a-z0-9-]{2,63}$/;
  const sourceOf = (info) => ({ hazard: info.dataset.hazard, dataset: info.dataset.dataset_id, organization: String(info.dataset.organization),
    title: String(info.dataset.title), name: `${info.dataset.organization} ${info.dataset.title}` });
  function readList(status, doc, hazard) {
    const code = doc && doc.error && doc.error.code;
    if (status !== 200 || !doc) {
      return { kind: code === "view_too_large" ? "too_wide" : code === "ui_map_not_configured" ? "not_configured" : code === "busy" ? "busy"
        : code === "region_undetermined" ? "region" : "failed" };
    }
    const whole = doc.schema_version === LIST_SCHEMA && doc.hazard === hazard && doc.region && Array.isArray(doc.region.prefectures) && Array.isArray(doc.datasets) &&
      doc.datasets.every((i) => i && i.dataset && ID.test(i.dataset.dataset_id) && i.dataset.hazard === hazard && i.usability && typeof i.usability.state === "string") &&
      new Set(doc.datasets.map((i) => i.dataset.dataset_id)).size === doc.datasets.length;
    return whole ? { kind: "listed", data: doc } : { kind: "failed" };
  }

  /* what the list says about the view, in words -> {kind, lines, retry}. Not registered, region not known, not usable
   * and not asked are told apart; none of them is "no zone" */
  function describeList(list, entries) {
    const label = LABELS[list.hazard] || list.hazard, r = list.result, here = entries.filter((e) => e.present);
    if (list.loading || list.outside) return { kind: "loading", lines: here.length ? [] : ["この範囲のデータの一覧を取得しています…"], retry: false };
    if (!r) return null;
    const none = "区域は表示していません。";
    switch (r.kind) {
      case "listed": break;
      case "too_wide": return { kind: r.kind, lines: here.length ? [] : [`表示範囲が広すぎます。地図を拡大してください。${none}`], retry: false };
      case "not_configured": return { kind: r.kind, lines: [], retry: false };
      case "region": return { kind: r.kind, lines: [`この範囲の地域を判定できませんでした。${none}`], retry: true };
      case "busy": return { kind: r.kind, lines: [`混み合っているため、データの一覧を取得できませんでした。${none}`], retry: true };
      default: return { kind: "failed", lines: [`データの一覧を取得できませんでした。${none}`], retry: true };
    }
    const g = r.data.region, lines = [], no = "区域がないという意味ではありません。";
    const bare = g.prefectures.filter((p) => p.registration !== "registered").map((p) => String(p.prefecture_name));
    if (here.length && here.every((e) => e.unusable)) lines.push(`この範囲に登録されている${label}のデータは、すべて現在利用できません。${no}`);
    if (bare.length) lines.push(`${bare.join("・")}の${label}の区域データは登録されていません。${no}`);
    if (g.unidentified_area && !here.length) {
      lines.push(`この範囲${g.prefectures.length ? "の一部" : ""}は都道府県を確認できません（海${g.admin_coverage === "national" ? "など" : "、または未登録の地域"}）。${no}`);
    }
    const away = entries.filter((e) => !e.present).length;
    if (away) lines.push(`この範囲の対象外のデータ：${away}件（表示の設定は保持しています）`);
    return { kind: here.length && !here.every((e) => e.unusable) ? "listed" : "nothing", lines, retry: false };
  }

  /* no zone of a data set here: the server's words where it has some (what the source does not say; what HereRisk found
   * in the registered data, told as HereRisk's own check) */
  function noZone(dataset) {
    const note = dataset.holdings_note;
    return [dataset.empty_notice || "この範囲に該当する区域はありません。安全を意味するものではありません。",
      ...(note && note.text ? [`収録状況（HereRiskによる登録データの確認、${note.checked_on}）：${note.text}`] : [])];
  }

  /* zones whose inside is not decided: told for the whole view, since a place without colour may lie in one. `answers`: those
   * on the map. The words of the OWNER (Phase MAP-P-UI); the source is not said to be wrong */
  const PENDING_NOTICE = "この範囲には、区域の内外を確定できない形状が含まれます。色のない場所も「区域外」とは限りません。";
  const pendingNotice = (answers) => (answers.some((d) => d.counts && d.counts.pending > 0) ? PENDING_NOTICE : "");

  /* what one source's state is, in words -> {kind, lines, retry} */
  function describe(entry) {
    const r = entry.result;
    if (entry.loading || entry.outside) return { kind: "loading", lines: [r && r.data ? "区域を取得しています…（地図の区域は、まだ前の表示範囲のものです）" : "区域を取得しています…"], retry: false };
    if (!r) return null;
    const c = r.data && r.data.counts;
    const area = r.data ? r.data.coverage.service_prefectures.map((p) => PREFECTURES[Number(p) - 1] || `都道府県コード${p}`).join("・") : "";
    const pending = [];
    if (c && c.pending > c.pending_without_outline) pending.push(`判定保留${c.pending - c.pending_without_outline}件は、HereRiskの判定規則では区域の内外を確定できないため、線だけを表示しています。`);
    if (c && c.pending_without_outline) pending.push(`地図に表示できない判定保留が${c.pending_without_outline}件あります。この範囲全体が区域に含まれる可能性もあります。`);
    const beyond = r.data && r.data.coverage.view !== "inside" && r.kind !== "not_prepared"
      ? [`表示範囲に対象地域（${area}）の外（海を含む）が含まれます。対象地域の外は区域データが未整備です。`] : [];
    switch (r.kind) {
      case "available": return { kind: r.kind, lines: [`区域を${c.areas}件表示しています。`, ...pending, ...beyond], retry: false };
      case "empty": return { kind: r.kind, lines: noZone(r.data.dataset), retry: false };
      case "unknown": return { kind: r.kind, lines: ["この範囲に区域がないとは言えません。", ...pending, ...beyond], retry: false };
      case "not_prepared": return { kind: r.kind, lines: [`この範囲は区域データが未整備です（対象地域は${area}）。区域がないという意味ではありません。`], retry: false };
      case "too_wide": return { kind: r.kind, lines: ["表示範囲が広すぎます。地図を拡大してください。区域は表示していません。"], retry: false };
      case "busy": return { kind: r.kind, lines: ["混み合っているため、区域を取得できませんでした。区域は表示していません。"], retry: true };
      case "not_configured": return { kind: r.kind, lines: [], retry: false };
      case "unavailable": return { kind: r.kind, lines: ["このデータは現在利用できません。区域は表示していません。区域がないという意味ではありません。"], retry: false };
      default: return { kind: "failed", lines: ["区域を取得できませんでした。区域は表示していません。"], retry: true };
    }
  }

  /* At most `max` requests at once, the rest in order. add(job) -> cancel(): a job that has not started never will.
   * A job returns a promise; one under way ends by its own AbortController. */
  function createGate(max) {
    const waiting = [];
    let running = 0;
    const next = () => {
      while (running < max && waiting.length) {
        running += 1;
        waiting.shift()().finally(() => { running -= 1; next(); });
      }
    };
    return {
      add(job) { waiting.push(job); next(); return () => { const i = waiting.indexOf(job); if (i >= 0) waiting.splice(i, 1); }; },
      counts: () => ({ running, waiting: waiting.length }),
    };
  }

  /* One hazard: which data sets there are for the view (the server's list), and the state of each.
   * update(view, isOn): the present view, or null while nothing is to be shown. The list is asked first, unless the
   * last one was for a box that holds the view; then each usable data set that is on, through the gate. Whatever is
   * not needed any more (the view has changed, switched off, folded) is taken out of the queue or aborted.
   * An entry stays for a data set that is no longer listed (`present: false`): it is outside the view, not deleted.
   * onChange(entry) after each change of an entry {source, info, present, loading, outside, result, request};
   * onList(list) after each change of the list {loading, outside, result, request}. */
  function createLoader(hazard, fetcher, onChange, onList = () => {}, gate = createGate(MAX_AT_ONCE)) {
    const entries = [], list = { hazard, loading: false, outside: false, result: null, request: null, pending: null, abort: null, cancel: null };
    let now = null;                                        // {view, isOn} of the last update
    let refreshed = false;                                 // the list of this box was asked again after a contradiction
    const contradicts = (e, data) => !!e.info.dataset.generation && !!data.dataset.generation && e.info.dataset.generation !== data.dataset.generation;
    const stop = (x) => { if (x.cancel) x.cancel(); if (x.abort) x.abort.abort(); x.cancel = x.abort = x.pending = null; x.loading = false; };
    const set = (e, result, request) => { e.outside = false; e.result = result; e.request = request; onChange(e); };
    const setList = (result, request) => { list.outside = false; list.result = result; list.request = request; onList(list); };

    /* x: an entry or the list; done(result) only if nothing newer has taken its place */
    function ask(x, req, url, reader, done) {
      stop(x);
      const abort = x.abort = new AbortController();
      x.pending = req;
      x.loading = true;
      x.cancel = gate.add(async () => {
        let result;
        try {
          const resp = await fetcher(url, { signal: abort.signal, cache: "no-store", credentials: "same-origin" });
          result = reader(resp.status, await resp.json().catch((err) => { if (abort.signal.aborted) throw err; return null; }));
        } catch (_) {
          result = { kind: "failed" };
        }
        if (x.abort !== abort) return;                     // a newer request, or stopped: this answer is not used
        stop(x);
        done(result);
      });
    }

    function askList(req) {
      ask(list, req, listAddress(hazard, req), (status, doc) => readList(status, doc, hazard), (result) => {
        setList(result, result.data ? req : null);
        take(result.data ? result.data.datasets : []);
        if (result.data) loadAll();
      });
      onList(list);
    }
    /* the data sets of a list: known ones keep what they have, new ones are added, the others are outside the view */
    function take(items) {
      const listed = new Map(items.map((i) => [i.dataset.dataset_id, i]));
      for (const e of entries) {
        const info = listed.get(e.source.dataset);
        listed.delete(e.source.dataset);
        if (info) { e.info = info; e.source = sourceOf(info); }
        if (info && info.usability.state === "usable") {
          if (e.unusable) e.result = null;                 // usable again
          if (e.result && e.result.data && contradicts(e, e.result.data)) e.request = null;      // of another generation
          e.present = true; e.unusable = false;
          onChange(e);
        } else {
          stop(e);
          e.present = !!info;
          e.unusable = !!info;
          set(e, info ? { kind: "unavailable" } : null, null);
        }
      }
      for (const info of listed.values()) {
        const usable = info.usability.state === "usable";
        const e = { source: sourceOf(info), info, present: true, unusable: !usable, loading: false, outside: false,
                    result: usable ? null : { kind: "unavailable" }, request: null, pending: null, abort: null, cancel: null };
        entries.push(e);
        onChange(e);
      }
    }

    function load(e, req) {
      ask(e, req, address(e.source, req), read, (result) => {
        // not to be asked again in this box: an answer, or the server's word that the data set is out of use
        set(e, result, result.data || result.kind === "unavailable" ? req : null);
        if ((result.kind === "gone" || (result.data && contradicts(e, result.data))) && !refreshed && !list.loading && list.request) {
          refreshed = true;                                // the list is older than this answer: once, then as it is
          askList(list.request);
        }
      });
      onChange(e);
    }
    function loadAll() {
      const { view, isOn } = now, req = request(view);
      for (const e of entries) {
        if (!e.present || e.unusable) continue;              // outside the view, or listed as not usable: not asked
        if (!isOn(e.source)) {
          if (e.loading) { stop(e); onChange(e); }
        } else if (covers(e.request, view)) {
          if (e.loading || e.outside) { stop(e); e.outside = false; onChange(e); }
        } else if (!(e.loading && covers(e.pending, view))) {
          if (req.tooWide) { stop(e); set(e, { kind: "too_wide" }, null); } else load(e, req);
        }
      }
    }

    function update(view, isOn) {
      now = view && { view, isOn };
      if (!view) {
        if (list.loading) { stop(list); onList(list); }
        for (const e of entries) if (e.loading) { stop(e); onChange(e); }
        return;
      }
      const req = request(view);
      if (req.tooWide) {
        stop(list);
        setList({ kind: "too_wide" }, null);
        loadAll();
      } else if (holds(list.request, view)) {
        if (list.loading && !holds(list.pending, view)) stop(list);
        if (list.outside) { list.outside = false; onList(list); }
        loadAll();
      } else if (!(list.loading && holds(list.pending, view))) {
        refreshed = false;
        // which of them belong to the new view is not known yet: what was for the old one is given up now
        for (const e of entries) if (e.present && !e.unusable) { stop(e); e.outside = isOn(e.source); onChange(e); }
        askList(req);
      }
    }
    /* while the map moves (nothing is asked yet): do the list and the zones on it still belong to what is seen? */
    function moved(view) {
      const off = !!list.request && !holds(list.request, view);
      if (off !== list.outside) { list.outside = off; onList(list); }
      if (list.loading) return;                            // told as being asked already
      for (const e of entries) {
        const outside = !!e.request && !covers(e.request, view);
        if (outside !== e.outside) { e.outside = outside; onChange(e); }
      }
    }
    function clear() {
      now = null;
      stop(list); setList(null, null);
      for (const e of entries) { stop(e); e.present = false; set(e, null, null); }
    }
    return { entries, list, update, moved, clear, gate };
  }

  const get = (u, options) => root.fetch(u, options);
  const api = { get, LABELS, MAX_AT_ONCE, classesOf, classifier, request, address, covers, read, readList, describe, describeList, pendingNotice, createGate, createLoader };
  if (typeof module !== "undefined" && module.exports) module.exports = api;       // node --test
  else root.HereRiskZones = api;
})(typeof window !== "undefined" ? window : globalThis);

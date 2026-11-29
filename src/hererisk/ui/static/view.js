/*
 * HereRisk UI (Phase UI-1): the Location API JSON -> what the result screen shows. Pure functions: no DOM,
 * no network. Nothing here adds a fact the API did not return: a state label comes only from `status`
 * (and a more precise word only from a `reason` / `reasons` value the API defines); `no_match` is never
 * "safe"; a failure is never "outside"; every result and every source is kept as its own item.
 * Contract: docs/api/location-api-v0.1.md (location-v0.1), docs/ui/result-screen-v0.1.md.
 */
(function (root) {
  "use strict";

  const SCHEMA_VERSION = "location-v0.1";
  // the API's input rule (src/hererisk/location/api.py): a plain decimal, at most 15 fraction digits
  const NUMBER = /^-?(?:0|[1-9][0-9]{0,2})(?:\.[0-9]{1,15})?$/;

  const HAZARDS = [
    ["flood", "洪水"],
    ["tsunami", "津波"],
    ["storm_surge", "高潮"],
    ["landslide", "土砂災害"],
  ];

  // label per API status; `tone` only picks a quiet colour (it is not a safety rating)
  const HAZARD_STATES = {
    available: { label: "区域内", tone: "in" },
    no_match: { label: "区域外", tone: "out" },
    unknown: { label: "判定保留", tone: "hold" },
    not_available: { label: "情報を利用できません", tone: "na" },
    error: { label: "取得失敗", tone: "error" },
  };

  // reasons the providers define (flood / tsunami contracts); only these get words of their own
  const UNKNOWN_REASONS = {
    zone_boundary_contact: "想定区域の境界線上にあります（区域内とは確定していません）",
    service_region_boundary: "登録データの対象地域の境界付近です（隣接する地域を検索していない可能性があります）",
    pending_geometry_zone: "形状を確認できない区域が含まれ、内外を判定できません",
  };
  const NOT_AVAILABLE_REASONS = {
    outside_service_region: "この地点は登録した公式データの対象地域の外です",
    out_of_coverage: "この地点は住所データの範囲外です",
  };

  function validCoordinateText(lat, lon) {
    if (typeof lat !== "string" || typeof lon !== "string") return false;
    if (!NUMBER.test(lat) || !NUMBER.test(lon)) return false;
    const a = Number(lat), b = Number(lon);
    return a >= -90 && a <= 90 && b >= -180 && b <= 180;
  }

  /* A position from the browser -> the text sent to the API. The number is sent as JavaScript prints it
   * (no rounding) when that already follows the API rule; only a value with more than 15 fraction digits
   * (or printed with an exponent) is cut to 15 fraction digits, the API's limit. */
  function coordinateText(value) {
    if (typeof value !== "number" || !Number.isFinite(value)) return null;
    let s = String(value);
    if (!NUMBER.test(s)) {
      s = value.toFixed(15).replace(/0+$/, "").replace(/\.$/, "");
      if (s === "-0") s = "0";
    }
    return NUMBER.test(s) ? s : null;
  }

  function sourceText(src) {
    if (src == null) return null;
    if (typeof src === "string") return src;                      // real providers list source ids
    const parts = [src.organization, src.title].filter((v) => typeof v === "string" && v);
    if (typeof src.data_version === "string" && src.data_version) parts.push(`（${src.data_version}）`);
    if (typeof src.scenario_label === "string" && src.scenario_label) parts.push(src.scenario_label);
    return parts.join(" ") || (typeof src.source_id === "string" ? src.source_id : null);
  }

  function errorText(section) {
    const e = section && section.error;
    return e && typeof e.message === "string" ? e.message : "情報を取得できませんでした。";
  }

  function addressView(sec) {
    const v = { status: sec.status, synthetic: sec.synthetic === true, notice: sec.notice || null, lines: [] };
    if (sec.status === "available" && sec.result) {
      v.title = sec.result.display_name;
      v.estimated = sec.result.is_confirmed_address !== true;
      if (typeof sec.result.distance_m === "number") v.lines.push(`代表点からの距離 約${sec.result.distance_m}m`);
    } else if (sec.status === "unknown") {
      v.title = sec.reason === "municipality_boundary_ambiguous" ? "市区町村の境界付近のため、住所を特定できません" : "住所を特定できません";
      for (const c of sec.candidates || []) {
        const name = [c.prefecture, c.municipality].filter(Boolean).join("");
        if (name) v.lines.push(`候補: ${name}`);
      }
    } else if (sec.status === "not_available") {
      v.title = "住所の情報を利用できません";
      if (NOT_AVAILABLE_REASONS[sec.reason]) v.lines.push(NOT_AVAILABLE_REASONS[sec.reason]);
    } else if (sec.status === "error") {
      v.title = "住所を取得できませんでした";
      v.lines.push(errorText(sec));
    } else {
      v.title = "住所を表示できません";
    }
    v.source = sourceText(sec.source) || [...new Set((sec.sources || []).map(sourceText).filter(Boolean))].join(" / ") || null;
    return v;
  }

  function formatElevation(m) {
    // 0 m and negative values are real values; only a missing value is "not obtained"
    if (typeof m !== "number" || !Number.isFinite(m)) return null;
    return `${m.toLocaleString("ja-JP", { maximumFractionDigits: 2 })} m`;
  }

  function elevationView(sec) {
    const v = { status: sec.status, synthetic: sec.synthetic === true, notice: sec.notice || null, lines: [] };
    const value = sec.status === "available" && sec.result ? formatElevation(sec.result.elevation_m) : null;
    if (value !== null) {
      v.title = value;
    } else {
      v.title = "取得できませんでした";
      if (sec.status === "error") v.lines.push(errorText(sec));
    }
    v.source = sourceText(sec.source);
    return v;
  }

  function resultItem(r) {
    const cls = r.original_class || {};
    const label = typeof cls.label === "string" ? cls.label : null;
    const code = cls.code != null ? String(cls.code) : null;
    const item = { source: sourceText(r.source), classLabel: label, classCode: code, details: [] };
    if (typeof r.river_name_in_source === "string" && r.river_name_in_source) item.details.push(`河川: ${r.river_name_in_source}`);
    if (r.source && typeof r.source.scenario === "string" && !(r.source.scenario_label)) item.details.push(`想定: ${r.source.scenario}`);
    if (typeof r.source_attribute === "string") item.details.push(`原典の属性: ${r.source_attribute}`);
    return item;
  }

  function hazardView(kind, name, sec) {
    const state = HAZARD_STATES[sec && sec.status] || { label: "表示できない応答", tone: "error" };
    const v = { kind, name, status: sec ? sec.status : null, label: state.label, tone: state.tone,
                synthetic: !!(sec && sec.synthetic === true), notice: (sec && sec.notice) || null,
                details: [], results: [], sources: [], cautions: [] };
    if (!sec) return v;
    if (sec.status === "available") {
      v.results = (sec.results || []).map(resultItem);              // every result, never merged or ranked
    } else if (sec.status === "unknown") {
      for (const r of sec.reasons || []) if (UNKNOWN_REASONS[r]) v.details.push(UNKNOWN_REASONS[r]);
    } else if (sec.status === "not_available") {
      if (NOT_AVAILABLE_REASONS[sec.reason]) v.details.push(NOT_AVAILABLE_REASONS[sec.reason]);
    } else if (sec.status === "error") {
      v.details.push(errorText(sec));
    }
    if (sec.status === "no_match") {
      // a source id is shown with its name when the same section lists that source; otherwise as it is
      const byId = new Map((sec.sources || []).filter((x) => x && typeof x.source_id === "string").map((x) => [x.source_id, x]));
      v.searched = (sec.searched_sources || []).map((x) => sourceText(typeof x === "string" && byId.has(x) ? byId.get(x) : x))
        .filter(Boolean);
    }
    for (const s of sec.sources || []) {                           // per source: its own lists (not added up)
      v.sources.push({
        text: sourceText(s),
        relation: s.service_region_relation === "boundary" ? "対象地域の境界付近" :
          s.service_region_relation === "inside" ? "対象地域内" : null,
        zones: Array.isArray(s.zones) ? s.zones.length : null,
        boundaryContacts: Array.isArray(s.boundary_contacts) ? s.boundary_contacts.length : null,
        unknowns: Array.isArray(s.unknowns) ? s.unknowns.length : null,
        attribution: s.attribution && typeof s.attribution.text === "string" ? s.attribution.text : null,
      });
    }
    for (const k of ["scope_notice", "source_caution", "data_use_notice"]) {
      if (typeof sec[k] === "string" && sec[k] && !v.cautions.includes(sec[k])) v.cautions.push(sec[k]);
    }
    return v;
  }

  /* The whole response -> the screen. `problems`: what makes the answer unusable as a whole. */
  function screenView(doc) {
    if (!doc || typeof doc !== "object" || doc.schema_version !== SCHEMA_VERSION || !doc.hazards) {
      return { ok: false, problem: "Location APIの応答の形式を確認できませんでした。" };
    }
    const hazards = HAZARDS.map(([k, n]) => hazardView(k, n, doc.hazards[k]));
    const sections = [doc.address, doc.elevation, ...HAZARDS.map(([k]) => doc.hazards[k])];
    return {
      ok: true,
      sample: doc.mode === "sample",
      anySynthetic: sections.some((s) => s && s.synthetic === true),
      mode: doc.mode,
      location: doc.location,
      evaluatedAt: doc.evaluated_at,
      notice: doc.notice || null,
      address: doc.address ? addressView(doc.address) : null,
      elevation: doc.elevation ? elevationView(doc.elevation) : null,
      hazards,
      sectionErrors: sections.filter((s) => s && s.status === "error").length,
    };
  }

  /* An HTTP answer of the relay -> an error message (or null when it is a Location API document). */
  function httpProblem(status, body) {
    if (status === 200) return null;
    if (body && body.error && typeof body.error.message === "string") {
      if (status === 502 || status === 504) return "Location APIに接続できませんでした。";
      return body.error.message;                                    // 422 etc.: the API's own message
    }
    return `Location APIの呼び出しに失敗しました（HTTP ${status}）。`;
  }

  function geolocationProblem(code) {
    if (code === 1) return "位置情報の利用が許可されていません。ブラウザの設定で許可するか、緯度・経度を入力してください。";
    if (code === 3) return "位置情報の取得が時間内に終わりませんでした。もう一度試すか、緯度・経度を入力してください。";
    return "位置情報を取得できませんでした。緯度・経度を入力してください。";
  }

  function formatTime(iso) {
    if (typeof iso !== "string") return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("ja-JP", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit",
                                       minute: "2-digit", second: "2-digit" });
  }

  const api = { SCHEMA_VERSION, HAZARDS, HAZARD_STATES, validCoordinateText, coordinateText, screenView,
                hazardView, addressView, elevationView, httpProblem, geolocationProblem, formatTime, formatElevation };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HereRiskView = api;
})(typeof window !== "undefined" ? window : globalThis);

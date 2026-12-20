/*
 * HereRisk UI: the Location API JSON -> what the result screen shows. Pure functions: no DOM,
 * no network. Nothing here adds a fact the API did not return: a state comes only from `status`, `reasons`
 * and the per-source lists (`zones` / `boundary_contacts` / `unknowns` / `service_region_relation` /
 * `searched_sources`); `no_match` is never "safe"; a failure is never "outside"; every result and every
 * source is kept as its own item (no representative value, no maximum, no comparison between sources).
 * Contract: docs/api/location-api-v0.1.md (location-v0.1), docs/ui/result-screen-v0.4.md.
 */
(function (root) {
  "use strict";

  const SCHEMA_VERSION = "location-v0.1";
  // the API's input rule (src/hererisk/location/api.py): a plain decimal, at most 15 fraction digits
  const NUMBER = /^-?(?:0|[1-9][0-9]{0,2})(?:\.[0-9]{1,15})?$/;

  // [API key, name, card colour class, icon symbol id]; the colour names the hazard type, never a severity
  const HAZARDS = [
    ["flood", "洪水", "hz-flood", "icon-flood"],
    ["tsunami", "津波", "hz-tsunami", "icon-tsunami"],
    ["storm_surge", "高潮", "hz-surge", "icon-surge"],
    ["landslide", "土砂災害", "hz-land", "icon-land"],
  ];

  // chip states (CSS class -> label); the order of the counted ones on a card header
  const STATE_LABELS = { in: "区域内", edge: "境界付近", hold: "判定保留", out: "区域外", na: "利用できません", err: "取得失敗" };
  const COUNTED = ["in", "edge", "hold", "out"];
  const BOUNDARY_REASONS = new Set(["zone_boundary_contact", "service_region_boundary"]);

  // reasons the providers define (flood / tsunami contracts); only these get words of their own
  const UNKNOWN_REASONS = {
    zone_boundary_contact: "想定区域の境界線上にあります（区域内とは確定していません）",
    service_region_boundary: "登録データの対象地域の境界付近です（隣接する地域を検索していない可能性があります）",
    pending_geometry_zone: "この地点が区域の内側か外側かを確定できません（公式データの形状に、HereRiskの判定規則では評価できないものがあるため）",
  };
  const PENDING_WHY = "公式データの形状を、HereRiskの幾何学的な判定規則で評価した結果、区域の内外を確定できないものがあります。これは公式データ自体の誤りを意味するものではありません。";
  const NOT_AVAILABLE_REASONS = {
    outside_service_region: "この地点は登録した公式データの対象地域の外です",
    out_of_coverage: "この地点は住所データの範囲外です",
  };
  const RELATIONS = { inside: "対象地域内", boundary: "対象地域の境界付近" };
  const NOT_IN_SEARCHED = "検索した区域に含まれませんでした";
  const SEVERAL_RESULTS = "公式データの結果が複数あります。どれも原典の記載のままで、HereRiskは比較・統合していません。";

  const str = (v) => (typeof v === "string" && v ? v : null);
  const list = (v) => (Array.isArray(v) ? v : []);
  // the buttons of 「公式の想定区域との関係」 (Phase UI-3C): the card's own chips, with one short line of help
  const NAV_LINES = 2;
  const NAV_NOTES = { edge: "区域の境界付近", hold: "理由を確認", out: "安全の意味ではありません", err: "再取得できます" };
  const NAV_NOT_AVAILABLE = { outside_service_region: "対象地域の外", out_of_coverage: "住所データの範囲外" };
  const sentence = (s) => (/[。．]$/.test(s) ? s : s + "。");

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
    const parts = [src.organization, src.title].filter(str);
    if (str(src.data_version)) parts.push(`（${src.data_version}）`);
    if (str(src.scenario_label)) parts.push(src.scenario_label);
    return parts.join(" ") || str(src.source_id);
  }

  function errorText(section) {
    const e = section && section.error;
    return e && str(e.message) ? e.message : "情報を取得できませんでした。";
  }

  /* Notes shown together: a sentence already shown (from another field) is shown once; others all stay. */
  function uniqueNotes(items) {
    const seen = new Set();
    const out = [];
    for (const it of items) {
      if (!it || !str(it.text)) continue;
      const kept = it.text.split(/(?<=[。．])/).map((s) => s.trim()).filter((s) => s && !seen.has(s));
      kept.forEach((s) => seen.add(s));
      if (kept.length) out.push({ ...it, text: kept.join("") });
    }
    return out;
  }

  function addressView(sec) {
    const v = { status: sec.status, synthetic: sec.synthetic === true, title: null, muted: true, tag: null,
                chip: null, candidates: [], notes: [], kv: [] };
    if (sec.status === "available" && sec.result) {
      v.title = str(sec.result.display_name) || "住所の表示名がありません";
      v.muted = false;
      if (sec.result.is_confirmed_address !== true) v.tag = "推定・付近";
      if (str(sec.notice)) v.kv.push(["推定の方式", sec.notice]);
      if (typeof sec.result.distance_m === "number") v.kv.push(["代表点との距離", `約${sec.result.distance_m}m`]);
    } else {
      const notes = [];
      if (sec.status === "unknown") {
        v.title = sec.reason === "municipality_boundary_ambiguous" ? "市区町村の境界付近のため、住所を特定できません" : "住所を特定できません";
        v.chip = "hold";
        for (const c of list(sec.candidates)) {
          const name = [c && c.prefecture, c && c.municipality].filter(str).join("");
          if (name) v.candidates.push(`候補：${name}`);
        }
      } else if (sec.status === "not_available") {
        v.title = "住所の情報を利用できません";
        v.chip = "na";
        if (NOT_AVAILABLE_REASONS[sec.reason]) notes.push(sentence(NOT_AVAILABLE_REASONS[sec.reason]));
      } else if (sec.status === "error") {
        v.title = "住所を取得できませんでした";
        v.chip = "err";
        notes.push(errorText(sec));
      } else {
        v.title = "住所を表示できません";
        v.chip = "err";
      }
      notes.push(sec.notice);
      v.notes = uniqueNotes(notes.map((text) => ({ text }))).map((n) => n.text);
    }
    v.source = sourceText(sec.source) || [...new Set(list(sec.sources).map(sourceText).filter(Boolean))].join(" / ") || null;
    return v;
  }

  function formatElevation(m) {
    // 0 m and negative values are real values; only a missing value is "not obtained"
    if (typeof m !== "number" || !Number.isFinite(m)) return null;
    return `${m.toLocaleString("ja-JP", { maximumFractionDigits: 2 })} m`;
  }

  function elevationView(sec) {
    const value = sec.status === "available" && sec.result ? formatElevation(sec.result.elevation_m) : null;
    return { status: sec.status, synthetic: sec.synthetic === true, title: value === null ? "取得できませんでした" : value,
             obtained: value !== null, failed: sec.status === "error",
             message: sec.status === "error" ? errorText(sec) : null,
             notice: str(sec.notice), source: sourceText(sec.source) };
  }

  /* The hazard-level state: only from `status` (and, for `unknown`, from the API's `reasons`). */
  function hazardState(sec) {
    if (!sec || typeof sec !== "object") return "err";
    switch (sec.status) {
      case "available": return "in";
      case "no_match": return "out";
      case "not_available": return "na";
      case "error": return "err";
      case "unknown": {
        const reasons = Array.isArray(sec.reasons) ? sec.reasons : str(sec.reason) ? [sec.reason] : [];
        return reasons.length && reasons.every((r) => BOUNDARY_REASONS.has(r)) ? "edge" : "hold";
      }
      default: return "err";                                     // a malformed answer
    }
  }

  /* The states of one source, each from its own lists only; a source can be in more than one. */
  function sourceStates(s, searched) {
    const zones = list(s.zones).length, unknowns = list(s.unknowns).length, contacts = list(s.boundary_contacts).length;
    const states = [];
    if (zones > 0) states.push("in");
    if (unknowns === 0 && (contacts > 0 || s.service_region_relation === "boundary")) states.push("edge");
    if (unknowns > 0) states.push("hold");
    if (!states.length && searched.has(s.source_id)) states.push("out");
    return states;
  }

  function sourceSub(s) {
    if (!s || typeof s !== "object") return null;
    if (str(s.scenario_label)) return s.scenario_label;
    const t = str(s.title);
    return t ? t + (str(s.data_version) ? `（${s.data_version}）` : "") : null;
  }

  function zoneItem(r, src) {
    const cls = (r && r.original_class) || {};
    const label = str(cls.label), code = cls.code != null ? String(cls.code) : null;
    const scenario = sourceSub(src) || (r.source && str(r.source.scenario)) || sourceSub(r.source);
    return { sub: [str(r.river_name_in_source), scenario].filter(Boolean).join(" · ") || null,
             value: label || (code ? `コード ${code}` : "原典の分類の記載がありません"),
             label, code, river: str(r.river_name_in_source), attribute: str(r.source_attribute) };
  }

  function rowReason(s) {
    const unknowns = list(s.unknowns).length, contacts = list(s.boundary_contacts).length;
    const parts = [];
    if (unknowns) parts.push(`判定保留の区域が${unknowns}件あります。`, sentence(UNKNOWN_REASONS.pending_geometry_zone));
    if (contacts) parts.push(`境界線上の区域が${contacts}件あります。`, sentence(UNKNOWN_REASONS.zone_boundary_contact));
    if (s.service_region_relation === "boundary") parts.push(sentence(UNKNOWN_REASONS.service_region_boundary));
    return parts.length ? parts.join("") : null;
  }

  function detailOf(row, src, sec) {
    const kv = [];
    for (const z of row.zones) {
      if (z.river) kv.push(["河川（原典）", z.river]);
      kv.push(["原典の分類", (z.label || "記載なし") + (z.code ? `（コード ${z.code}）` : "")]);
      if (z.attribute) kv.push(["原典の属性", z.attribute]);
    }
    const scen = src && (str(src.scenario_label) && str(src.scenario) ? `${src.scenario_label}（${src.scenario}）`
      : str(src.scenario_label) || str(src.scenario));
    if (scen) kv.push(["想定", scen]);
    if (src && RELATIONS[src.service_region_relation]) kv.push(["対象地域", RELATIONS[src.service_region_relation]]);
    if (src && row.fromSources) {
      const n = [["区域", list(src.zones).length], ["判定保留の区域", list(src.unknowns).length],
                 ["境界線上の区域", list(src.boundary_contacts).length]].filter(([, c]) => c > 0);
      kv.push(["該当", n.length ? n.map(([k, c]) => `${k} ${c}件`).join("・") : "該当する区域なし"]);
      if (list(src.unknowns).length) kv.push(["判定保留について", PENDING_WHY]);
    }
    const cite = [];
    if (src && typeof src === "object") {
      const head = [src.organization, src.title, src.category_label].filter(str).join(" ");
      if (head) cite.push(head + (str(src.data_version) ? `（${src.data_version}）` : ""));
      if (src.attribution && str(src.attribution.text)) cite.push(src.attribution.text);
    } else if (str(src)) {
      cite.push(src);
    }
    if (str(sec.data_use_notice)) cite.push(sec.data_use_notice);
    return { heading: row.name, kv, cite };
  }

  /* A card's chips -> its button: the same states and counts. Several states: all of them, no help line.
   * `sources`: the number of sources the results name (null when a result names none).
   * `lines` (Phase UI-4A): one per zone of `rows`, in their order, the class in the source's own words; the button shows
   * the first NAV_LINES and the number of the rest. Never a maximum, a range or a comparison. */
  function navView(chips, state, reason, sources, rows = []) {
    const items = chips.map((c) => ({ state: c.state, label: c.state === "na" ? "利用不可" : c.label, count: c.count }));
    let note = null;
    if (items.length === 1) {
      const inside = items[0].count == null ? sources : items[0].count;
      note = state === "in" ? (inside ? `原典${inside}件` : null)
        : state === "na" ? NAV_NOT_AVAILABLE[reason] || "詳細を確認" : NAV_NOTES[state];
    }
    const lines = rows.flatMap((r) => r.zones.map((z) => ({ name: r.name, value: z.value })));
    return { state, items, note, lines, more: Math.max(0, lines.length - NAV_LINES) };
  }

  function hazardView(kind, name, sec, hz, icon) {
    const state = hazardState(sec);
    const v = { kind, name, hz, icon, status: sec ? sec.status : null, state, label: STATE_LABELS[state],
                synthetic: !!(sec && sec.synthetic === true), compact: state === "na",
                chips: [], multi: false, rows: [], reasons: [], notes: [], summaryNote: null, details: [], retry: state === "err" };
    if (!sec || typeof sec !== "object") {
      v.chips = [{ state, label: v.label, count: null }];
      v.reasons = [{ text: "応答の形式を確認できませんでした。", err: true }];
      v.nav = navView(v.chips, state, null, null);
      return v;
    }
    const sources = list(sec.sources).filter((s) => s && typeof s === "object");
    const results = state === "in" ? list(sec.results).filter((r) => r && typeof r === "object") : [];
    const searchedRaw = list(sec.searched_sources);
    const searched = new Set(searchedRaw.map((x) => (typeof x === "string" ? x : x && x.source_id)).filter(Boolean));
    const byId = new Map();                                       // results -> their source, API order kept
    for (const r of results) {
      const id = r.source && typeof r.source === "object" ? r.source.source_id : undefined;
      const key = typeof id === "string" ? id : Symbol("result");
      if (!byId.has(key)) byId.set(key, []);
      byId.get(key).push(r);
    }
    const rows = [];
    for (const s of sources) {
      const own = byId.get(s.source_id) || [];
      byId.delete(s.source_id);
      const states = sourceStates(s, searched);
      rows.push({ name: str(s.organization) || str(s.title) || str(s.source_id) || "公式データ", sub: null, states,
                  zones: own.map((r) => zoneItem(r, s)), plain: states.length === 1 && states[0] === "out" ? NOT_IN_SEARCHED : null,
                  reason: rowReason(s), src: s, fromSources: true });
    }
    for (const own of byId.values()) {                            // results whose source is not listed
      const src = own[0].source;
      rows.push({ name: (src && (str(src.organization) || str(src.title) || str(src.source_id))) || "公式データ", sub: null,
                  states: [], zones: own.map((r) => zoneItem(r, null)), plain: null, reason: null, src, fromSources: false });
    }
    if (state === "out" && !sources.length) {                     // searched sources given without the lists
      for (const x of searchedRaw) {
        rows.push({ name: (typeof x === "string" ? x : x && (str(x.organization) || str(x.title) || str(x.source_id))) || "公式データ",
                    sub: null, states: [], zones: [], plain: NOT_IN_SEARCHED, reason: null, src: x, fromSources: false });
      }
    }
    for (const r of rows) if (!r.zones.length) r.sub = sourceSub(r.src);

    // header chips: per state, the number of sources in it (sources, never zones, are counted)
    if (sources.length) {
      for (const st of COUNTED) {
        const n = rows.filter((r) => r.fromSources && r.states.includes(st)).length;
        if (n) v.chips.push({ state: st, label: STATE_LABELS[st], count: n });
      }
      // the API's own state is always on the header, even when no source falls in it (e.g. a region boundary)
      if (!v.chips.some((c) => c.state === state)) v.chips.unshift({ state, label: v.label, count: null });
    } else {
      v.chips = [{ state, label: v.label, count: null }];
    }
    const named = rows.length && rows.every((r) => r.src && str(r.src.source_id)) ? rows.length : null;
    v.nav = navView(v.chips, state, sec.reason, named, rows);
    v.multi = new Set(v.chips.map((c) => c.state)).size >= 2;
    v.rows = rows.map(({ src, fromSources, ...r }) => ({ ...r, states: v.multi ? r.states : [] }));

    // reasons the rows do not already explain
    if (state === "edge" || state === "hold") {
      const covered = new Set();
      for (const s of sources) {
        if (list(s.unknowns).length) covered.add("pending_geometry_zone");
        if (list(s.boundary_contacts).length) covered.add("zone_boundary_contact");
        if (s.service_region_relation === "boundary") covered.add("service_region_boundary");
      }
      const reasons = Array.isArray(sec.reasons) ? sec.reasons : str(sec.reason) ? [sec.reason] : [];
      for (const r of reasons) if (UNKNOWN_REASONS[r] && !covered.has(r)) v.reasons.push({ text: sentence(UNKNOWN_REASONS[r]), err: false });
    } else if (state === "err") {
      v.reasons.push({ text: sec.status === "error" ? errorText(sec) : "応答の形式を確認できませんでした。", err: true });
    }

    const notes = [];
    if (state === "na" && NOT_AVAILABLE_REASONS[sec.reason]) notes.push({ text: sentence(NOT_AVAILABLE_REASONS[sec.reason]) });
    notes.push({ text: sec.notice, strong: state === "out" });
    notes.push({ text: sec.scope_notice }, { text: sec.source_caution });
    v.notes = uniqueNotes(notes);
    if (results.length >= 2) v.summaryNote = SEVERAL_RESULTS;
    v.details = rows.filter((r) => r.src != null).map((r) => detailOf(r, r.src, sec));
    return v;
  }

  /* The whole response -> the screen. */
  function screenView(doc) {
    if (!doc || typeof doc !== "object" || doc.schema_version !== SCHEMA_VERSION || !doc.hazards || typeof doc.hazards !== "object") {
      return { ok: false, problem: "Location APIの応答の形式を確認できませんでした。" };
    }
    const hazards = HAZARDS.map(([k, n, hz, icon]) => hazardView(k, n, doc.hazards[k], hz, icon));
    const sections = [doc.address, doc.elevation, ...HAZARDS.map(([k]) => doc.hazards[k])];
    const dataUse = [...new Set(HAZARDS.map(([k]) => doc.hazards[k] && str(doc.hazards[k].data_use_notice)).filter(Boolean))];
    return {
      ok: true,
      sample: doc.mode === "sample",
      anySynthetic: sections.some((s) => s && s.synthetic === true),
      mode: doc.mode,
      location: doc.location,
      evaluatedAt: doc.evaluated_at,
      footNotes: uniqueNotes([doc.notice, ...dataUse].map((text) => ({ text }))).map((n) => n.text),
      address: doc.address ? addressView(doc.address) : null,
      elevation: doc.elevation ? elevationView(doc.elevation) : null,
      hazards,
      sectionErrors: [doc.address, doc.elevation].filter((s) => s && s.status === "error").length +
        hazards.filter((h) => h.state === "err").length,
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

  function clockTime(iso) {                                       // the summary's short form; the whole time is folded
    const d = new Date(typeof iso === "string" ? iso : NaN);
    return Number.isNaN(d.getTime()) ? null : d.toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit" });
  }

  function formatTime(iso) {
    if (typeof iso !== "string") return null;
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("ja-JP", { year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit",
                                       minute: "2-digit", second: "2-digit" });
  }

  /* ---- Map selection (Phase UI-3B): a tapped map position -> the coordinate text sent to the API.
   * A tap is a pixel (a metre or more at street zoom), so the position is fixed to 6 fraction digits
   * (about 0.1 m): the text shown as the selected point is exactly the text sent (no separate display rounding).
   * Longitude is wrapped into -180..180 (the map can be panned around the world); latitude is kept in range. */
  function mapCoordinate(lat, lng) {
    if (typeof lat !== "number" || typeof lng !== "number" || !Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    const wrapped = ((((lng + 180) % 360) + 360) % 360) - 180;
    const fix = (v) => { let s = v.toFixed(6).replace(/0+$/, "").replace(/\.$/, ""); if (s === "-0") s = "0"; return s; };
    const out = { lat: fix(Math.max(-90, Math.min(90, lat))), lon: fix(wrapped === -180 && lng > 0 ? 180 : wrapped) };
    return validCoordinateText(out.lat, out.lon) ? out : null;
  }

  /* ---- Phase UI-4A: where the chosen point is, seen from the current position of this page (words only) */
  const DIRECTIONS = ["北", "北東", "東", "南東", "南", "南西", "西", "北西"];
  function relativeText(from, to) {
    const rad = Math.PI / 180, [a, b, c, d] = [from.lat, from.lon, to.lat, to.lon].map((x) => Number(x) * rad);
    const h = Math.sin((c - a) / 2) ** 2 + Math.cos(a) * Math.cos(c) * Math.sin((d - b) / 2) ** 2;
    const metres = 2 * 6371008.8 * Math.asin(Math.min(1, Math.sqrt(h))), tens = Math.round(metres / 10) * 10;
    if (!Number.isFinite(metres)) return null;
    const turn = Math.atan2(Math.sin(d - b) * Math.cos(c), Math.cos(a) * Math.sin(c) - Math.sin(a) * Math.cos(c) * Math.cos(d - b));
    const where = tens === 0 ? "現在地とほぼ同じ位置" : `現在地から${DIRECTIONS[(Math.round(turn / rad / 45) + 8) % 8]}へ約${tens < 1000 ? `${tens}m` : `${(metres / 1000).toFixed(1)}km`}`;
    return `${where}・まだ現在地の結果ではありません`;
  }

  /* ---- Phase UI-4A: the height of the map, kept in this browser: only the step ("s" / "m" / "l") */
  const MAP_HEIGHTS = ["s", "m", "l"];
  const mapHeight = {
    KEY: "hererisk.mapHeight",
    load(storage) {
      try { const h = storage.getItem(mapHeight.KEY); return MAP_HEIGHTS.includes(h) ? h : "m"; } catch (_) { return "m"; }
    },
    save(storage, h) { try { storage.setItem(mapHeight.KEY, h); } catch (_) { /* the screen goes on without it */ } },
    next: (h) => MAP_HEIGHTS[(MAP_HEIGHTS.indexOf(h) + 1) % MAP_HEIGHTS.length],
  };

  /* ---- Saved places (Phase UI-3A): kept only in this browser (localStorage), never sent to a server.
   * Stored per place: id, name, lat, lon (the coordinate text as sent to the API). No hazard result is kept:
   * choosing a place always asks the Location API again. Pure functions; `storage` is a Storage-like object. */
  const PLACES_KEY = "hererisk.places";
  const PLACES_FORMAT = "hererisk-places";
  const PLACES_VERSION = 1;
  const PLACES_MAX = 30;
  const PLACE_NAME_MAX = 40;
  const PLACES_MSG = {
    unreadable: "保存した場所の情報を読み込めませんでした（データが壊れているか、形式が違います）。新しく登録すると置き換わります。",
    partly: "保存した場所の一部を読み込めませんでした（形式の合わない項目を除きました）。",
    unavailable: "このブラウザでは場所を保存できません（保存領域を利用できません）。",
    save_failed: "場所を保存できませんでした（ブラウザの保存領域がいっぱいか、利用できません）。登録・変更は反映されていません。",
    full: `登録できる場所は${PLACES_MAX}件までです。不要な場所を削除してください。`,
    bad_name: `名前を1〜${PLACE_NAME_MAX}文字で入力してください。`,
  };

  function placeName(text) {
    if (typeof text !== "string") return null;
    const s = text.replace(/[\u0000-\u001f\u007f]/g, "").trim();
    return s.length >= 1 && [...s].length <= PLACE_NAME_MAX ? s : null;
  }

  function validPlace(p) {
    return !!p && typeof p === "object" && typeof p.id === "string" && /^[A-Za-z0-9-]{8,64}$/.test(p.id) &&
      placeName(p.name) === p.name && validCoordinateText(p.lat, p.lon);
  }

  function newPlaceId(rand) {
    const r = rand || ((n) => Array.from({ length: n }, () => Math.floor(Math.random() * 16).toString(16)).join(""));
    return `p-${r(24)}`;
  }

  /* -> {places, problem: null | message, broken: true when the stored value could not be used at all} */
  function loadPlaces(storage) {
    let raw;
    try {
      if (!storage) return { places: [], problem: PLACES_MSG.unavailable, broken: false, unavailable: true };
      raw = storage.getItem(PLACES_KEY);
    } catch (_) {
      return { places: [], problem: PLACES_MSG.unavailable, broken: false, unavailable: true };
    }
    if (raw == null) return { places: [], problem: null, broken: false };
    let doc;
    try { doc = JSON.parse(raw); } catch (_) { return { places: [], problem: PLACES_MSG.unreadable, broken: true }; }
    if (!doc || doc.format !== PLACES_FORMAT || doc.version !== PLACES_VERSION || !Array.isArray(doc.places)) {
      return { places: [], problem: PLACES_MSG.unreadable, broken: true };
    }
    const seen = new Set();
    const places = [];
    for (const p of doc.places) {
      if (!validPlace(p) || seen.has(p.id) || places.length >= PLACES_MAX) continue;
      seen.add(p.id);
      places.push({ id: p.id, name: p.name, lat: p.lat, lon: p.lon });   // only the four fields
    }
    return { places, problem: places.length === doc.places.length ? null : PLACES_MSG.partly, broken: false };
  }

  /* -> null when saved, else the message to show (the caller keeps its previous list) */
  function savePlaces(storage, places) {
    try {
      if (!storage) return PLACES_MSG.unavailable;
      const doc = { format: PLACES_FORMAT, version: PLACES_VERSION,
                    places: places.map((p) => ({ id: p.id, name: p.name, lat: p.lat, lon: p.lon })) };
      storage.setItem(PLACES_KEY, JSON.stringify(doc));
      return null;
    } catch (_) {
      return PLACES_MSG.save_failed;
    }
  }

  /* The list operations: a new list, or {problem}. A place is always found by its id. */
  function addPlace(places, name, lat, lon, id) {
    const n = placeName(name);
    if (n === null) return { problem: PLACES_MSG.bad_name };
    if (!validCoordinateText(lat, lon)) return { problem: "この地点の座標を保存できません。" };
    if (places.length >= PLACES_MAX) return { problem: PLACES_MSG.full };
    const place = { id: id || newPlaceId(), name: n, lat, lon };
    return { places: [...places, place], place };
  }

  function renamePlace(places, id, name) {
    const n = placeName(name);
    if (n === null) return { problem: PLACES_MSG.bad_name };
    if (!places.some((p) => p.id === id)) return { problem: "この場所は見つかりません。" };
    return { places: places.map((p) => (p.id === id ? { ...p, name: n } : p)) };
  }

  function removePlace(places, id) {
    return { places: places.filter((p) => p.id !== id) };
  }

  const placesApi = { KEY: PLACES_KEY, FORMAT: PLACES_FORMAT, VERSION: PLACES_VERSION, MAX: PLACES_MAX, NAME_MAX: PLACE_NAME_MAX,
                      MSG: PLACES_MSG, placeName, validPlace, newPlaceId, load: loadPlaces, save: savePlaces,
                      add: addPlace, rename: renamePlace, remove: removePlace };

  const api = { SCHEMA_VERSION, HAZARDS, STATE_LABELS, validCoordinateText, coordinateText, mapCoordinate, screenView, hazardView, places: placesApi,
                hazardState, sourceStates, addressView, elevationView, uniqueNotes, httpProblem, geolocationProblem,
                formatTime, clockTime, formatElevation, relativeText, mapHeight, PENDING_WHY };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.HereRiskView = api;
})(typeof window !== "undefined" ? window : globalThis);

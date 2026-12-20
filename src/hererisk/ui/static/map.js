/*
 * HereRisk UI: the two maps, 「地図から選ぶ」 (a helper dialog, Phase UI-3B) and 「周辺のハザードマップ」 (a part of the
 * result screen, Phase UI-3C; second half of this file). Leaflet 1.9.4 (vendored, /vendor/leaflet-1.9.4/,
 * BSD-2-Clause) is loaded the first time either map is opened by the user, so no script or tile is fetched before
 * that. Background: GSI 地理院タイル 標準地図 (TILE_URL; images only, attribution shown; the page keeps
 * Referrer-Policy: no-referrer).
 *
 * 地図から選ぶ:
 * Moving or zooming the map never changes the selection; a tap (click) selects a point and moves the marker;
 * nothing is sent anywhere until 「この地点を調べる」 — then onConfirm(lat, lon) gets the coordinate text
 * (HereRiskView.mapCoordinate: 6 fraction digits, exactly as shown). When the background cannot be loaded the
 * map refuses selection (a blank map is never presented as a usable one); typed coordinates still work.
 * No coordinate or name is logged; saved place names never reach the map or the tile provider.
 */
(function () {
  "use strict";

  // ---- synthetic hazard zones (Phase UI-3C): made here, only for a `mode: sample` answer. Any other answer gets the
  // official zones (Phase MAP-1C, zones.js) or none: never these in their place. Rings are [east, north] metres from the asked point (the
  // shapes of the design reference); every feature says `synthetic: true`. One entry per source: never merged.
  const METRES_PER_DEGREE = 111320;
  const SYNTHETIC_SOURCES = [
    { hazard: "flood", legend: "洪水：原典A（実線）", rings: [[[-800,200],[-571,185],[-396,164],[-266,137],[-170,108],[-98,80],[-40,55],[12,33],[59,10],[101,-17],[141,-52],[181,-99],[220,-160],[170,-220],[126,-166],[85,-125],[45,-94],[5,-72],[-36,-59],[-80,-52],[-126,-41],[-182,-20],[-264,8],[-384,40],[-558,72],[-800,100]]] },
    { hazard: "flood", legend: "洪水：原典B（破線）原典ごとに重ねて表示", rings: [[[-220,100],[-162,84],[-109,65],[-60,45],[-14,23],[29,1],[70,-20],[106,-41],[136,-64],[163,-89],[187,-116],[212,-147],[240,-180],[190,-260],[146,-214],[103,-175],[60,-142],[17,-117],[-26,-98],[-70,-85],[-110,-72],[-143,-53],[-171,-30],[-197,-6],[-222,17],[-250,38]]] },
    { hazard: "tsunami", legend: "津波（斜線）", rings: [[[70,-600],[109,-464],[166,-356],[251,-271],[377,-207],[556,-161],[800,-130],[800,-60],[629,-73],[476,-94],[345,-122],[237,-159],[155,-205],[100,-260],[20,-600]]] },
    { hazard: "storm_surge", legend: "高潮（点）", rings: [[[30,-600],[58,-448],[91,-330],[131,-240],[179,-173],[235,-125],[300,-90],[800,-30],[800,30],[627,19],[471,-4],[334,-36],[219,-76],[130,-121],[70,-170],[-20,-600]]] },
    { hazard: "landslide", legend: "土砂災害（塗り）", rings: [
      [[-360,290],[-326,293],[-296,289],[-270,279],[-251,262],[-241,241],[-240,215],[-250,196],[-266,184],[-288,179],[-312,180],[-335,187],[-355,200],[-366,214],[-373,230],[-376,247],[-375,263],[-370,278]],
      [[-200,270],[-179,271],[-160,267],[-146,257],[-137,243],[-134,226],[-138,208],[-147,197],[-159,192],[-172,192],[-186,196],[-197,206],[-204,220],[-207,230],[-208,240],[-209,249],[-208,257],[-205,264]]] },
  ];

  /* -> [{hazard, legend, order (0 = the hazard's first source), data: GeoJSON}]; [] unless the answer is a sample */
  function syntheticZones(mode, lat, lon) {
    if (mode !== "sample") return [];
    const perLon = METRES_PER_DEGREE * Math.max(Math.cos(lat * Math.PI / 180), 0.01);
    const at = ([east, north]) => [lon + east / perLon, lat + north / METRES_PER_DEGREE];
    return SYNTHETIC_SOURCES.map((s, i) => ({
      hazard: s.hazard, legend: s.legend, order: SYNTHETIC_SOURCES.slice(0, i).filter((x) => x.hazard === s.hazard).length,
      data: { type: "FeatureCollection", features: s.rings.map((ring) => ({ type: "Feature", properties: { synthetic: true },
        geometry: { type: "Polygon", coordinates: [[...ring, ring[0]].map(at)] } })) } }));
  }
  if (typeof module !== "undefined" && module.exports) { module.exports = { syntheticZones }; return; }   // node --test

  const V = window.HereRiskView;
  const Z = window.HereRiskZones;
  const $ = (id) => document.getElementById(id);
  const LEAFLET_JS = "/vendor/leaflet-1.9.4/leaflet.js";
  const LEAFLET_CSS = "/vendor/leaflet-1.9.4/leaflet.css";
  const TILE_URL = "https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png";
  const TILE_ATTRIBUTION = '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener noreferrer">地理院タイル</a>';
  const JAPAN = [[20.0, 122.0], [46.5, 154.5]];          // GSI 標準地図 ZL5-18 covers Japan and its surroundings
  const TILE_TIMEOUT_MS = 12000;
  let loading = null;         // the Leaflet load (once)
  let map = null, marker = null;
  let selected = null;        // {lat, lon}: the temporary selection (text), null until a tap
  let onConfirm = null;
  let returnFocus = null;     // the control that opened the map: focused again when the map closes
  let tileState = "loading";  // loading / ok / partial / failed
  const selectable = () => tileState === "ok" || tileState === "partial";   // only on a loaded background

  function loadLeaflet() {
    if (window.L) return Promise.resolve();
    if (loading) return loading;
    loading = new Promise((resolve, reject) => {
      const css = document.createElement("link");
      css.rel = "stylesheet";
      css.href = LEAFLET_CSS;
      document.head.append(css);
      const js = document.createElement("script");
      js.src = LEAFLET_JS;
      js.onload = () => (window.L ? resolve() : reject(new Error("leaflet")));
      js.onerror = () => reject(new Error("leaflet"));
      document.head.append(js);
    }).catch((e) => { loading = null; throw e; });
    return loading;
  }

  /* The background tiles of one map. A view's tiles: all failed -> failed; some failed -> partial; none -> ok. */
  function addBackground(target, onState) {
    let state = "loading", counts = { loaded: 0, failed: 0 }, timer = null;
    const set = (next) => { state = next; onState(next); };
    target.attributionControl.setPrefix('<a href="https://leafletjs.com" target="_blank" rel="noopener noreferrer">Leaflet</a>');
    const tiles = window.L.tileLayer(TILE_URL, { minZoom: 5, maxZoom: 18, attribution: TILE_ATTRIBUTION, crossOrigin: false,
                                                 referrerPolicy: "no-referrer", keepBuffer: 1 });
    tiles.on("loading", () => {
      counts = { loaded: 0, failed: 0 };
      if (state !== "ok" && state !== "partial") set("loading");
      clearTimeout(timer);
      timer = setTimeout(() => { if (counts.loaded === 0) set("failed"); }, TILE_TIMEOUT_MS);
    });
    tiles.on("tileload", () => { counts.loaded++; if (state === "failed") set("partial"); });
    tiles.on("tileerror", () => { counts.failed++; });
    tiles.on("load", () => {
      clearTimeout(timer);
      set(counts.failed === 0 ? "ok" : counts.loaded === 0 ? "failed" : "partial");
    });
    tiles.addTo(target);
  }

  function showSelection() {
    const box = $("map-selected");
    if (selected) {
      box.textContent = `${selected.lat}, ${selected.lon}`;
      box.classList.remove("empty");
    } else {
      box.textContent = tileState === "failed" ? "背景地図がないため、地図では選べません"
        : tileState === "loading" ? "背景地図を読み込んでいます…" : "地図をタップして地点を選んでください";
      box.classList.add("empty");
    }
    $("map-confirm").disabled = !selected || !selectable();
    $("map-center").disabled = !map || !selectable();
  }

  function setTileState(state) {
    tileState = state;
    const msg = $("map-tiles-msg");
    const frame = $("map-frame");
    frame.classList.toggle("failed", state === "failed");
    if (state === "failed") {
      msg.className = "hr-banner err";
      msg.textContent = "背景地図を読み込めませんでした（地図タイルの取得に失敗）。地図上では正確に地点を選べないため、地図での選択を止めています。「座標で指定」から入力してください。";
      select(null);
    } else if (state === "partial") {
      msg.className = "hr-banner info";
      msg.textContent = "背景地図の一部を読み込めませんでした。表示されている範囲で地点を確かめてから選んでください。";
    } else {
      msg.className = "hr-banner";
      msg.textContent = "";
    }
    msg.hidden = !msg.textContent;
    showSelection();
  }

  function select(latlng) {
    if (!latlng) {
      selected = null;
      if (marker) { marker.remove(); marker = null; }
      showSelection();
      return;
    }
    const c = V.mapCoordinate(latlng.lat, latlng.lng);
    if (!c) return;
    selected = c;
    const at = [Number(c.lat), Number(c.lon)];
    if (!marker) {
      // the selected-point marker; a GPS position marker (later phases) gets its own class
      marker = window.L.marker(at, { icon: window.L.divIcon({ className: "hr-map-pin hr-map-pin-selected", html: "", iconSize: [28, 38], iconAnchor: [14, 38] }),
                                     keyboard: false, interactive: false, title: "選択した地点" }).addTo(map);
    } else {
      marker.setLatLng(at);
    }
    showSelection();
  }

  function build() {
    const L = window.L;
    map = L.map("map", { minZoom: 5, maxZoom: 18, maxBounds: JAPAN, maxBoundsViscosity: 0.8, zoomControl: true,
                         keyboard: true, tap: true, attributionControl: true });
    addBackground(map, setTileState);
    map.on("click", (e) => { if (selectable()) select(e.latlng); });   // a tap; a drag or zoom is not a click
    map.getContainer().setAttribute("aria-label", "地図。矢印キーで移動、＋と−で拡大・縮小、「地図の中心を選ぶ」で中心を選びます");
  }

  function close() {
    const dlg = $("map-dialog");
    if (dlg.open) dlg.close();
  }

  /* open({lat, lon, zoom}, onConfirm): the map centred there (the current answer's point, a typed point or a
   * default point -- never the GPS: opening the map asks for no position). */
  async function open(center, confirm, opener) {
    const dlg = $("map-dialog");
    onConfirm = confirm;
    returnFocus = opener || null;
    $("map-load-msg").hidden = true;
    if (!dlg.open) dlg.showModal();
    try {
      await loadLeaflet();
    } catch (_) {
      const m = $("map-load-msg");
      m.textContent = "地図の部品を読み込めませんでした。「座標で指定」から入力してください。";
      m.hidden = false;
      showSelection();
      return;
    }
    if (!map) build();
    selected = null;
    if (marker) { marker.remove(); marker = null; }
    map.invalidateSize();
    map.setView([Number(center.lat), Number(center.lon)], center.zoom || 15, { animate: false });
    showSelection();
    map.getContainer().focus();
  }

  function init() {
    const dlg = $("map-dialog");
    $("map-confirm").addEventListener("click", () => {
      if (!selected || !selectable()) return;
      const point = selected, done = onConfirm;
      close();
      if (done) done(point.lat, point.lon);
    });
    $("map-center").addEventListener("click", () => { if (map && selectable()) select(map.getCenter()); });
    for (const id of ["map-cancel", "map-close"]) $(id).addEventListener("click", close);
    dlg.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); close(); } });   // = キャンセル
    dlg.addEventListener("close", () => {
      selected = null; onConfirm = null;
      if (marker) { marker.remove(); marker = null; }
      if (returnFocus && returnFocus.isConnected) returnFocus.focus();
    });
    showSelection();
  }

  // ---- 周辺のハザードマップ (Phase UI-3C) ---------------------------------------------------------------------
  // A part of the result screen, folded until the user opens it (nothing is loaded before that). It only shows the
  // surroundings of the asked point: moving it changes no result and asks nothing. One Leaflet instance is kept
  // through folding, full screen and new answers. The zones drawn are never the result of the point.
  const SVG = "http://www.w3.org/2000/svg";
  const START_ZOOM = 16;
  const OFF_CENTRE_PX = 24;
  const HINT_MS = 1600;
  const SETTLE_MS = 300;              // after the last move or zoom, before the zones of the new view are asked
  // bottom to top; the marker (Leaflet's markerPane, 600) is above all. Colours name the hazard type, no severity
  const LAYERS = [
    { hazard: "storm_surge", color: "#33357A", weight: 1.6, dash: "2 3", fills: ["url(#u3-pt-surge)"] },
    { hazard: "tsunami", color: "#2852A0", weight: 1.6, dash: null, fills: ["url(#u3-pt-tsunami)"] },
    { hazard: "flood", color: "#1F6E94", weight: 1.8, dash: null, fills: ["rgba(79,169,214,0.30)", "rgba(79,169,214,0.22)"] },
    { hazard: "landslide", color: "#6E4E28", weight: 1.6, dash: null, fills: ["rgba(154,107,60,0.38)"] },
  ];
  const LAYER = Object.fromEntries(LAYERS.map((l) => [l.hazard, l]));
  const paneOf = (hazard) => `u3-${hazard}`;
  const around = { open: false, full: false, point: null, mode: null, map: null, marker: null, view: null, tileState: null,
                   renderers: {}, groups: {}, drawn: new Map(), on: { flood: true, tsunami: true, storm_surge: true, landslide: true },
                   offSources: new Set() };        // data set ids hidden by the user; kept while the page is open, also under a layer that is off
  let settleTimer = null;
  let hintTimer = null, inerted = [], scrollBefore = 0;

  function svgEl(name, attrs, ...children) {
    const e = document.createElementNS(SVG, name);
    for (const [k, v] of Object.entries(attrs)) if (v != null) e.setAttribute(k, String(v));
    e.append(...children);
    return e;
  }

  // a hazard's second and later sources are told apart by a broken line (and a lighter fill where it has one)
  function zoneStyle(hazard, order) {
    const l = LAYER[hazard];
    return { color: l.color, weight: l.weight, dash: order > 0 ? "7 4" : l.dash, fill: l.fills[Math.min(order, l.fills.length - 1)] };
  }

  function patterns() {
    return svgEl("defs", {},
      svgEl("pattern", { id: "u3-pt-tsunami", width: 10, height: 10, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" },
        svgEl("rect", { width: 10, height: 10, fill: "rgba(61,111,196,0.16)" }),
        svgEl("line", { x1: 0, y1: 0, x2: 0, y2: 10, stroke: "#2852A0", "stroke-width": 2.2, "stroke-opacity": 0.55 })),
      svgEl("pattern", { id: "u3-pt-surge", width: 9, height: 9, patternUnits: "userSpaceOnUse" },
        svgEl("rect", { width: 9, height: 9, fill: "rgba(51,53,122,0.14)" }),
        svgEl("circle", { cx: 4.5, cy: 4.5, r: 1.7, fill: "#33357A", "fill-opacity": 0.65 })));
  }

  function aroundMessage(text, err) {
    const m = $("around-msg");
    m.className = "hr-banner u3-mmsg " + (err ? "err" : "info");
    m.textContent = text;
    m.hidden = !text;
  }

  function aroundTiles(state) {
    around.tileState = state;
    if (state === "failed") aroundMessage("背景地図を読み込めませんでした（地図タイルの取得に失敗）。判定結果には影響しません。", true);
    else if (state === "partial") aroundMessage("背景地図の一部を読み込めませんでした。", false);
    else aroundMessage(state === "loading" ? "背景地図を読み込んでいます…" : "", false);
  }

  const aroundShown = () => around.open && !$("around").hidden;
  const pointLatLng = () => [Number(around.point.lat), Number(around.point.lon)];

  // the centre and zoom are taken before the frame is hidden or resized and put back after it (a hidden map has no size)
  function keepView() {
    if (around.map && aroundShown()) around.view = { center: around.map.getCenter(), zoom: around.map.getZoom() };
  }
  function restoreView() {
    if (!around.map || !aroundShown()) return;
    around.map.invalidateSize({ pan: false, animate: false });
    around.map.setView(around.view.center, around.view.zoom, { animate: false });
  }

  function showRecenter() {
    const m = around.map;
    $("around-recenter").hidden = m.latLngToContainerPoint(pointLatLng()).distanceTo(m.getSize().divideBy(2)) < OFF_CENTRE_PX;
  }

  function buildAround() {
    const L = window.L;
    const m = around.map = L.map("around-map", { minZoom: 5, maxZoom: 18, zoomControl: false, scrollWheelZoom: around.full,
                                                 dragging: around.full, touchZoom: true, keyboard: true });
    L.control.zoom({ position: "bottomright", zoomInTitle: "拡大", zoomOutTitle: "縮小" }).addTo(m);
    addBackground(m, aroundTiles);
    m.on("move zoomend resize", showRecenter);
    m.setView(around.view.center, around.view.zoom, { animate: false });
    for (const l of LAYERS) {
      m.createPane(paneOf(l.hazard));                    // its z-index: app.css
      around.renderers[l.hazard] = L.svg({ pane: paneOf(l.hazard) }).addTo(m);
    }
    // the official zones: one pane per source (sourcePane), in the order of their ids, whichever answer comes first;
    // inside it one drawing per class, in the source's order. Depths of two sources are never compared. The lines of
    // pending geometries (no area) are above them
    m.createPane("u3-flood-zones");
    m.createPane("u3-flood-pending");
    m.on("move", () => { if (real() && aroundShown()) loader.moved(presentView()); });
    m.on("moveend", () => { clearTimeout(settleTimer); settleTimer = setTimeout(updateZones, SETTLE_MS); });
    m.getPane(paneOf("storm_surge")).querySelector("svg").prepend(patterns());
    const label = document.createElement("span");
    label.className = "u3-pin-label";
    label.textContent = "判定地点";
    around.marker = L.marker(pointLatLng(), { icon: L.divIcon({ className: "hr-map-pin hr-map-pin-selected", html: label, iconSize: [28, 38], iconAnchor: [14, 38] }),
                                              keyboard: false, interactive: false }).addTo(m);
    const box = m.getContainer();
    box.setAttribute("aria-label", "周辺の地図。矢印キーで移動、＋と−で拡大・縮小");
    // in the page: a mouse drags the map, one finger scrolls the page (two fingers move and zoom the map: Leaflet's
    // touchZoom follows the middle of the two). Decided by the pointer in use, before Leaflet sees the press
    const byPointer = (e) => { if (!around.full) m.dragging[e.pointerType === "touch" ? "disable" : "enable"](); };
    box.addEventListener("pointerover", byPointer, true);
    box.addEventListener("pointerdown", byPointer, true);
    box.addEventListener("touchstart", (e) => {
      if (!around.full && !e.target.closest(".leaflet-control")) showHint(e.touches.length === 1);
    }, { capture: true, passive: true });
  }

  function showHint(on) {
    clearTimeout(hintTimer);
    $("around-hint").hidden = !on;
    if (on) hintTimer = setTimeout(() => { $("around-hint").hidden = true; }, HINT_MS);
  }

  // ---- the official zones (zones.js asks; this part draws and tells)
  const real = () => around.mode !== null && around.mode !== "sample";
  const HAZARD = "flood";                                // the one whose official zones are shown so far (Z.LABELS)
  const loader = Z.createLoader(HAZARD, Z.get, zoneChanged, () => tellZones());
  const isOn = (source) => around.on[source.hazard] && !around.offSources.has(source.dataset);
  const present = () => loader.entries.filter((e) => e.present);
  const before = (a, b) => a < b;                        // data set ids: a fixed order without a meaning, no ranking
  // sources are told apart by their line; each keeps the one it got first while the page is open (after four: again)
  const LINES = [{ text: "実線", dash: null, weight: 0.7 }, { text: "破線", dash: "5 3", weight: 1 }, { text: "点線", dash: "1 3", weight: 1.2 }, { text: "一点鎖線", dash: "9 3 2 3", weight: 1 }];
  const lineOf = (source) => LINES[sourceRows.get(source.dataset).order % LINES.length];
  function sourcePane(source) {
    const name = `u3-src-${source.dataset}`;
    if (!around.map.getPane(name)) {
      const all = around.map.getPane("u3-flood-zones"), pane = around.map.createPane(name, all);
      pane.dataset.source = source.dataset;
      all.insertBefore(pane, [...all.children].find((p) => p !== pane && before(source.dataset, p.dataset.source)) || null);
    }
    return name;
  }

  function presentView() {
    const b = around.map.getBounds(), size = around.map.getSize();
    return { west: b.getWest(), south: b.getSouth(), east: b.getEast(), north: b.getNorth(), width: size.x, height: size.y, zoom: around.map.getZoom() };
  }
  function updateZones() {
    if (around.map && real()) loader.update(aroundShown() && around.on[HAZARD] ? presentView() : null, isOn);
  }

  function zoneRenderer(key, pane) {
    return around.renderers[key] = around.renderers[key] || window.L.svg({ pane });
  }
  const PENDING_LINE = { color: "#8A4A0B", weight: 1.2, dashArray: "3 3", fill: false };
  function zoneLayer(source, data) {
    const edge = { color: "#1F6E94", weight: lineOf(source).weight, dashArray: lineOf(source).dash };
    const classes = Z.classesOf(data.dataset);
    const renderer = (i) => zoneRenderer(`${source.dataset}-${i}`, sourcePane(source));
    classes.forEach((_, i) => renderer(i).addTo(around.map));     // created in the order of the classes
    return window.L.geoJSON(data.features, { interactive: false, smoothFactor: 0, style: (f) => {
      if (f.properties.display !== "area") return { ...PENDING_LINE, renderer: zoneRenderer("pending", "u3-flood-pending") };
      const i = Z.classIndex(data.dataset, f);
      return { ...edge, fillColor: classes[i].fill, fillOpacity: 1, renderer: renderer(i) };
    } });
  }

  function zoneChanged(entry) {
    const { source, result } = entry;
    sourceRow(source);
    const features = result && result.data && result.data.features;
    const old = around.drawn.get(source.dataset);
    if (!old || old.features !== features) {
      if (old) old.layer.remove();
      around.drawn.delete(source.dataset);
      if (features) {
        const t = performance.now(), layer = zoneLayer(source, result.data);
        if (isOn(source)) layer.addTo(around.map);
        around.drawn.set(source.dataset, { source, features, layer, ms: performance.now() - t });
      }
    }
    tellZones();
  }

  // one row per source, made when it is first listed (the focus stays on a checkbox that is used): shown or not, and
  // its state in words. A source that is not listed for the view keeps its row, hidden, and its setting
  const sourceRows = new Map();
  function sourceRow(source) {
    if (sourceRows.has(source.dataset)) return;
    const order = sourceRows.size, part = (tag, cls, text) => { const x = document.createElement(tag); x.className = cls; x.textContent = text; return x; };
    const row = part("div", "u3-zn", ""), pick = part("label", "u3-zn-pick", ""), box = document.createElement("input"), name = document.createElement("span");
    row.dataset.dataset = source.dataset;
    box.type = "checkbox";
    box.checked = !around.offSources.has(source.dataset);
    box.addEventListener("change", () => { around.offSources[box.checked ? "delete" : "add"](source.dataset); showDrawn(); });
    name.append(source.organization, part("small", "", source.title));
    const words = document.createElement("div"), again = part("button", "hr-btn hr-btn-sm", "再試行");
    words.setAttribute("role", "status");
    again.type = "button";
    again.addEventListener("click", updateZones);
    sourceRows.set(source.dataset, { row, words, again, order });
    pick.append(box, name, sourceLine(source));
    row.append(pick, words, again);
    const rows = $("around-zones");
    rows.insertBefore(row, [...rows.querySelectorAll(".u3-zn")].find((x) => before(source.dataset, x.dataset.dataset)) || null);
  }
  const sourceLine = (source) => svgEl("svg", { viewBox: "0 0 34 16", "aria-hidden": "true" }, svgEl("line", { x1: 1, y1: 8, x2: 33, y2: 8,
    stroke: "#1F6E94", "stroke-width": 2, "stroke-dasharray": lineOf(source).dash }));

  /* after a checkbox or the layer's button: what is already here is shown or hidden; asked only if the view needs it */
  function showDrawn() {
    for (const d of around.drawn.values()) if (isOn(d.source)) d.layer.addTo(around.map); else d.layer.remove();
    updateZones();
    tellZones();
  }

  function tellZones() {
    const shown = real() && zonesConfigured();
    const ROW = { unknown: "warn", too_wide: "warn", not_prepared: "na", nothing: "na", off: "na", busy: "err", failed: "err", region: "err", unavailable: "err" };
    const say = (words, lines) => {                        // unchanged words are not read out again
      if ([...words.children].map((x) => x.textContent).join("\n") === lines.join("\n")) return;
      words.replaceChildren(...lines.map((t) => { const l = document.createElement("div"); l.textContent = t; return l; }));
    };
    const l = (around.on[HAZARD] && Z.describeList(loader.list, loader.entries)) || { kind: "", lines: [], retry: false };
    const top = $("around-list");
    top.className = `u3-zlist ${ROW[l.kind] || ""}`;
    top.dataset.kind = l.kind;
    top.hidden = !shown || !l.lines.length;
    say($("around-list-words"), l.lines);
    $("around-list-again").hidden = !l.retry;
    for (const e of loader.entries) {
      const { row, words, again } = sourceRows.get(e.source.dataset);
      row.hidden = !e.present;
      const d = isOn(e.source) ? Z.describe(e) || { kind: "", lines: [], retry: false } : { kind: "off", lines: ["表示をOFFにしています。"], retry: false };
      row.className = `u3-zn ${ROW[d.kind] || ""}`;
      row.dataset.kind = d.kind;
      say(words, d.lines);
      again.hidden = !d.retry;
    }
    const entries = shown ? present().filter((e) => isOn(e.source)) : [];
    $("around-zones").hidden = !shown || !around.on[HAZARD] || !present().length;
    $("around-off").hidden = !shown || entries.length > 0 || (around.on[HAZARD] && !present().length);
    $("around-off").textContent = $("around-off").hidden ? "" : `${Z.LABELS[HAZARD]}区域の表示をすべてOFFにしています。区域がないという意味でも、安全という意味でもありません。`;
    const answers = [...entries.map((e) => e.result && e.result.data), shown && around.on[HAZARD] && loader.list.result && loader.list.result.data].filter(Boolean);
    const said = (f) => [...new Set(answers.map(f).filter(Boolean))].map((t) => { const l = document.createElement("div"); l.textContent = t; return l; });
    $("around-cite").replaceChildren(...said((d) => d.dataset && d.dataset.attribution && `出典：${d.dataset.attribution.text}`), ...said((d) => d.notice), ...said((d) => d.data_use_notice));
    $("around-cite").hidden = !answers.length;
    drawLegend(shown ? present() : []);
    layerControls();
  }

  function legendRow(text, paint) {
    const row = document.createElement("div");
    row.className = "u3-lg";
    row.append(svgEl("svg", { viewBox: "0 0 34 16", "aria-hidden": "true" }, svgEl("rect", { x: 1, y: 2, width: 32, height: 12, rx: 2, ...paint })),
      document.createTextNode(text));
    return row;
  }
  /* sample: one row per synthetic source; real: the classes of each table in use, the lines of the sources, pending */
  function drawLegend(entries) {
    const tables = new Map();
    for (const e of entries) {
      const d = e.result && e.result.data ? e.result.data.dataset : e.info.dataset, c = d.classification;
      if (c) tables.set(`${c.scheme_id} ${c.scheme_version}`, d);
    }
    const rows = !real() ? syntheticZones("sample", 0, 0).map((z) => {
      const s = zoneStyle(z.hazard, z.order);
      return legendRow(z.legend, { fill: s.fill, stroke: s.color, "stroke-width": s.weight, "stroke-dasharray": s.dash });
    }) : !tables.size ? [] : [
      ...[...tables.values()].flatMap((d) => Z.classesOf(d)).filter((c, i, all) => c.code !== null || i === all.length - 1).map((c) => legendRow(c.code === null ? c.label : `浸水深 ${c.label}`, { fill: c.fill, "fill-opacity": 0.62, stroke: "#1F6E94", "stroke-width": 0.7 })),
      legendNote("色は原典の浸水深区分です。重なった区域は出典ごとに表示を切り替えて確認できます。"),
      ...entries.map((e) => [e.source, lineOf(e.source)]).map(([x, line]) => legendRow(`${x.name}（${line.text}）`, { fill: "none", stroke: "#1F6E94", "stroke-width": 1.4, "stroke-dasharray": line.dash })),
      legendRow("判定保留（輪郭線だけ。区域の内外は確認できません）", { fill: "none", stroke: PENDING_LINE.color, "stroke-width": PENDING_LINE.weight, "stroke-dasharray": PENDING_LINE.dashArray }),
      legendNote("重ね順：同じ出典の中では浸水深の大きい区分が上です。出典どうしは決まった順（上の一覧で後のものが上）で、深さや正確さの順ではありません。"),
    ];
    if (real() && !tables.size) rows.push(legendNote("区域を取得すると、凡例を表示します。"));
    $("around-legend").querySelector(".u3-lg-sample").hidden = real();
    for (const old of $("around-legend").querySelectorAll(".u3-lg,.u3-lg-note")) old.remove();
    $("around-legend").prepend(...rows);
  }
  function legendNote(text) {
    const n = document.createElement("div");
    n.className = "u3-lg-note";
    n.textContent = text;
    return n;
  }

  const zonesConfigured = () => !(loader.list.result && loader.list.result.kind === "not_configured");

  function drawZones() {
    for (const g of Object.values(around.groups)) g.remove();
    around.groups = {};
    clearTimeout(settleTimer);
    if (real()) updateZones(); else loader.clear();
    for (const z of syntheticZones(around.mode, ...pointLatLng())) {
      const s = zoneStyle(z.hazard, z.order);
      const layer = window.L.geoJSON(z.data, { renderer: around.renderers[z.hazard], interactive: false,
        style: { color: s.color, weight: s.weight, dashArray: s.dash, fillColor: s.fill, fillOpacity: 1 } });
      (around.groups[z.hazard] = around.groups[z.hazard] || window.L.layerGroup()).addLayer(layer);
    }
    for (const [hazard, g] of Object.entries(around.groups)) if (around.on[hazard]) g.addTo(around.map);
  }

  async function openAround() {
    aroundMessage("地図を読み込んでいます…", false);
    try {
      await loadLeaflet();
    } catch (_) {
      aroundMessage("地図の部品を読み込めませんでした。判定結果には影響しません。", true);
      return;
    }
    if (!aroundShown() || around.map) return;      // folded or asked again while loading: built when it is next shown
    buildAround();
    drawZones();
  }

  function showAroundMap() {
    if (around.map) { restoreView(); updateZones(); } else openAround();
  }

  function layerControls() {
    const sample = around.mode === "sample";
    const zones = sample || zonesConfigured();
    $("around-layers").hidden = !zones;
    $("around-none").hidden = sample;
    $("around-none").textContent = zones ? "津波・高潮・土砂災害の区域の表示は準備中です。" : "ハザードの区域の表示は準備中です。地図には判定地点だけを表示しています。";
    $("around-legend").hidden = !zones || $("around-legend-btn").getAttribute("aria-expanded") !== "true";
    for (const b of $("around-layers").querySelectorAll(".u3-ly")) {
      b.setAttribute("aria-pressed", String(around.on[b.dataset.hazard]));
      b.classList.toggle("on", around.on[b.dataset.hazard]);
      b.hidden = !sample && b.dataset.hazard !== HAZARD;
    }
    $("around-badge").hidden = !sample || !Object.values(around.on).includes(true);
  }

  function toggleLayer(hazard) {
    around.on[hazard] = !around.on[hazard];
    const g = around.groups[hazard];
    if (g) { if (around.on[hazard]) g.addTo(around.map); else g.remove(); }
    if (real()) showDrawn();
    layerControls();
  }

  function setOpen(open) {
    keepView();
    around.open = open;
    $("around-body").hidden = !open;
    $("around-toggle").setAttribute("aria-expanded", String(open));
    $("around-toggle").querySelector("span").textContent = open ? "折りたたむ" : "表示する";
    if (open) showAroundMap(); else updateZones();          // folded: a request under way is given up
  }

  function setFull(full) {
    const sec = $("around");
    keepView();
    if (full) scrollBefore = window.scrollY;
    around.full = full;
    sec.classList.toggle("fs", full);
    document.documentElement.classList.toggle("u3-lock", full);
    $("around-name").textContent = full ? "周辺のハザードマップ（全画面）" : "周辺のハザードマップ";
    $("around-toggle").hidden = full;
    $("around-close").hidden = !full;
    $("around-full").hidden = full;
    showHint(false);
    if (full) {
      sec.setAttribute("role", "dialog");
      sec.setAttribute("aria-modal", "true");
      for (let node = sec; node !== document.body; node = node.parentElement) {
        for (const other of node.parentElement.children) {
          if (other !== node && other instanceof HTMLElement && !other.inert) { other.inert = true; inerted.push(other); }
        }
      }
    } else {
      sec.removeAttribute("role");
      sec.removeAttribute("aria-modal");
      for (const other of inerted) other.inert = false;
      inerted = [];
      window.scrollTo({ top: scrollBefore, behavior: "instant" });
    }
    if (around.map) {
      for (const h of [around.map.dragging, around.map.scrollWheelZoom]) h[full ? "enable" : "disable"]();
      restoreView();
      updateZones();
    }
    $(full ? "around-close" : "around-full").focus({ preventScroll: true });
  }

  /* An answer is on screen: its point (the text sent) and the API's `mode`. Folded or open stays as it was. */
  function showAround(point, mode) {
    around.point = point;
    around.mode = mode;
    around.view = { center: pointLatLng(), zoom: around.view ? around.view.zoom : START_ZOOM };
    $("around").hidden = false;
    if (around.map) around.marker.setLatLng(pointLatLng());
    if (around.map && around.open) restoreView();
    if (around.map) drawZones(); else if (around.open) openAround();
    tellZones();
  }

  function hideAround() {
    keepView();
    $("around").hidden = true;
    updateZones();
  }

  function initAround() {
    $("around-list-again").addEventListener("click", updateZones);
    $("around-toggle").addEventListener("click", () => setOpen(!around.open));
    $("around-full").addEventListener("click", () => setFull(true));
    $("around-close").addEventListener("click", () => setFull(false));
    document.addEventListener("keydown", (e) => { if (around.full && e.key === "Escape") { e.preventDefault(); setFull(false); } });
    $("around-recenter").addEventListener("click", () => {
      around.map.setView(pointLatLng(), around.map.getZoom(), { animate: false });
      around.map.getContainer().focus({ preventScroll: true });       // the button is gone now
    });
    for (const b of $("around-layers").querySelectorAll(".u3-ly")) b.addEventListener("click", () => toggleLayer(b.dataset.hazard));
    $("around-legend-btn").addEventListener("click", (e) => {
      e.currentTarget.setAttribute("aria-expanded", String(e.currentTarget.getAttribute("aria-expanded") !== "true"));
      layerControls();
    });
  }

  document.addEventListener("DOMContentLoaded", () => { init(); initAround(); });
  // for the browser checks (tests/ui): read-only state
  window.HereRiskMap = { open, close, state: () => ({ loaded: !!map, tileState, selected,
    center: map ? map.getCenter() : null, zoom: map ? map.getZoom() : null,
    pointToLatLng: (x, y) => (map ? map.containerPointToLatLng([x, y]) : null) }),
    around: { show: showAround, hide: hideAround, state: () => ({ loaded: !!around.map, open: around.open, full: around.full,
      tileState: around.tileState, center: around.map && around.map.getCenter(), zoom: around.map && around.map.getZoom(),
      list: { loading: loader.list.loading, kind: loader.list.result && loader.list.result.kind }, queue: loader.gate.counts(),
      zones: present().map((e) => ({ dataset: e.source.dataset, loading: e.loading, kind: e.result && e.result.kind, request: e.request,
        counts: (e.result && e.result.data && e.result.data.counts) || null,
        drawMs: around.drawn.has(e.source.dataset) ? around.drawn.get(e.source.dataset).ms : null })),
      layers: Object.keys(around.groups).filter((h) => around.map.hasLayer(around.groups[h])) }) } };
})();

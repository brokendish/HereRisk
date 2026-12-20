/*
 * HereRisk UI: the two maps, 「地図から選ぶ」 (a helper dialog, Phase UI-3B) and 「周辺のハザードマップ」 (a part of the
 * result screen, Phase UI-3C / UI-4A; second half of this file). Leaflet 1.9.4 (vendored, /vendor/leaflet-1.9.4/,
 * BSD-2-Clause) is loaded with the page, as the surroundings map is always shown (Phase UI-4A, D2): opening the page
 * asks for background tiles. Background: GSI 地理院タイル 標準地図 (TILE_URL; images only, attribution shown; the page keeps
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
    const tiles = window.L.tileLayer(TILE_URL, { minZoom: 4, minNativeZoom: 5, maxZoom: 18, attribution: TILE_ATTRIBUTION, crossOrigin: false,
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
  // A part of the result screen, always shown (Phase UI-4A): all of Japan without zones until there is a point, then the
  // surroundings of the point. Moving, zooming or resizing it changes no result and asks nothing; holding it for half a
  // second asks for the point held. One Leaflet instance is kept through the heights, full screen and new answers. The
  // zones drawn are never the result of the point.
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
  const MAIN_ISLANDS = [[30.9, 129.4], [45.6, 145.9]];      // Hokkaido, Honshu, Shikoku, Kyushu: the view before any point
  const PRESS = { ms: 500, slack: 10, minZoom: 10 };         // a press is held this long, moves less than this, not on a coarser map
  const TIP_MS = 2600;
  const around = { full: false, height: "m", point: null, label: "", current: null, isCurrent: false, dots: null, japan: true, beforePermission: false,
                   waiting: false, moving: false, pressed: false, press: null, handlers: {}, asking: null, asked: null, mode: null, map: null, view: null, tileState: null,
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
        svgEl("circle", { cx: 4.5, cy: 4.5, r: 1.7, fill: "#33357A", "fill-opacity": 0.65 })),
      // the official tsunami zones: lines only, white and blue, to be seen on every class colour of both hazards
      svgEl("pattern", { id: "u3-pt-hatch", width: 9, height: 9, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" },
        svgEl("line", { x1: 4, y1: 0, x2: 4, y2: 9, stroke: "#FFFFFF", "stroke-width": 2.8, "stroke-opacity": 0.8 }),
        svgEl("line", { x1: 4, y1: 0, x2: 4, y2: 9, stroke: "#2852A0", "stroke-width": 1.3 })));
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
    showTip();
  }

  const pointLatLng = () => [Number(around.point.lat), Number(around.point.lon)];

  // the centre and zoom are taken before the frame is resized and put back after it
  function keepView() {
    if (around.map) around.view = { center: around.map.getCenter(), zoom: around.map.getZoom() };
  }
  function restoreView() {
    if (!around.map) return;
    around.map.invalidateSize({ pan: false, animate: false });
    if (around.japan) showJapan(); else around.map.setView(around.view.center, around.view.zoom, { animate: false });
  }
  function showJapan() {                                     // between two zoom levels: as large as the frame allows
    const o = around.map.options, snap = o.zoomSnap;
    o.zoomSnap = 0;
    around.map.fitBounds(MAIN_ISLANDS, { animate: false });
    o.zoomSnap = snap;
    around.japan = true;
    showJapanLabel();
  }
  function showJapanLabel() {
    $("around-japan").hidden = !around.japan;
    $("around-japan").textContent = around.beforePermission ? "日本全体（位置情報の許可前）" : "日本全体";
  }

  function showRecenter() {
    const m = around.map;
    $("around-recenter").hidden = !around.point || m.latLngToContainerPoint(pointLatLng()).distanceTo(m.getSize().divideBy(2)) < OFF_CENTRE_PX;
  }

  /* which finger moves the map: one at 「大」 and in full screen, else two (a mouse always drags it) */
  const oneFinger = () => around.full || around.height === "l";
  function applyFingers() {
    $("around").classList.toggle("u4-one", oneFinger());
    if (!around.map) return;
    around.map.dragging[oneFinger() ? "enable" : "disable"]();
    around.map.scrollWheelZoom[around.full ? "enable" : "disable"]();
  }

  // the current position (a dot and its accuracy) and the asked point (a pin), never one for the other
  function drawPoints() {
    const L = window.L, c = around.current;
    if (around.dots) around.dots.remove();
    around.dots = L.layerGroup().addTo(around.map);
    const add = (at, cls, size, anchor, text) => {
      const label = document.createElement("span");
      label.className = "u3-pin-label";
      label.textContent = text;
      around.dots.addLayer(L.marker(at, { icon: L.divIcon({ className: cls, html: label, iconSize: size, iconAnchor: anchor }), keyboard: false, interactive: false }));
    };
    if (c) {
      const at = [Number(c.lat), Number(c.lon)];
      if (c.accuracy > 0) around.dots.addLayer(L.circle(at, { radius: c.accuracy, interactive: false, className: "u4-accuracy", color: "#1A73C8", weight: 1, opacity: 0.5, fillOpacity: 0.12 }));
      add(at, "u4-gps", [18, 18], [9, 9], "現在地");
    }
    if (around.point && !around.isCurrent) add(pointLatLng(), "hr-map-pin hr-map-pin-selected", [28, 38], [14, 38], around.label);
  }

  function buildAround() {
    const L = window.L;
    const m = around.map = L.map("around-map", { minZoom: 4, maxZoom: 18, zoomControl: false, scrollWheelZoom: around.full,
                                                 dragging: oneFinger(), touchZoom: true, keyboard: true, tapHold: false });
    L.control.zoom({ position: "bottomright", zoomInTitle: "拡大", zoomOutTitle: "縮小" }).addTo(m);
    m.attributionControl.setPosition("bottomleft");
    addBackground(m, aroundTiles);
    if (around.point) m.setView(around.view.center, around.view.zoom, { animate: false }); else showJapan();
    m.on("move zoomend resize", showRecenter);
    m.on("resize", () => { if (around.japan) showJapan(); });
    m.on("movestart", () => { around.moving = true; endPress(); });
    m.on("moveend", () => { around.moving = false; if (around.japan && !sameAsJapan()) around.japan = false; showJapanLabel(); showTip(); });
    for (const l of LAYERS) {
      m.createPane(paneOf(l.hazard));                    // its z-index: app.css
      around.renderers[l.hazard] = L.svg({ pane: paneOf(l.hazard) }).addTo(m);
    }
    // the official zones: tsunami, then flood (a fixed order, not of danger), in each one pane per source (sourcePane) in
    // the order of their ids, whichever answer comes first; inside it the classes in their order. Depths of two sources
    // are never compared. Above the fills the tsunami hatching, then the lines of pending geometries (no area)
    m.createPane("u3-official");
    for (const h of [...HAZARDS].reverse()) m.createPane(`u3-${h}-zones`, m.getPane("u3-official"));
    m.createPane("u3-tsunami-hatch");
    for (const h of HAZARDS) m.createPane(`u3-${h}-pending`);
    m.on("move", () => { if (real()) for (const h of HAZARDS) loaders[h].moved(presentView()); });
    m.on("moveend", () => { clearTimeout(settleTimer); settleTimer = setTimeout(updateZones, SETTLE_MS); });
    m.getPane(paneOf("storm_surge")).querySelector("svg").prepend(patterns());
    const box = m.getContainer();
    box.setAttribute("aria-label", "周辺の地図。長押しでその地点を調べます。キーボードでは『地図から選ぶ』を使ってください");
    // in the page: a mouse drags the map, one finger scrolls the page (two fingers move and zoom the map: Leaflet's
    // touchZoom follows the middle of the two). Decided by the pointer in use, before Leaflet sees the press
    const byPointer = (e) => { if (!oneFinger()) m.dragging[e.pointerType === "touch" ? "disable" : "enable"](); };
    box.addEventListener("pointerover", byPointer, true);
    box.addEventListener("pointerdown", byPointer, true);
    // how to move the map is told when one finger moves on it (a still finger is choosing a point)
    let from = null;
    box.addEventListener("touchstart", (e) => {
      from = e.touches.length === 1 && !e.target.closest(".leaflet-control") ? e.touches[0] : null;
      showHint(false);
    }, { capture: true, passive: true });
    box.addEventListener("touchmove", (e) => {
      if (from && !oneFinger() && Math.hypot(e.touches[0].clientX - from.clientX, e.touches[0].clientY - from.clientY) >= PRESS.slack) { from = null; showHint(true); }
    }, { capture: true, passive: true });
    box.addEventListener("pointerdown", startPress, true);
    box.addEventListener("contextmenu", (e) => e.preventDefault());
  }

  // ---- holding the map asks for that point (Phase UI-4A, D3): judged here from pointer events, not by Leaflet's tapHold
  const PRESS_END = ["pointerup", "pointercancel", "blur"];
  function sameAsJapan() { return around.map.getZoom() < 5.5 && around.map.getBounds().contains([38.2, 137.6]); }
  function startPress(e) {
    const moving = around.moving;
    endPress();                                              // a second finger ends the press of the first
    if (!e.isPrimary || e.button !== 0 || moving || e.target.closest(".leaflet-control")) return;
    const m = around.map, at = m.mouseEventToContainerPoint(e), latlng = m.containerPointToLatLng(at);
    const problem = around.tileState === "failed" ? "背景地図を読み込めないため、地図では地点を選べません" : m.getZoom() < PRESS.minZoom ? "地図を拡大してから長押ししてください" : null;
    const press = around.press = { x: e.clientX, y: e.clientY, marks: problem ? null : pressMarks(at, latlng, "そのまま押し続けると、この地点を調べます") };
    press.timer = setTimeout(() => {
      endPress();
      if (problem) { tell(problem); return; }
      const c = V.mapCoordinate(latlng.lat, latlng.lng);
      if (!c) return;
      around.pressed = true;
      around.asked = c;
      around.handlers.press(c.lat, c.lon);
      if (around.waiting) around.asking = pressMarks(m.latLngToContainerPoint(latlng), latlng, "この地点を調べています…", true);
    }, PRESS.ms);
    window.addEventListener("pointermove", movePress, true);
    for (const type of PRESS_END) window.addEventListener(type, onPressEnd, true);
    showTip();
  }
  function movePress(e) {
    const p = around.press;
    if (p && Math.hypot(e.clientX - p.x, e.clientY - p.y) >= PRESS.slack) endPress();
  }
  function onPressEnd(e) { if (e.type !== "blur" || e.target === window) endPress(); }      // not the blur of a field in the page
  function endPress() {
    const p = around.press;
    if (!p) return;
    around.press = null;
    clearTimeout(p.timer);
    if (p.marks) p.marks.remove();
    window.removeEventListener("pointermove", movePress, true);
    for (const type of PRESS_END) window.removeEventListener(type, onPressEnd, true);
    showTip();
  }
  /* the ring at the point (it fills in PRESS.ms: app.css) and its words, kept inside the frame */
  function pressMarks(at, latlng, words, full = false) {
    const L = window.L, m = around.map, size = m.getSize(), half = 142;
    const circle = (cls, more) => svgEl("circle", { class: cls, cx: 32, cy: 32, r: 26, ...more });
    const ring = svgEl("svg", { viewBox: "0 0 64 64", "aria-hidden": "true" }, circle("u4-ring-bg"), circle(full ? "u4-ring full" : "u4-ring", { transform: "rotate(-90 32 32)" }), svgEl("circle", { cx: 32, cy: 32, r: 4 }));
    const text = document.createElement("span");
    text.textContent = words;
    const mark = (where, cls, html, box) => L.marker(where, { icon: L.divIcon({ className: cls, html, iconSize: box, iconAnchor: [box[0] / 2, box[1] / 2] }), keyboard: false, interactive: false, zIndexOffset: 1000 });
    // not under the buttons at the right, nor over those at the bottom
    const x = Math.max(Math.min(at.x, size.x - 64 - half), half), y = at.y + 52 > size.y - 106 ? at.y - 52 : at.y + 52;
    return L.layerGroup([mark(latlng, "u4-press", ring, [64, 64]), mark(m.containerPointToLatLng([x, y]), "u4-press-label", text, [half * 2 - 8, 28])]).addTo(m);
  }

  let tipTimer = null;
  function tell(text) {
    clearTimeout(tipTimer);
    $("around-press-msg").textContent = text;
    $("around-press-msg").hidden = !text;
    if (text) tipTimer = setTimeout(() => tell(""), TIP_MS);
    showTip();
  }
  /* 「長押しすると…」: until a point was chosen that way, only where it works, and not over something else */
  function showTip() {
    $("around-tip").hidden = around.pressed || around.waiting || !!around.press || !$("around-press-msg").hidden || $("around").classList.contains("u4-panel-open") ||
      !around.map || !["ok", "partial"].includes(around.tileState) || around.map.getZoom() < PRESS.minZoom;
  }

  function showHint(on) {
    clearTimeout(hintTimer);
    $("around-hint").hidden = !on;
    if (on) hintTimer = setTimeout(() => { $("around-hint").hidden = true; }, HINT_MS);
  }

  // ---- the official zones (zones.js asks; this part draws and tells)
  const real = () => around.mode !== null && around.mode !== "sample";
  const HAZARDS = Object.keys(Z.LABELS);                 // those whose official zones are shown so far, as listed on the page
  const EDGE = { flood: "#1F6E94", tsunami: "#2852A0" };
  // each hazard has its own list, entries and failures; the requests of all of them share one queue
  const gate = Z.createGate(Z.MAX_AT_ONCE);
  const loaders = Object.fromEntries(HAZARDS.map((h) => [h, Z.createLoader(h, Z.get, zoneChanged, () => tellZones(), gate)]));
  const isOn = (source) => around.on[source.hazard] && !around.offSources.has(source.dataset);
  const present = (hazard) => loaders[hazard].entries.filter((e) => e.present);
  const before = (a, b) => a < b;                        // data set ids: a fixed order without a meaning, no ranking
  // sources are told apart by their line; each keeps the one it got first while the page is open (after four: again)
  const LINES = [{ text: "実線", dash: null, weight: 0.7 }, { text: "破線", dash: "5 3", weight: 1 }, { text: "点線", dash: "1 3", weight: 1.2 }, { text: "一点鎖線", dash: "9 3 2 3", weight: 1 }];
  const lineOf = (source) => LINES[sourceRows.get(source.dataset).order % LINES.length];
  function sourcePane(source) {
    const name = `u3-src-${source.dataset}`;
    if (!around.map.getPane(name)) {
      const all = around.map.getPane(`u3-${source.hazard}-zones`), pane = around.map.createPane(name, all);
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
    if (around.map && real()) for (const h of HAZARDS) loaders[h].update(around.on[h] ? presentView() : null, isOn);
  }

  function zoneRenderer(key, pane) {
    return around.renderers[key] = around.renderers[key] || window.L.svg({ pane });
  }
  const PENDING_LINE = { color: "#8A4A0B", weight: 1.2, dashArray: "3 3", fill: false };
  function zoneLayer(source, data) {
    const L = window.L, edge = { color: EDGE[source.hazard], weight: lineOf(source).weight, dashArray: lineOf(source).dash };
    const { classes, indexOf } = Z.classifier(data.dataset);
    const drawnAs = new Map(data.features.map((f) => [f, f.properties.display === "area" ? indexOf(f) : -1]));
    const areas = data.features.filter((f) => drawnAs.get(f) >= 0).sort((a, b) => drawnAs.get(a) - drawnAs.get(b));   // = the order of drawing
    const fills = zoneRenderer(source.dataset, sourcePane(source)), lines = zoneRenderer(`${source.hazard}-pending`, `u3-${source.hazard}-pending`);
    const layer = L.layerGroup([
      L.geoJSON(areas, { interactive: false, smoothFactor: 0, style: (f) => ({ ...edge, fillColor: classes[drawnAs.get(f)].fill, fillOpacity: 1, renderer: fills }) }),
      L.geoJSON(data.features.filter((f) => drawnAs.get(f) < 0), { interactive: false, smoothFactor: 0, style: { ...PENDING_LINE, renderer: lines } })]);
    if (source.hazard === "tsunami" && areas.length) layer.addLayer(hatching(areas));
    return layer;
  }
  /* one path over all areas of a source, not one per zone: for display only, no merged zone is made (no geometry is
   * joined or computed). Every outer ring turns one way and every hole the other: the path is filled wherever a zone is */
  function hatching(areas) {
    const L = window.L, turn = (ring) => ring.reduce((sum, p, i) => { const q = ring[(i + 1) % ring.length]; return sum + p[0] * q[1] - q[0] * p[1]; }, 0);
    const way = (ring, i) => ((turn(ring) > 0) === (i === 0) ? ring : [...ring].reverse());
    const polygons = areas.flatMap((f) => (f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates)).map((rings) => rings.map(way));
    return L.polygon(L.GeoJSON.coordsToLatLngs(polygons, 2), { interactive: false, smoothFactor: 0, stroke: false, fill: true, fillColor: "url(#u3-pt-hatch)",
      fillOpacity: 1, fillRule: "nonzero", renderer: zoneRenderer("tsunami-hatch", "u3-tsunami-hatch") });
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
    const order = [...sourceRows.values()].filter((r) => r.hazard === source.hazard).length, part = (tag, cls, text) => { const x = document.createElement(tag); x.className = cls; x.textContent = text; return x; };
    const row = part("div", "u3-zn", ""), pick = part("label", "u3-zn-pick", ""), box = document.createElement("input"), name = document.createElement("span");
    row.dataset.dataset = source.dataset;
    box.type = "checkbox";
    box.checked = !around.offSources.has(source.dataset);
    box.addEventListener("change", () => { around.offSources[box.checked ? "delete" : "add"](source.dataset); showDrawn(); });
    name.append(source.organization, part("small", "", source.title));
    const words = document.createElement("div"), caution = part("div", "u3-zn-src", ""), again = part("button", "hr-btn hr-btn-sm", "再試行");
    words.setAttribute("role", "status");
    again.type = "button";
    again.addEventListener("click", updateZones);
    sourceRows.set(source.dataset, { row, words, caution, again, order, hazard: source.hazard });
    pick.append(box, name, sourceLine(source));
    row.append(pick, words, caution, again);
    const rows = $(`around-zones-${source.hazard}`);
    rows.insertBefore(row, [...rows.querySelectorAll(".u3-zn")].find((x) => before(source.dataset, x.dataset.dataset)) || null);
  }
  const sourceLine = (source) => svgEl("svg", { viewBox: "0 0 34 16", "aria-hidden": "true" }, svgEl("line", { x1: 1, y1: 8, x2: 33, y2: 8,
    stroke: EDGE[source.hazard], "stroke-width": 2, "stroke-dasharray": lineOf(source).dash }));

  /* after a checkbox or the layer's button: what is already here is shown or hidden; asked only if the view needs it */
  function showDrawn() {
    for (const d of around.drawn.values()) if (isOn(d.source)) d.layer.addTo(around.map); else d.layer.remove();
    updateZones();
    tellZones();
  }

  const ROW = { unknown: "warn", too_wide: "warn", not_prepared: "na", nothing: "na", off: "na", busy: "err", failed: "err", region: "err", unavailable: "err" };
  function say(words, lines) {                             // unchanged words are not read out again
    if ([...words.children].map((x) => x.textContent).join("\n") === lines.join("\n")) return;
    words.replaceChildren(...lines.map((t) => { const l = document.createElement("div"); l.textContent = t; return l; }));
  }

  /* one hazard's part of the page: its list, its sources; -> the answers that are on the map */
  function tellHazard(hazard, shown) {
    const { list, entries } = loaders[hazard], on = around.on[hazard], part = (name) => $(`around-${name}-${hazard}`);
    const l = (on && Z.describeList(list, entries)) || { kind: "", lines: [], retry: false };
    const top = part("list");
    top.className = `u3-zlist ${ROW[l.kind] || ""}`;
    top.dataset.kind = l.kind;
    top.hidden = !shown || !l.lines.length;
    say(part("list-words"), l.lines);
    part("list-again").hidden = !l.retry;
    for (const e of entries) {
      const { row, words, caution, again } = sourceRows.get(e.source.dataset);
      row.hidden = !e.present;
      const d = isOn(e.source) ? Z.describe(e) || { kind: "", lines: [], retry: false } : { kind: "off", lines: ["表示をOFFにしています。"], retry: false };
      row.className = `u3-zn ${ROW[d.kind] || ""}`;
      row.dataset.kind = d.kind;
      say(words, d.lines);
      say(caution, e.info.dataset.source_caution ? [`原典の注意書き：${e.info.dataset.source_caution}`] : []);      // in every state of the row
      again.hidden = !d.retry;
    }
    const here = present(hazard), seen = shown ? here.filter((e) => isOn(e.source)) : [];
    part("zones").hidden = !shown || !on || !here.length;
    part("off").hidden = !shown || seen.length > 0 || (on && !here.length);
    part("off").textContent = part("off").hidden ? "" : `${Z.LABELS[hazard]}区域の表示をすべてOFFにしています。区域がないという意味でも、安全という意味でもありません。`;
    return [...seen.map((e) => e.result && e.result.data), shown && on && list.result && list.result.data].filter(Boolean);
  }

  function tellZones() {
    const shown = real() && zonesConfigured();
    const answers = HAZARDS.flatMap((h) => tellHazard(h, shown));
    $("around-official").hidden = !shown;
    const said = (f) => [...new Set(answers.map(f).filter(Boolean))].map((t) => { const l = document.createElement("div"); l.textContent = t; return l; });
    $("around-cite").replaceChildren(...said((d) => d.dataset && d.dataset.attribution && `出典：${d.dataset.attribution.text}`), ...said((d) => d.notice), ...said((d) => d.data_use_notice));
    $("around-cite").hidden = !answers.length;
    drawLegend(shown);
    layerControls();
  }

  function legendRow(text, paint, hatched = false) {
    const row = document.createElement("div"), box = { x: 1, y: 2, width: 32, height: 12, rx: 2 };
    row.className = "u3-lg";
    row.append(svgEl("svg", { viewBox: "0 0 34 16", "aria-hidden": "true" }, svgEl("rect", { ...box, ...paint }), ...(hatched ? [svgEl("rect", { ...box, fill: "url(#u3-pt-hatch)" })] : [])),
      document.createTextNode(text));
    return row;
  }
  /* one hazard: the classes of each table in use (a source's own wording: a table for each source), the lines of the sources */
  function legendOf(hazard) {
    const entries = present(hazard), tables = new Map(), edge = EDGE[hazard], tsunami = hazard === "tsunami";
    for (const e of entries) {
      const d = e.result && e.result.data ? e.result.data.dataset : e.info.dataset, c = d.classification;
      if (c) tables.set(c.labels ? e.source.dataset : `${c.scheme_id} ${c.scheme_version}`, { d, name: e.source.name });
    }
    if (!tables.size) return [];
    const head = legendNote(`${Z.LABELS[hazard]}${tsunami ? "（斜線）" : ""}`);
    head.classList.add("u3-lg-head");
    const paint = (c) => ({ fill: c.fill, "fill-opacity": 0.62, stroke: edge, "stroke-width": 0.7 });
    const all = [...tables.values()].map((t) => ({ name: t.name, classes: Z.classesOf(t.d) })), none = all[0].classes[all[0].classes.length - 1];
    return [head,
      ...all.flatMap((t) => [...(tsunami && all.length > 1 ? [legendNote(t.name)] : []),
        ...t.classes.filter((c) => c.code !== null).map((c) => legendRow(tsunami ? c.label : `浸水深 ${c.label}`, paint(c), tsunami))]),
      legendRow(none.label, paint(none), tsunami),
      legendNote(tsunami ? "区分は原典の浸水深区分で、文字は原典のままです。色の濃さの順はHereRiskが表示のために付けたもので、危険度の順位ではありません。"
        : "色は原典の浸水深区分です。重なった区域は出典ごとに表示を切り替えて確認できます。"),
      ...entries.map((e) => legendRow(`${e.source.name}（${lineOf(e.source).text}）`, { fill: "none", stroke: edge, "stroke-width": 1.4, "stroke-dasharray": lineOf(e.source).dash })),
      legendNote(`重ね順：同じ出典の中では${tsunami ? "この凡例で後の" : "浸水深の大きい"}区分が上です。出典どうしは決まった順（上の一覧で後のものが上）で、深さや正確さの順ではありません。`)];
  }
  /* sample: one row per synthetic source; real: hazard by hazard, pending, and what an overlap looks like */
  function drawLegend(shown) {
    let rows;
    if (around.mode === null) {
      rows = [legendNote("地点が決まると、区域と凡例を表示します。")];
    } else if (!real()) {
      rows = syntheticZones("sample", 0, 0).map((z) => {
        const s = zoneStyle(z.hazard, z.order);
        return legendRow(z.legend, { fill: s.fill, stroke: s.color, "stroke-width": s.weight, "stroke-dasharray": s.dash });
      });
    } else {
      const parts = shown ? HAZARDS.map(legendOf).filter((p) => p.length) : [];
      rows = !parts.length ? [legendNote("区域を取得すると、凡例を表示します。")] : [...parts.flat(),
        legendRow("判定保留（輪郭線だけ。区域の内外は確認できません）", { fill: "none", stroke: PENDING_LINE.color, "stroke-width": PENDING_LINE.weight, "stroke-dasharray": PENDING_LINE.dashArray }),
        ...(parts.length > 1 ? [legendNote("洪水と津波が重なった場所は、洪水の区分の色の上に津波の斜線が見えます。そこの津波の区分の色は、洪水をOFFにして確認してください。重ね順は危険度や信頼性の順ではありません。")] : [])];
    }
    $("around-legend").querySelector(".u3-lg-sample").hidden = around.mode !== "sample";
    for (const old of $("around-legend").querySelectorAll(".u3-lg,.u3-lg-note")) old.remove();
    $("around-legend").prepend(...rows);
  }
  function legendNote(text) {
    const n = document.createElement("div");
    n.className = "u3-lg-note";
    n.textContent = text;
    return n;
  }

  // told by the UI server for every hazard alike: the first such answer is enough
  const zonesConfigured = () => !HAZARDS.some((h) => loaders[h].list.result && loaders[h].list.result.kind === "not_configured");

  function drawZones() {
    for (const g of Object.values(around.groups)) g.remove();
    around.groups = {};
    clearTimeout(settleTimer);
    if (real()) updateZones(); else for (const h of HAZARDS) loaders[h].clear();
    if (around.point) for (const z of syntheticZones(around.mode, ...pointLatLng())) {
      const s = zoneStyle(z.hazard, z.order);
      const layer = window.L.geoJSON(z.data, { renderer: around.renderers[z.hazard], interactive: false,
        style: { color: s.color, weight: s.weight, dashArray: s.dash, fillColor: s.fill, fillOpacity: 1 } });
      (around.groups[z.hazard] = around.groups[z.hazard] || window.L.layerGroup()).addLayer(layer);
    }
    for (const [hazard, g] of Object.entries(around.groups)) if (around.on[hazard]) g.addTo(around.map);
  }

  let starting = false;
  async function openAround() {
    if (around.map || starting) return;
    starting = true;
    aroundMessage("地図を読み込んでいます…", false);
    try {
      await loadLeaflet();
    } catch (_) {
      aroundMessage("地図の部品を読み込めませんでした。判定結果には影響しません。", true);      // the next answer tries again
      return;
    } finally {
      starting = false;
    }
    buildAround();
    drawPoints();
    if (around.point) { around.map.setMinZoom(5); drawZones(); }
    tellZones();
  }

  function layerControls() {
    const sample = around.mode === "sample";
    const zones = sample || zonesConfigured();
    $("around-layers").hidden = !zones;
    $("around-none").hidden = sample;
    $("around-none").textContent = zones ? "高潮・土砂災害の区域の表示は準備中です。" : "ハザードの区域の表示は準備中です。地図には判定地点だけを表示しています。";
    $("around-legend").hidden = !zones || $("around-legend-btn").getAttribute("aria-expanded") !== "true";
    for (const b of $("around-layers").querySelectorAll(".u3-ly")) {
      b.setAttribute("aria-pressed", String(around.on[b.dataset.hazard]));
      b.classList.toggle("on", around.on[b.dataset.hazard]);
      b.hidden = !sample && !HAZARDS.includes(b.dataset.hazard);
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

  function showPanel(open) {
    $("around").classList.toggle("u4-panel-open", open);
    $("around-panel-btn").setAttribute("aria-expanded", String(open));
    showTip();
  }

  function setHeight(h) {                                          // kept by app.js: this file touches no storage
    keepView();
    around.height = h;
    for (const x of ["s", "m", "l"]) $("around").classList.toggle(`u4-h-${x}`, x === h);
    document.body.classList.toggle("u4-large", h === "l");         // a phone: the summary in one line (app.css)
    for (const b of $("heights").children) b.setAttribute("aria-pressed", String(b.dataset.h === h));
    showHint(false);
    applyFingers();
    restoreView();                                                 // its moveend asks for the zones of the new frame
  }

  function chooseHeight(h) { setHeight(h); around.handlers.height(h); }

  function setFull(full) {
    const sec = $("around");
    keepView();
    if (full) scrollBefore = window.scrollY;
    around.full = full;
    sec.classList.toggle("fs", full);
    document.documentElement.classList.toggle("u3-lock", full);
    $("around-name").textContent = full ? "周辺のハザードマップ（全画面）" : "周辺のハザードマップ";
    if (full) showPanel(false);                                    // beside or below the map there, always shown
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
    applyFingers();
    restoreView();
    $(full ? "around-close" : "around-full").focus({ preventScroll: true });
  }

  /* An answer is on screen: its point (the text sent), the API's `mode`, what the point is called, and the current position */
  function showAround(point, mode, { label = "判定地点", isCurrent = false, current = null } = {}) {
    // the map does not move under a point that was held on it, nor for the same point asked again while it is in view
    const again = around.asked && around.asked.lat === point.lat && around.asked.lon === point.lon;
    const stay = !!around.map && (!!around.asking || (again && around.map.getZoom() >= PRESS.minZoom && around.map.getBounds().contains([Number(point.lat), Number(point.lon)])));
    Object.assign(around, { point, mode, label, isCurrent, current, waiting: false, asked: point });
    if (around.full) tell("結果は、全画面を閉じると確認できます");       // full screen stays: the answer is on the page behind it
    endAsking();
    $("around-locate").hidden = !current;
    if (!around.map) { around.japan = false; around.view = { center: pointLatLng(), zoom: START_ZOOM }; openAround(); return; }
    around.map.invalidateSize({ pan: false, animate: false });
    if (!stay) around.map.setView(pointLatLng(), around.map.options.minZoom < 5 ? START_ZOOM : around.map.getZoom(), { animate: false });      // the first point: from all of Japan
    around.map.setMinZoom(5);
    around.japan = false;
    showJapanLabel();
    showRecenter();
    drawPoints();
    drawZones();
    tellZones();
  }

  /* The answer is gone (a new one is asked, or none came): its pin and the synthetic zones made for it go; the official
   * zones belong to the view and stay */
  function clearAround() {
    around.point = null;
    endAsking();
    if (!real()) around.mode = null;
    $("around-recenter").hidden = true;
    if (around.map) { drawPoints(); drawZones(); }
    tellZones();
  }
  function endAsking() {
    if (around.asking) around.asking.remove();
    around.asking = null;
  }

  /* the part of one hazard: off / its list / its sources (tellHazard fills them) */
  function hazardPart(hazard) {
    const part = (tag, id, cls, hidden, ...children) => { const x = document.createElement(tag); if (id) x.id = `around-${id}-${hazard}`; x.className = cls; x.hidden = hidden; x.append(...children); return x; };
    const words = part("div", "list-words", "", false), again = part("button", "list-again", "hr-btn hr-btn-sm", true, "再試行");
    again.type = "button";
    again.addEventListener("click", updateZones);
    const off = part("p", "off", "u3-zoff", true), rows = part("div", "zones", "u3-zones", true);
    for (const x of [words, off]) x.setAttribute("role", "status");
    const all = part("div", "", "u3-hzg", false, part("h3", "head", "", false, Z.LABELS[hazard]), off, part("div", "list", "u3-zlist", true, words, again), rows);
    all.dataset.hazard = hazard;
    rows.setAttribute("role", "group");
    rows.setAttribute("aria-label", `${Z.LABELS[hazard]}：公式データの出典ごとの表示`);
    return all;
  }

  function initAround() {
    $("around-official").append(...HAZARDS.map(hazardPart));
    $("around-panel-btn").addEventListener("click", () => showPanel(!$("around").classList.contains("u4-panel-open")));
    $("around-locate").addEventListener("click", () => around.handlers.back());
    for (const b of $("heights").children) b.addEventListener("click", () => chooseHeight(b.dataset.h));
    $("height-next").addEventListener("click", () => chooseHeight(V.mapHeight.next(around.height)));
    $("around-full").addEventListener("click", () => setFull(true));
    $("around-close").addEventListener("click", () => setFull(false));
    document.addEventListener("keydown", (e) => { if (e.key !== "Escape") return;
      if (around.full) { e.preventDefault(); setFull(false); }
      else if ($("around").classList.contains("u4-panel-open") && $("around").contains(document.activeElement)) { e.preventDefault(); showPanel(false); $("around-panel-btn").focus(); } });
    $("around-recenter").addEventListener("click", () => {
      around.map.setView(pointLatLng(), around.map.getZoom(), { animate: false });
      around.map.getContainer().focus({ preventScroll: true });       // the button is gone now
    });
    for (const b of $("around-layers").querySelectorAll(".u3-ly")) b.addEventListener("click", () => toggleLayer(b.dataset.hazard));
    $("around-legend-btn").addEventListener("click", (e) => {
      e.currentTarget.setAttribute("aria-expanded", String(e.currentTarget.getAttribute("aria-expanded") !== "true"));
      layerControls();
    });
    setHeight(around.height);
    tellZones();
    openAround();
  }

  document.addEventListener("DOMContentLoaded", () => { init(); initAround(); });
  // for the browser checks (tests/ui): read-only state
  window.HereRiskMap = { open, close, state: () => ({ loaded: !!map, tileState, selected,
    center: map ? map.getCenter() : null, zoom: map ? map.getZoom() : null,
    pointToLatLng: (x, y) => (map ? map.containerPointToLatLng([x, y]) : null) }),
    around: { show: showAround, clear: clearAround, height: setHeight,
      waiting: (on) => {
        if (!on && around.waiting && around.full) tell("結果を取得できませんでした。全画面を閉じて確認してください");
        around.waiting = on; if (!on) endAsking(); showTip(); },                  // an answer is on its way
      beforePermission: (on) => { around.beforePermission = on; showJapanLabel(); },
      handlers: (h) => { around.handlers = h; },
      pointToLatLng: (x, y) => around.map.containerPointToLatLng([x, y]),
      state: () => ({ loaded: !!around.map, full: around.full, height: around.height, japan: around.japan, moving: around.moving,
      tileState: around.tileState, center: around.map && around.map.getCenter(), zoom: around.map && around.map.getZoom(),
      lists: Object.fromEntries(HAZARDS.map((h) => [h, { on: around.on[h], loading: loaders[h].list.loading, kind: loaders[h].list.result && loaders[h].list.result.kind }])), queue: gate.counts(),
      zones: HAZARDS.flatMap(present).map((e) => ({ hazard: e.source.hazard, dataset: e.source.dataset, loading: e.loading, kind: e.result && e.result.kind, request: e.request,
        counts: (e.result && e.result.data && e.result.data.counts) || null,
        drawMs: around.drawn.has(e.source.dataset) ? around.drawn.get(e.source.dataset).ms : null })),
      layers: Object.keys(around.groups).filter((h) => around.map.hasLayer(around.groups[h])) }) } };
})();

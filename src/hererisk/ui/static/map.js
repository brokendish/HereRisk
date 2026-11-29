/*
 * HereRisk UI (Phase UI-3B): choose a point on a map. A helper dialog only: the result screen stays the main
 * screen. Leaflet 1.9.4 (vendored, /vendor/leaflet-1.9.4/, BSD-2-Clause) is loaded the first time the map is
 * opened, so no script or tile is fetched before that. Background: GSI 地理院タイル 標準地図 (TILE_URL; images
 * only, attribution shown; the page keeps Referrer-Policy: no-referrer).
 *
 * Moving or zooming the map never changes the selection; a tap (click) selects a point and moves the marker;
 * nothing is sent anywhere until 「この地点を調べる」 — then onConfirm(lat, lon) gets the coordinate text
 * (HereRiskView.mapCoordinate: 6 fraction digits, exactly as shown). When the background cannot be loaded the
 * map refuses selection (a blank map is never presented as a usable one); typed coordinates still work.
 * No coordinate or name is logged; saved place names never reach the map or the tile provider.
 */
(function () {
  "use strict";
  const V = window.HereRiskView;
  const $ = (id) => document.getElementById(id);
  const LEAFLET_JS = "/vendor/leaflet-1.9.4/leaflet.js";
  const LEAFLET_CSS = "/vendor/leaflet-1.9.4/leaflet.css";
  const TILE_URL = "https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png";
  const TILE_ATTRIBUTION = '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener noreferrer">地理院タイル</a>';
  const JAPAN = [[20.0, 122.0], [46.5, 154.5]];          // GSI 標準地図 ZL5-18 covers Japan and its surroundings
  const TILE_TIMEOUT_MS = 12000;
  let loading = null;         // the Leaflet load (once)
  let map = null, tiles = null, marker = null;
  let selected = null;        // {lat, lon}: the temporary selection (text), null until a tap
  let onConfirm = null;
  let returnFocus = null;     // the control that opened the map: focused again when the map closes
  let tileState = "loading";  // loading / ok / partial / failed
  let counts = { loaded: 0, failed: 0 };
  let tileTimer = null;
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
      msg.textContent = "背景地図を読み込めませんでした（地図タイルの取得に失敗）。地図上では正確に地点を選べないため、地図での選択を止めています。「緯度・経度で指定」から入力してください。";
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

  function watchTiles() {
    // a view's tiles: all failed -> failed; some failed -> partial; none failed -> ok
    tiles.on("loading", () => {
      counts = { loaded: 0, failed: 0 };
      if (tileState !== "ok" && tileState !== "partial") setTileState("loading");
      clearTimeout(tileTimer);
      tileTimer = setTimeout(() => { if (counts.loaded === 0) setTileState("failed"); }, TILE_TIMEOUT_MS);
    });
    tiles.on("tileload", () => { counts.loaded++; if (tileState === "failed") setTileState("partial"); });
    tiles.on("tileerror", () => { counts.failed++; });
    tiles.on("load", () => {
      clearTimeout(tileTimer);
      setTileState(counts.failed === 0 ? "ok" : counts.loaded === 0 ? "failed" : "partial");
    });
  }

  function build() {
    const L = window.L;
    map = L.map("map", { minZoom: 5, maxZoom: 18, maxBounds: JAPAN, maxBoundsViscosity: 0.8, zoomControl: true,
                         keyboard: true, tap: true, attributionControl: true });
    map.attributionControl.setPrefix('<a href="https://leafletjs.com" target="_blank" rel="noopener noreferrer">Leaflet</a>');
    tiles = L.tileLayer(TILE_URL, { minZoom: 5, maxZoom: 18, attribution: TILE_ATTRIBUTION, crossOrigin: false,
                                    referrerPolicy: "no-referrer", keepBuffer: 1 });
    watchTiles();
    tiles.addTo(map);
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
      m.textContent = "地図の部品を読み込めませんでした。「緯度・経度で指定」から入力してください。";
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

  document.addEventListener("DOMContentLoaded", init);
  // for the browser checks (tests/ui): read-only state
  window.HereRiskMap = { open, close, state: () => ({ loaded: !!map, tileState, selected,
    center: map ? map.getCenter() : null, zoom: map ? map.getZoom() : null,
    pointToLatLng: (x, y) => (map ? map.containerPointToLatLng([x, y]) : null) }) };
})();

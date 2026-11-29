/*
 * HereRisk UI (Phase UI-2): the result screen. Manual requests only (a button press): current position
 * (browser Geolocation, asked only on that press) or typed coordinates -> GET /api/v1/location on the same
 * origin (the UI server relays it to the Location API). The DOM is built with createElement(NS) and
 * textContent only (never as HTML, no inline style: CSP default-src 'self'). A newer request makes older
 * answers obsolete: they are dropped, never shown. Folded parts are never remembered: every answer starts closed.
 * Saved places (Phase UI-3A): id, name, lat, lon in this browser's localStorage only; never sent to a server,
 * never logged; no result is kept with a place (choosing one always asks the Location API again).
 */
(function () {
  "use strict";
  const V = window.HereRiskView;
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";
  let seq = 0;                // the newest request; an answer of an older one is ignored
  let controller = null;      // aborts the previous fetch
  let last = null;            // last coordinates sent (for 再取得): {lat, lon, origin, place: {id, name} | null}
  let lastOk = false;         // the screen shows an answer for `last`
  let lastAddress = null;     // its estimated address (the suggested name when it is saved)
  const P = V.places;
  const storage = (() => { try { return window.localStorage; } catch (_) { return null; } })();
  let places = [];            // the saved places, as stored
  let editing = null;         // {id, kind: "rename" | "delete"}: one row at a time
  let busy = null;            // the button showing 取得中…

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = String(text);
    return e;
  }

  function chip(state, label, count, small) {
    const text = count == null ? label : `${label} ${count}`;
    const c = el("span", `hr-chip ${state}${small ? " sm" : ""}`, text);
    if (count != null) c.setAttribute("aria-label", `${label}：公式データ${count}件`);
    return c;
  }

  function icon(id) {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("class", "hr-hz-icon");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    const use = document.createElementNS(SVG, "use");
    use.setAttribute("href", "#" + id);
    svg.append(use);
    return svg;
  }

  function folded(summaryText, body, cls, openText) {
    const d = el("details", cls || "hr-more");
    const s = el("summary", null, summaryText);
    d.append(s, body);
    if (openText) d.addEventListener("toggle", () => { s.textContent = d.open ? openText : summaryText; });
    return d;
  }

  function kvList(pairs) {
    const dl = el("dl", "hr-kv");
    for (const [k, v] of pairs) dl.append(el("dt", null, k), el("dd", null, v));
    return dl;
  }

  function cite(lines) {
    const c = el("div", "hr-cite");
    for (const line of lines) c.append(el("div", null, line));
    return c;
  }

  function setBusy(btn) {
    if (busy && busy !== btn) { busy.textContent = busy.dataset.label; busy.disabled = false; }
    busy = btn || null;
    if (busy) {
      if (!busy.dataset.label) busy.dataset.label = busy.textContent;
      busy.textContent = "取得中…";
      busy.disabled = true;
    }
  }

  function setState(kind, message) {
    // initial / locating / fetching / done / api_failed / position_failed
    const box = $("state");
    box.dataset.state = kind;
    box.className = "hr-banner " + (kind === "api_failed" || kind === "position_failed" ? "err" : "info");
    box.textContent = message || "";
    box.hidden = !message;
    if (kind !== "locating" && kind !== "fetching") setBusy(null);
    $("refresh").disabled = !last || kind === "locating" || kind === "fetching";
  }

  function clearResult() {
    for (const id of ["banners", "place", "hazards"]) { $(id).replaceChildren(); $(id).hidden = true; }
    $("foot-notes").replaceChildren();
    lastOk = false;
    lastAddress = null;
    updateSaveBox();
  }

  function renderPlace(view, origin) {
    const card = el("section", "hr-card hr-loc");
    card.setAttribute("aria-label", "地点の情報");
    const a = view.address;
    const label = el("div", "hr-loc-label");
    const heading = origin === "current" ? "現在地" : origin === "map" ? "選択した地点"
      : origin === "place" && last && last.place ? last.place.name : "指定地点";
    const head = el("span", "hr-loc-heading");
    const nameEl = el("span", "hr-loc-name", heading);
    nameEl.id = "loc-name";
    head.append(nameEl, document.createTextNode("（推定住所）"));
    label.append(head);
    if (a && a.tag) label.append(el("span", "hr-tag", a.tag));
    if (a && a.chip) label.append(chip(a.chip, V.STATE_LABELS[a.chip], null, true));
    if (a && a.synthetic) label.append(el("span", "hr-tag", "合成データ"));
    card.append(label);
    card.append(el("div", a && !a.muted ? "hr-addr" : "hr-addr muted", a ? a.title : "住所の情報がありません"));
    if (a && a.candidates.length) {
      const c = el("div", "hr-cands");
      for (const name of a.candidates) c.append(chip("cand", name, null, true));
      card.append(c);
    }
    if (a) for (const n of a.notes) card.append(el("p", "hr-note tight", n));

    const meta = el("div", "hr-loc-meta");
    const e = view.elevation;
    const elev = el("div");
    elev.append(el("span", "hr-k", "標高"));
    elev.append(el("span", e && e.obtained ? "hr-v" : e && e.failed ? "hr-v err" : "hr-v muted", e ? e.title : "取得できませんでした"));
    if (e && e.message) elev.append(el("span", "hr-v-note", e.message));
    if (e && e.synthetic) elev.append(el("span", "hr-tag", "合成データ"));
    const pos = el("div");
    pos.append(el("span", "hr-k", "緯度・経度"), el("span", "hr-v mono", last ? `${last.lat}, ${last.lon}` : ""));
    meta.append(elev, pos);
    card.append(meta);
    const time = V.formatTime(view.evaluatedAt);
    if (time) card.append(el("div", "hr-time", "取得 " + time));

    const kv = a ? [...a.kv] : [];
    if (e && e.notice) kv.push(["標高について", e.notice]);
    const lines = [];
    if (a && a.source) lines.push("出典：" + a.source);
    if (e && e.source) lines.push("標高の出典：" + e.source);
    if (kv.length || lines.length) {
      const body = el("div", "hr-more-body");
      if (kv.length) body.append(kvList(kv));
      if (lines.length) body.append(cite(lines));
      card.append(folded("住所推定の方式・出典", body));
    }
    return card;
  }

  function renderHazard(h) {
    const card = el("section", `hr-card hr-hz ${h.hz}${h.compact ? " compact" : ""}`);
    card.dataset.kind = h.kind;
    card.dataset.state = h.state;
    const head = el("div", "hr-hz-head");
    const title = el("h3", "hr-hz-name");
    title.append(icon(h.icon), document.createTextNode(h.name));
    head.append(title);
    for (const c of h.chips) head.append(chip(c.state, c.label, c.count, false));
    if (h.synthetic) head.append(el("span", "hr-tag", "合成データ"));
    card.append(head);

    if (h.rows.length) {
      const ul = el("ul", "hr-srcs");
      for (const r of h.rows) {
        const li = el("li", "hr-src");
        if (r.states.length) {
          const top = el("div", "hr-src-top");
          const chips = el("span", "hr-src-chips");
          for (const st of r.states) chips.append(chip(st, V.STATE_LABELS[st], null, true));
          top.append(el("span", "hr-src-name", r.name), chips);
          li.append(top);
        } else {
          li.append(el("span", "hr-src-name", r.name));
        }
        if (r.sub) li.append(el("div", "hr-zone-sub hr-src-sub", r.sub));
        for (const z of r.zones) {
          const zone = el("div", "hr-zone");
          if (z.sub) zone.append(el("div", "hr-zone-sub", z.sub));
          zone.append(el("div", "hr-val", z.value));
          li.append(zone);
        }
        if (r.plain) { const zone = el("div", "hr-zone"); zone.append(el("div", "hr-val plain", r.plain)); li.append(zone); }
        if (r.reason) li.append(el("div", "hr-reason", r.reason));
        ul.append(li);
      }
      card.append(ul);
    }
    // the reasons of one kind in one box (as the reference); every sentence kept
    for (const err of [false, true]) {
      const texts = h.reasons.filter((r) => r.err === err).map((r) => r.text);
      if (texts.length) card.append(el("div", err ? "hr-reason err" : "hr-reason", texts.join("")));
    }
    if (h.summaryNote) card.append(el("p", "hr-note", h.summaryNote));
    for (const n of h.notes) card.append(el("p", n.strong ? "hr-note strong" : "hr-note", n.text));
    if (h.retry) {
      const row = el("div", "hr-row-actions");
      const b = el("button", "hr-btn hr-btn-sm", `${h.name}を再取得`);
      b.type = "button";
      b.addEventListener("click", (ev) => onRefresh(ev.currentTarget));
      row.append(b);
      card.append(row);
    }
    if (h.details.length) {
      const body = el("div", "hr-more-body");
      for (const d of h.details) {
        const box = el("div", "hr-detail");
        box.append(el("h4", null, d.heading));
        if (d.kv.length) box.append(kvList(d.kv));
        if (d.cite.length) box.append(folded("出典・データ情報", cite(d.cite), "hr-more nested"));
        body.append(box);
      }
      card.append(folded("詳細・出典を見る", body, "hr-more", "詳細・出典を閉じる"));
    }
    return card;
  }

  function render(view, origin) {
    const banners = $("banners");
    if (view.sample || view.anySynthetic) {
      banners.append(el("div", "hr-banner sample", view.sample
        ? "合成データ（画面確認用）です。実在の地点の情報ではありません。"
        : "合成データを含みます（「合成データ」の表示がある項目）。"));
    }
    if (view.sectionErrors) {
      const b = el("div", "hr-banner err hr-banner-row");
      const again = el("button", "hr-btn hr-btn-sm", "すべて再取得");
      again.type = "button";
      again.addEventListener("click", (ev) => onRefresh(ev.currentTarget));
      b.append(el("span", null, `${view.sectionErrors}件の項目を取得できませんでした（各カードに表示）。`), again);
      banners.append(b);
    }
    banners.hidden = !banners.childElementCount;
    $("place").append(renderPlace(view, origin));
    $("place").hidden = false;
    const hz = $("hazards");
    const sec = el("div", "hr-sec first");
    sec.append(el("h2", null, "公式の想定区域との関係"), el("p", null, "公式データごとの結果を、原典の表記のまま並べています。"));
    hz.append(sec);
    for (const h of view.hazards) hz.append(renderHazard(h));
    hz.hidden = false;
    for (const n of view.footNotes) $("foot-notes").append(el("span", null, n));
  }

  async function requestLocation(latText, lonText, origin, button, place) {
    const mine = ++seq;
    if (controller) controller.abort();
    controller = new AbortController();
    const kind = origin === "current" ? "current" : origin === "map" ? "map" : origin === "place" && place ? "place" : "typed";
    last = { lat: latText, lon: lonText, origin: kind, place: kind === "place" ? { id: place.id, name: place.name } : null };
    markSelected();
    clearResult();
    setBusy(button || null);
    setState("fetching", "Location APIに問い合わせています…");
    let status, body;
    try {
      const q = new URLSearchParams({ lat: latText, lon: lonText });
      const resp = await fetch(`/api/v1/location?${q}`, { signal: controller.signal, cache: "no-store",
                                                         headers: { Accept: "application/json" } });
      status = resp.status;
      try { body = await resp.json(); } catch (_) { body = null; }
    } catch (err) {
      if (mine !== seq) return;                       // superseded (aborted on purpose)
      setState("api_failed", "Location APIに接続できませんでした。");
      return;
    }
    if (mine !== seq) return;                         // an older answer: never shown over a newer request
    const problem = V.httpProblem(status, body);
    if (problem) { setState("api_failed", problem); return; }
    const view = V.screenView(body);
    if (!view.ok) { setState("api_failed", view.problem); return; }
    render(view, last.origin);
    lastOk = true;
    lastAddress = view.address && !view.address.muted ? view.address.title : null;
    setState("done", "");
    updateSaveBox();
  }

  function openCoordinates() {
    $("coord-box").open = true;
    $("lat").focus();
  }

  function onCoords(ev) {
    ev.preventDefault();
    const lat = $("lat").value, lon = $("lon").value;
    if (!V.validCoordinateText(lat, lon)) {
      ++seq;
      if (controller) controller.abort();
      clearResult();
      setState("api_failed", "緯度は -90〜90、経度は -180〜180 の十進数（小数は15桁まで、空白なし）で入力してください。");
      return;
    }
    requestLocation(lat, lon, "typed", $("coords-submit"));
  }

  function onLocate() {
    const mine = ++seq;
    if (controller) controller.abort();
    clearResult();
    if (!("geolocation" in navigator)) {
      setState("position_failed", "このブラウザでは位置情報を利用できません。緯度・経度を入力してください。");
      openCoordinates();
      return;
    }
    setBusy($("locate"));
    setState("locating", "現在地を取得しています…");
    navigator.geolocation.getCurrentPosition((pos) => {
      if (mine !== seq) return;
      const lat = V.coordinateText(pos.coords.latitude), lon = V.coordinateText(pos.coords.longitude);
      if (lat === null || lon === null) { setState("position_failed", V.geolocationProblem(2)); openCoordinates(); return; }
      $("lat").value = lat;
      $("lon").value = lon;
      requestLocation(lat, lon, "current", $("locate"));
    }, (err) => {
      if (mine !== seq) return;
      setState("position_failed", V.geolocationProblem(err && err.code));
      openCoordinates();
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  }

  function onRefresh(button) {
    if (last) requestLocation(last.lat, last.lon, last.origin, button instanceof HTMLElement ? button : $("refresh"), last.place);
  }

  // ---- map selection (Phase UI-3B) ------------------------------------------------------------------------
  // The map opens at the point of the answer on screen, else a typed point, else Tokyo Station (a default
  // point, not the current position): opening the map never asks for the position.
  const DEFAULT_POINT = { lat: "35.681236", lon: "139.767125" };
  function onMapOpen() {
    const typed = V.validCoordinateText($("lat").value, $("lon").value) ? { lat: $("lat").value, lon: $("lon").value } : null;
    const center = lastOk && last ? { lat: last.lat, lon: last.lon } : typed || DEFAULT_POINT;
    window.HereRiskMap.open(center, (lat, lon) => {
      // confirmed: the selected point goes to the Location API like any other request (map closed already;
      // the status banner shows the request, the opener keeps the focus)
      requestLocation(lat, lon, "map", null);
    }, $("map-open"));
  }

  // ---- saved places -------------------------------------------------------------------------------------
  function placesMessage(text, err) {
    const m = $("places-msg");
    m.className = "hr-banner " + (err ? "err" : "info");
    m.textContent = text || "";
    m.hidden = !text;
  }

  function markSelected() {
    for (const li of $("places-list").children) {
      const on = !!(last && last.place && li.dataset.id === last.place.id);
      li.classList.toggle("selected", on);
      const pick = li.querySelector(".hr-place-pick");
      if (pick) { if (on) pick.setAttribute("aria-current", "true"); else pick.removeAttribute("aria-current"); }
    }
  }

  function updateSaveBox() {
    // offered for an answer shown for the current position or typed coordinates (a saved place is saved already)
    const show = lastOk && last && last.origin !== "place";
    $("save-box").hidden = !show;
    if (!show) { $("save-form").hidden = true; $("save-place").hidden = false; }
  }

  function smallButton(text, onClick, strong) {
    const b = el("button", "hr-btn hr-btn-sm" + (strong ? " hr-btn-strong" : ""), text);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  function renderPlaces() {
    // the list: one compact row per place (same height); the rename / delete form goes below the list, never
    // inside its 3-row scroll area (so it is never cut off)
    const list = $("places-list");
    list.replaceChildren();
    for (const p of places) {
      const li = el("li", "hr-place-row");
      li.dataset.id = p.id;
      if (editing && editing.id === p.id) li.classList.add("editing");
      const pick = el("button", "hr-btn hr-place-pick");
      pick.type = "button";
      pick.title = p.name;                                        // the full name (a long one is cut on the row)
      pick.append(el("span", "hr-place-label", p.name));
      pick.addEventListener("click", (ev) => onPick(p.id, ev.currentTarget));
      const actions = el("div", "hr-place-actions");
      const rename = smallButton("名前を変更", () => { editing = { id: p.id, kind: "rename" }; placesMessage(""); renderPlaces(); });
      const del = smallButton("削除", () => { editing = { id: p.id, kind: "delete" }; placesMessage(""); renderPlaces(); });
      rename.setAttribute("aria-label", `「${p.name}」の名前を変更`);
      del.setAttribute("aria-label", `「${p.name}」を削除`);
      actions.append(rename, del);
      li.append(pick, actions);
      list.append(li);
    }
    const scroll = places.length > 3;
    list.classList.toggle("scrollable", scroll);
    $("places-count").hidden = !scroll;
    $("places-count").textContent = scroll ? `全${places.length}件。リストの中をスクロールして選べます。` : "";
    $("places-empty").hidden = places.length > 0;
    renderEdit();
    markSelected();
  }

  function renderEdit() {
    const box = $("place-edit");
    box.replaceChildren();
    const p = editing && places.find((x) => x.id === editing.id);
    box.hidden = !p;
    if (!p) { editing = null; return; }
    const close = () => {
      editing = null;
      renderPlaces();
      const row = [...$("places-list").children].find((li) => li.dataset.id === p.id);
      if (row) row.querySelector(".hr-place-pick").focus();
    };
    if (editing.kind === "rename") {
      const form = el("form", "hr-place-form");
      form.noValidate = true;
      const label = el("label", "hr-field", `「${p.name}」の新しい名前`);
      const input = el("input", "hr-place-input");
      input.type = "text";
      input.maxLength = P.NAME_MAX;
      input.autocomplete = "off";
      input.value = p.name;
      label.append(input);
      const actions = el("div", "hr-place-form-actions");
      const ok = el("button", "hr-btn hr-btn-sm hr-btn-strong", "保存");
      ok.type = "submit";
      actions.append(ok, smallButton("やめる", close));
      form.append(label, actions);
      form.addEventListener("submit", (ev) => { ev.preventDefault(); onRename(p.id, input.value); });
      box.append(form);
      setTimeout(() => input.focus(), 0);
    } else {
      const confirmBox = el("div", "hr-place-confirm");
      confirmBox.append(el("p", "hr-place-confirm-text", `「${p.name}」を削除しますか？`));
      const actions = el("div", "hr-place-form-actions");
      const yes = smallButton("削除する", () => onDelete(p.id), true);
      actions.append(yes, smallButton("やめる", close));
      confirmBox.append(actions);
      box.append(confirmBox);
      setTimeout(() => yes.focus(), 0);
    }
  }

  function store(next, done) {
    const problem = P.save(storage, next);
    if (problem) { placesMessage(problem, true); return false; }   // the stored list and the screen stay as they were
    places = next;
    editing = null;
    renderPlaces();
    if (done) placesMessage(done, false);
    return true;
  }

  function onPick(id, button) {
    const p = places.find((x) => x.id === id);
    if (!p) return;
    editing = null;
    placesMessage("");
    renderPlaces();
    // a new request with the stored coordinates; nothing earlier is shown as the latest (no GPS tracking starts)
    const btn = [...$("places-list").children].find((li) => li.dataset.id === id);
    requestLocation(p.lat, p.lon, "place", btn ? btn.querySelector(".hr-place-pick") : button, p);
  }

  function onRename(id, name) {
    const r = P.rename(places, id, name);
    if (r.problem) { placesMessage(r.problem, true); return; }
    const p = r.places.find((x) => x.id === id);
    if (store(r.places, `名前を「${p.name}」に変更しました。`) && last && last.place && last.place.id === id) {
      last.place.name = p.name;
      if ($("loc-name") && last.origin === "place") $("loc-name").textContent = p.name;
    }
  }

  function onDelete(id) {
    const p = places.find((x) => x.id === id);
    if (!p) return;
    store(P.remove(places, id).places, `「${p.name}」を削除しました。`);
  }

  function onSaveOpen() {
    $("save-place").hidden = true;
    $("save-form").hidden = false;
    $("save-name").value = lastAddress ? lastAddress.slice(0, P.NAME_MAX) : "";
    $("save-name").focus();
  }

  function onSave(ev) {
    ev.preventDefault();
    if (!last || !lastOk) return;
    const id = window.crypto && typeof window.crypto.randomUUID === "function" ? "p-" + window.crypto.randomUUID() : undefined;
    const r = P.add(places, $("save-name").value, last.lat, last.lon, id);
    if (r.problem) { placesMessage(r.problem, true); return; }
    if (store(r.places, `「${r.place.name}」を登録しました。`)) {
      $("save-form").hidden = true;
      $("save-place").hidden = false;
    }
  }

  function loadStoredPlaces() {
    const r = P.load(storage);
    places = r.places;
    renderPlaces();
    if (r.problem) placesMessage(r.problem, true);
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("locate").addEventListener("click", onLocate);
    $("coords").addEventListener("submit", onCoords);
    $("refresh").addEventListener("click", () => onRefresh($("refresh")));
    $("save-place").addEventListener("click", onSaveOpen);
    $("map-open").addEventListener("click", onMapOpen);
    $("save-form").addEventListener("submit", onSave);
    $("save-cancel").addEventListener("click", () => { $("save-form").hidden = true; $("save-place").hidden = false; });
    loadStoredPlaces();
    setState("initial", "「現在地を取得」を押すか、「緯度・経度で指定」から地点を入力してください。");
  });
  window.HereRiskApp = { requestLocation };          // for the browser checks (tests/ui)
})();

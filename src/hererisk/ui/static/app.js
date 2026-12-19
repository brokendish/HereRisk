/*
 * HereRisk UI: the result screen (docs/ui/result-screen-v0.3.md). Manual requests only (a button press): current position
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
  let editing = null;         // {id, kind: "menu" | "rename" | "delete"}: one row at a time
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

  function icon(id, cls) {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("class", cls);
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

  // a button with an icon (or a name that may be cut) keeps its words in .u3-lbl
  const labelOf = (btn) => btn.querySelector(".u3-lbl") || btn;
  function setBusy(btn) {
    if (busy && busy !== btn) { labelOf(busy).textContent = busy.dataset.label; busy.disabled = false; }
    busy = btn || null;
    if (busy) {
      if (!busy.dataset.label) busy.dataset.label = labelOf(busy).textContent;
      labelOf(busy).textContent = "取得中…";
      busy.disabled = true;
    }
  }

  function setState(kind, message, retry) {
    // initial / locating / fetching / done / api_failed / position_failed
    const box = $("state");
    box.dataset.state = kind;
    box.className = "hr-banner hr-banner-row " + (kind === "api_failed" || kind === "position_failed" ? "err" : "info");
    box.replaceChildren(el("span", null, message));
    if (retry) {                                      // no answer, so no location card with its 再取得
      const b = smallButton("再取得", onRefresh);
      b.id = "retry";
      box.append(b);
    }
    box.hidden = !message;
    if (kind !== "locating" && kind !== "fetching") setBusy(null);
  }

  function clearResult() {
    for (const id of ["banners", "place", "nav", "hazards"]) $(id).replaceChildren();
    for (const id of ["banners", "place", "relation", "hazards"]) $(id).hidden = true;
    $("foot-notes").replaceChildren();
    window.HereRiskMap.around.hide();
    lastOk = false;
    lastAddress = null;
  }

  const ORIGIN_TAGS = { current: "現在地", typed: "指定地点", map: "地図で選んだ地点", place: "登録地点" };
  function showOrigin() {
    $("loc-origin").textContent = ORIGIN_TAGS[last.origin];
    $("loc-name").textContent = last.place ? last.place.name : "推定住所";
  }

  function iconButton(id, iconId, text, onClick) {
    const b = el("button", "hr-btn");
    b.type = "button";
    b.id = id;
    b.append(icon(iconId, "u3-ic"), document.createTextNode(text));
    b.addEventListener("click", onClick);
    return b;
  }

  function saveButton() {
    const b = iconButton("save-place", "icon-save", "この地点を登録", onSaveOpen);
    b.setAttribute("aria-expanded", "false");
    return b;
  }

  function renderPlace(view) {
    const card = el("section", "hr-card hr-loc");
    card.setAttribute("aria-label", "選択した地点");
    const a = view.address;
    const label = el("div", "hr-loc-label");
    const origin = el("span", "u3-idtag"), name = el("span", "hr-loc-name");
    origin.id = "loc-origin";
    name.id = "loc-name";
    label.append(origin, name);
    if (a && a.tag) label.append(el("span", "hr-tag", a.tag));
    if (a && a.chip) label.append(chip(a.chip, V.STATE_LABELS[a.chip], null, true));
    if (a && a.synthetic) label.append(el("span", "hr-tag", "合成データ"));
    card.append(label);
    const body = el("div", "u3-point-body"), main = el("div", "u3-point-main");
    main.append(el("div", a && !a.muted ? "hr-addr" : "hr-addr muted", a ? a.title : "住所の情報がありません"));
    if (a && a.candidates.length) {
      const c = el("div", "hr-cands");
      for (const name of a.candidates) c.append(chip("cand", name, null, true));
      main.append(c);
    }
    if (a) for (const n of a.notes) main.append(el("p", "hr-note tight", n));

    const meta = el("div", "hr-loc-meta");
    const e = view.elevation;
    const elev = el("div");
    elev.append(el("span", "hr-k", "標高"));
    elev.append(el("span", e && e.obtained ? "hr-v" : e && e.failed ? "hr-v err" : "hr-v muted", e ? e.title : "取得できませんでした"));
    if (e && e.message) elev.append(el("span", "hr-v-note", e.message));
    if (e && e.synthetic) elev.append(el("span", "hr-tag", "合成データ"));
    const pos = el("div");
    pos.append(el("span", "hr-k", "緯度・経度"), el("span", "hr-v mono", `${last.lat}, ${last.lon}`));
    meta.append(elev, pos);
    main.append(meta);
    const time = V.formatTime(view.evaluatedAt);
    if (time) main.append(el("div", "u3-times", `判定取得 ${time}（この画面で取得した時刻）`));
    const actions = el("div", "u3-point-actions");
    actions.append(iconButton("refresh", "icon-refresh", "再取得", onRefresh));
    if (last.origin !== "place") actions.append(saveButton());  // a saved place is saved already
    body.append(main, actions);
    const msg = el("p", "hr-note");
    msg.id = "save-msg";
    msg.setAttribute("role", "status");
    msg.hidden = true;
    card.append(body, msg);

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
    card.id = h.hz;
    card.tabIndex = -1;
    card.setAttribute("aria-label", h.name);
    card.dataset.kind = h.kind;
    card.dataset.state = h.state;
    const head = el("div", "hr-hz-head");
    const title = el("h3", "hr-hz-name");
    title.append(icon(h.icon, "hr-hz-icon"), document.createTextNode(h.name));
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
      b.addEventListener("click", onRefresh);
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
    const back = el("a", "u3-back", "状態の一覧に戻る");
    back.href = "#rel-title";
    back.addEventListener("click", (ev) => { ev.preventDefault(); goTo($("rel-title")); });
    card.append(back);
    return card;
  }

  // ---- 公式の想定区域との関係: a button per hazard, the card's own states, only a way to the card (Phase UI-3C)
  function goTo(target) {
    target.scrollIntoView({ block: "start" });                    // smooth or not: app.css (prefers-reduced-motion)
    target.focus({ preventScroll: true });
  }

  let flashTimer = null;
  function flash(card) {
    clearTimeout(flashTimer);
    for (const c of document.querySelectorAll(".u3-hl")) c.classList.remove("u3-hl");
    void card.offsetWidth;                                        // the same card again: the animation starts over
    card.classList.add("u3-hl");
    flashTimer = setTimeout(() => card.classList.remove("u3-hl"), 1800);
  }

  function renderNav(h) {
    const a = el("a", `u3-nav st-${h.nav.state} ${h.hz}`);
    a.href = "#" + h.hz;
    const st = el("span", "u3-nav-st");
    for (const it of h.nav.items) st.append(el("span", `u3-st ${it.state}`, it.count == null ? it.label : `${it.label} ${it.count}`));
    if (h.nav.note) st.append(el("small", null, h.nav.note));
    const arrow = el("span", "u3-nav-ar");
    arrow.setAttribute("aria-hidden", "true");
    a.append(icon(h.icon, "hr-hz-icon"), el("span", "u3-nav-nm", h.name), st, arrow);
    a.addEventListener("click", (ev) => { ev.preventDefault(); goTo($(h.hz)); flash($(h.hz)); });
    return a;
  }

  function render(view) {
    const banners = $("banners");
    if (view.sample || view.anySynthetic) {
      banners.append(el("div", "hr-banner sample", view.sample
        ? "合成データ（画面確認用）です。実在の地点の情報ではありません。地図の区域も合成データです。"
        : "合成データを含みます（「合成データ」の表示がある項目）。"));
    }
    if (view.sectionErrors) {
      const b = el("div", "hr-banner err hr-banner-row");
      const again = el("button", "hr-btn hr-btn-sm", "すべて再取得");
      again.type = "button";
      again.addEventListener("click", onRefresh);
      b.append(el("span", null, `${view.sectionErrors}件の項目を取得できませんでした（各カードに表示）。`), again);
      banners.append(b);
    }
    banners.hidden = !banners.childElementCount;
    window.HereRiskMap.around.show({ lat: last.lat, lon: last.lon }, view.mode);
    $("place").append(renderPlace(view));
    showOrigin();
    $("nav").append(...view.hazards.map(renderNav));
    $("hazards").append(...view.hazards.map(renderHazard));
    for (const id of ["place", "relation", "hazards"]) $(id).hidden = false;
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
      setState("api_failed", "Location APIに接続できませんでした。", true);
      return;
    }
    if (mine !== seq) return;                         // an older answer: never shown over a newer request
    const problem = V.httpProblem(status, body);
    if (problem) { setState("api_failed", problem, status !== 422); return; }     // 422: the same point is refused again
    const view = V.screenView(body);
    if (!view.ok) { setState("api_failed", view.problem, true); return; }
    render(view);
    lastOk = true;
    lastAddress = view.address && !view.address.muted ? view.address.title : null;
    setState("done", "");
  }

  function showCoordinates(open) {
    $("coords").hidden = !open;
    $("coord-toggle").setAttribute("aria-expanded", String(open));
  }
  function openCoordinates() {
    showCoordinates(true);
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

  async function onRefresh() {
    await requestLocation(last.lat, last.lon, last.origin, null, last.place);
    // the pressed button went away with the old answer: the keyboard goes on from the new one
    const again = $("refresh") || $("retry");
    if (again && document.activeElement === document.body) again.focus();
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
    showMessage($("places-msg"), text, err);
  }
  function saveMessage(text, err) {                               // on the location card, next to 「この地点を登録」
    showMessage($("save-msg"), text, err);
  }
  function showMessage(m, text, err) {
    m.className = "hr-banner " + (err ? "err" : "info");
    m.textContent = text;
    m.hidden = !text;
  }

  function markSelected() {
    for (const li of $("places-list").children) {
      const on = !!(last && last.place && li.dataset.id === last.place.id);
      li.classList.toggle("cur", on);
      const pick = li.querySelector(".u3-place-pick");
      if (on) pick.setAttribute("aria-current", "true"); else pick.removeAttribute("aria-current");
    }
  }

  function smallButton(text, onClick, cls) {
    const b = el("button", "hr-btn hr-btn-sm" + (cls ? " " + cls : ""), text);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }

  function renderPlaces() {
    // the list: one row per place (the name, and 「…」 for the rest); the menu and its forms go below the list,
    // never inside its 3-row scroll area (so they are never cut off)
    const list = $("places-list");
    list.replaceChildren();
    for (const p of places) {
      const li = el("li", "u3-place");
      li.dataset.id = p.id;
      const pick = el("button", "u3-place-pick");
      pick.type = "button";
      pick.title = p.name;                                        // the full name (a long one is cut on the row)
      pick.append(el("span", "u3-place-name u3-lbl", p.name));
      pick.addEventListener("click", () => onPick(p.id));
      const open = !!editing && editing.id === p.id;
      const more = el("button", "u3-more");
      more.type = "button";
      more.setAttribute("aria-label", `「${p.name}」の操作（名前を変更・削除）`);
      more.setAttribute("aria-expanded", String(open));
      more.append(icon("icon-more", "u3-ic"));
      more.addEventListener("click", () => { if (open) closeMenu(p.id); else edit(p.id, "menu"); });
      li.append(pick, more);
      list.append(li);
    }
    const scroll = places.length > 3;
    $("places-total").textContent = `${places.length}件 / ${P.MAX}件`;
    $("places-count").hidden = !scroll;
    $("places-count").textContent = scroll ? `全${places.length}件。リストの中をスクロールして選べます。` : "";
    $("places-empty").hidden = places.length > 0;
    renderMenu();
    markSelected();
  }

  function edit(id, kind) {
    const top = $("places-list").scrollTop;
    editing = { id, kind };
    placesMessage("");
    renderPlaces();
    $("places-list").scrollTop = top;
  }

  const rowOf = (id) => [...$("places-list").children].find((li) => li.dataset.id === id);
  function closeMenu(id) {
    editing = null;
    renderPlaces();
    rowOf(id).querySelector(".u3-more").focus();
  }

  function renderMenu() {
    const box = $("place-menu");
    box.replaceChildren();
    const p = editing && places.find((x) => x.id === editing.id);
    box.hidden = !p;
    if (!p) { editing = null; return; }
    const actions = el("div", "u3-pmenu-actions");
    const close = () => closeMenu(p.id);
    let first;
    if (editing.kind === "rename") {
      const form = el("form", "u3-pform");
      form.noValidate = true;
      const label = el("label", "hr-field", `「${p.name}」の新しい名前`);
      first = el("input");
      first.type = "text";
      first.maxLength = P.NAME_MAX;
      first.autocomplete = "off";
      first.value = p.name;
      label.append(first);
      const ok = el("button", "hr-btn hr-btn-sm hr-btn-strong", "保存");
      ok.type = "submit";
      actions.append(ok, smallButton("やめる", close));
      form.append(label, actions);
      form.addEventListener("submit", (ev) => { ev.preventDefault(); onRename(p.id, first.value); });
      box.append(form);
    } else if (editing.kind === "delete") {
      first = smallButton("削除する", () => onDelete(p.id), "u3-danger");
      actions.append(first, smallButton("やめる", close));
      box.append(el("p", null, `「${p.name}」を削除しますか？`), actions);
    } else {
      first = smallButton("名前を変更", () => edit(p.id, "rename"));
      actions.append(first, smallButton("削除", () => edit(p.id, "delete"), "u3-danger"), smallButton("閉じる", close));
      box.append(el("p", null, `「${p.name}」`), actions);
    }
    setTimeout(() => first.focus(), 0);
  }

  function store(next, tell, done) {
    const problem = P.save(storage, next);
    if (problem) { tell(problem, true); return false; }   // the stored list and the screen stay as they were
    places = next;
    editing = null;
    renderPlaces();
    tell(done, false);
    return true;
  }

  function onPick(id) {
    const p = places.find((x) => x.id === id);
    if (!p) return;
    editing = null;
    placesMessage("");
    renderPlaces();
    // a new request with the stored coordinates; nothing earlier is shown as the latest (no GPS tracking starts)
    requestLocation(p.lat, p.lon, "place", rowOf(id).querySelector(".u3-place-pick"), p);
  }

  function onRename(id, name) {
    const r = P.rename(places, id, name);
    if (r.problem) { placesMessage(r.problem, true); return; }
    const p = r.places.find((x) => x.id === id);
    if (!store(r.places, placesMessage, `名前を「${p.name}」に変更しました。`)) return;
    rowOf(id).querySelector(".u3-more").focus();
    if (last && last.place && last.place.id === id) {
      last.place.name = p.name;
      if (lastOk) showOrigin();
    }
  }

  function onDelete(id) {
    const p = places.find((x) => x.id === id);
    if (!store(P.remove(places, id).places, placesMessage, `「${p.name}」を削除しました。`)) return;
    if (last && last.place && last.place.id === id) {             // on screen: no saved place any more, only a point
      last.origin = "typed";
      last.place = null;
      if (lastOk) { showOrigin(); saveMessage(""); document.querySelector(".u3-point-actions").append(saveButton()); }
    }
  }

  function onSaveOpen() {
    if ($("save-form")) { closeSave(); return; }
    if (places.length >= P.MAX) { saveMessage(P.MSG.full, true); return; }
    saveMessage("");
    const form = el("form", "u3-reg");
    form.id = "save-form";
    form.noValidate = true;
    const label = el("label", "hr-field", "登録する名前（住所を確認してから保存）");
    const input = el("input");
    input.id = "save-name";
    input.type = "text";
    input.maxLength = P.NAME_MAX;
    input.autocomplete = "off";
    input.placeholder = "例：自宅";
    input.value = lastAddress ? lastAddress.slice(0, P.NAME_MAX) : "";
    label.append(input);
    const actions = el("div", "u3-reg-actions");
    const ok = el("button", "hr-btn hr-btn-sm hr-btn-strong", "保存");
    ok.type = "submit";
    actions.append(ok, smallButton("やめる", closeSave));
    form.append(label, actions);
    form.addEventListener("submit", onSave);
    $("save-msg").before(form);
    $("save-place").setAttribute("aria-expanded", "true");
    input.focus();
  }

  function closeSave() {
    $("save-form").remove();
    $("save-place").setAttribute("aria-expanded", "false");
    $("save-place").focus();
  }

  function onSave(ev) {
    ev.preventDefault();
    const id = window.crypto && typeof window.crypto.randomUUID === "function" ? "p-" + window.crypto.randomUUID() : undefined;
    const r = P.add(places, $("save-name").value, last.lat, last.lon, id);
    if (r.problem) { saveMessage(r.problem, true); return; }
    const done = `「${r.place.name}」を「よく確認する場所」に登録しました（${r.places.length}件 / ${P.MAX}件）。`;
    if (!store(r.places, saveMessage, done)) return;
    last.origin = "place";                                       // the answer on screen is this saved place's now
    last.place = { id: r.place.id, name: r.place.name };
    showOrigin();
    markSelected();
    $("save-form").remove();
    $("save-place").remove();
    $("refresh").focus();
  }

  function loadStoredPlaces() {
    const r = P.load(storage);
    places = r.places;
    renderPlaces();
    if (r.problem) placesMessage(r.problem, true);
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("locate").addEventListener("click", onLocate);
    $("coord-toggle").addEventListener("click", () => showCoordinates($("coords").hidden));
    $("coords").addEventListener("submit", onCoords);
    $("map-open").addEventListener("click", onMapOpen);
    loadStoredPlaces();
    setState("initial", "「現在地を調べる」「地図から選ぶ」「座標で指定」のどれかで地点を選んでください。");
  });
  window.HereRiskApp = { requestLocation };          // for the browser checks (tests/ui)
})();

/*
 * HereRisk UI (Phase UI-1): the result screen. Manual requests only (a button press): current position
 * (browser Geolocation, asked only on that press) or typed coordinates -> GET /api/v1/location on the same
 * origin (the UI server relays it to the Location API). Every text from the API is inserted with
 * textContent (never as HTML). A newer request makes older answers obsolete: they are dropped, never shown.
 */
(function () {
  "use strict";
  const V = window.HereRiskView;
  const $ = (id) => document.getElementById(id);
  let seq = 0;                // the newest request; an answer of an older one is ignored
  let controller = null;      // aborts the previous fetch
  let last = null;            // last coordinates sent (for 再取得)

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = String(text);
    return e;
  }

  function setState(kind, message) {
    // initial / locating / fetching / done / api_failed / position_failed
    const box = $("state");
    box.dataset.state = kind;
    box.textContent = message || "";
    box.hidden = !message;
    $("refresh").disabled = !last || kind === "locating" || kind === "fetching";
  }

  function clearResult() {
    $("result").replaceChildren();
    $("result").hidden = true;
  }

  function badge(text, cls) {
    return el("span", "badge " + (cls || ""), text);
  }

  function renderPlace(view) {
    const card = el("section", "card place");
    card.append(el("h2", null, "現在地の情報"));
    const a = view.address;
    const addr = el("div", "row");
    addr.append(el("div", "label", "推定住所"));
    const av = el("div", "value");
    if (a) {
      av.append(el("div", "main", a.title));
      if (a.status === "available" && a.estimated) av.append(badge("推定（付近）", "muted"));
      if (a.synthetic) av.append(badge("合成データ", "synthetic"));
      for (const line of a.lines) av.append(el("div", "sub", line));
      if (a.notice) av.append(el("div", "note", a.notice));
      if (a.source) av.append(el("div", "source", "出典: " + a.source));
    } else {
      av.append(el("div", "main", "住所の情報がありません"));
    }
    addr.append(av);
    const e = view.elevation;
    const elev = el("div", "row");
    elev.append(el("div", "label", "標高"));
    const ev = el("div", "value");
    if (e) {
      ev.append(el("div", "main", e.title));
      if (e.synthetic) ev.append(badge("合成データ", "synthetic"));
      for (const line of e.lines) ev.append(el("div", "sub", line));
      if (e.notice) ev.append(el("div", "note", e.notice));
      if (e.source) ev.append(el("div", "source", "出典: " + e.source));
    } else {
      ev.append(el("div", "main", "取得できませんでした"));
    }
    elev.append(ev);
    const pos = el("div", "row");
    pos.append(el("div", "label", "緯度・経度"));
    const loc = view.location || {};
    pos.append(el("div", "value mono", `${loc.lat}, ${loc.lon}`));
    const time = el("div", "row");
    time.append(el("div", "label", "取得時刻"));
    time.append(el("div", "value", V.formatTime(view.evaluatedAt) || "—"));
    card.append(addr, elev, pos, time);
    return card;
  }

  function renderHazard(h) {
    const card = el("article", "card hazard tone-" + h.tone);
    const head = el("div", "hazard-head");
    head.append(el("h3", null, h.name), el("span", "status tone-" + h.tone, h.label));
    if (h.synthetic) head.append(badge("合成データ", "synthetic"));
    card.append(head);
    for (const d of h.details) card.append(el("p", "detail", d));
    if (h.results.length) {
      const list = el("ul", "results");
      h.results.forEach((r, i) => {                       // one item per result: nothing merged
        const li = el("li", "result");
        li.append(el("div", "result-no", `結果 ${i + 1}`));
        if (r.classLabel) li.append(el("div", "class", "原典の分類: " + r.classLabel + (r.classCode ? `（コード ${r.classCode}）` : "")));
        for (const d of r.details) li.append(el("div", "sub", d));
        if (r.source) li.append(el("div", "source", "出典: " + r.source));
        list.append(li);
      });
      card.append(list);
    }
    if (h.searched && h.searched.length) {
      card.append(el("div", "sub", "検索したデータ: " + h.searched.join(" / ")));
    }
    if (h.sources.length) {
      const list = el("ul", "sources");
      for (const s of h.sources) {
        const li = el("li");
        const parts = [s.text];
        if (s.relation) parts.push(s.relation);
        const counts = [];
        if (s.zones) counts.push(`区域 ${s.zones}`);
        if (s.boundaryContacts) counts.push(`境界線上 ${s.boundaryContacts}`);
        if (s.unknowns) counts.push(`判定保留の区域 ${s.unknowns}`);
        if (counts.length) parts.push("このソースの該当: " + counts.join("・"));
        li.append(el("div", null, parts.filter(Boolean).join(" — ")));
        if (s.attribution) li.append(el("div", "source", s.attribution));
        list.append(li);
      }
      card.append(el("div", "label small", "ソースごとの結果"), list);
    }
    if (h.notice) card.append(el("p", "note", h.notice));
    for (const c of h.cautions) card.append(el("p", "note", c));
    return card;
  }

  function render(view) {
    const out = $("result");
    out.replaceChildren();
    if (view.sample || view.anySynthetic) {
      out.append(el("div", "banner synthetic", view.sample
        ? "合成データ（画面確認用）です。実在の地点の情報ではありません。"
        : "合成データを含みます（「合成データ」の表示がある項目）。"));
    }
    if (view.sectionErrors) out.append(el("div", "banner warn", `${view.sectionErrors}件の項目を取得できませんでした（各カードに表示）。`));
    out.append(renderPlace(view));
    const hz = el("section", "hazards");
    hz.append(el("h2", null, "公式の想定区域との関係"));
    for (const h of view.hazards) hz.append(renderHazard(h));
    out.append(hz);
    if (view.notice) out.append(el("p", "service-notice", view.notice));
    out.hidden = false;
  }

  async function requestLocation(latText, lonText) {
    const mine = ++seq;
    if (controller) controller.abort();
    controller = new AbortController();
    last = { lat: latText, lon: lonText };
    clearResult();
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
    render(view);
    setState("done", "");
  }

  function onCoords(ev) {
    ev.preventDefault();
    const lat = $("lat").value, lon = $("lon").value;
    if (!V.validCoordinateText(lat, lon)) {
      clearResult();
      setState("api_failed", "緯度は -90〜90、経度は -180〜180 の十進数（小数は15桁まで、空白なし）で入力してください。");
      return;
    }
    requestLocation(lat, lon);
  }

  function onLocate() {
    const mine = ++seq;
    if (controller) controller.abort();
    clearResult();
    if (!("geolocation" in navigator)) {
      setState("position_failed", "このブラウザでは位置情報を利用できません。緯度・経度を入力してください。");
      return;
    }
    setState("locating", "現在地を取得しています…");
    navigator.geolocation.getCurrentPosition((pos) => {
      if (mine !== seq) return;
      const lat = V.coordinateText(pos.coords.latitude), lon = V.coordinateText(pos.coords.longitude);
      if (lat === null || lon === null) { setState("position_failed", V.geolocationProblem(2)); return; }
      $("lat").value = lat;
      $("lon").value = lon;
      requestLocation(lat, lon);
    }, (err) => {
      if (mine !== seq) return;
      setState("position_failed", V.geolocationProblem(err && err.code));
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  }

  function onRefresh() {
    if (last) requestLocation(last.lat, last.lon);
  }

  document.addEventListener("DOMContentLoaded", () => {
    $("locate").addEventListener("click", onLocate);
    $("coords").addEventListener("submit", onCoords);
    $("refresh").addEventListener("click", onRefresh);
    setState("initial", "「現在地を取得」を押すか、緯度・経度を入力してください。");
  });
  window.HereRiskApp = { requestLocation };          // for the browser checks (tests/ui)
})();

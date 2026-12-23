// The globe tab's 2D map: vector streets (MapLibre + OpenFreeMap), 3D buildings,
// a Google-style navigator and Ask JARVIS.
//
// Python does the thinking (actions/maps_core.py: geocoding, OSRM routing,
// nearby search, saved places, Ask JARVIS); this page draws it. Requests go out
// through the page title ("req:map:<json>:<n>", read by hub_globe), answers come
// back through globe.map.result(). MapLibre only repaints when something moves;
// the route's flowing light ticks at ~14 fps and only while a route is on screen.
(function () {
  "use strict";
  const ml = window.maplibregl, I = window.MapIcons, ic = I.svg;
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const STYLE = "https://tiles.openfreemap.org/styles/liberty";
  const MODES = [["car", "Drive"], ["bike", "Cycle"], ["foot", "Walk"], ["plane", "Fly"]];
  const CATS = [["Restaurants", "restaurant", "food"], ["Coffee", "coffee", "coffee"], ["Groceries", "groceries", "cart"],
    ["Gas", "gas station", "fuel"], ["Pharmacies", "pharmacy", "plus"], ["Parks", "park", "tree"], ["ATMs", "atm", "card"],
    ["Gyms", "gym", "gym"], ["Hotels", "hotel", "bed"], ["Malls", "mall", "bag"]];
  const ASKS = ["Dinner with the whole family", "A quiet café to study", "Something fun to do tonight", "Breakfast spot nearby"];
  const PLACE_ICON = {home: "home", work: "work", office: "work", school: "cap", uni: "cap", university: "cap", gym: "gym"};
  const pref = (k, v) => { try { if (v === undefined) return localStorage.getItem("map." + k); localStorage.setItem("map." + k, v); } catch (e) { return null; } };
  const st = {map: null, base: null, theme: pref("theme") || (document.documentElement.dataset.theme === "light" ? "day" : "night"), pitch: pref("3d") === "0" ? 0 : 50, mode: "car", from: null, to: null,
    me: null, route: null, routeGeo: null, places: {}, mk: {}, res: [], n: 0, id: 0, wait: {}, ready: false};

  // ── talking to Python ────────────────────────────────────────────────
  const q = [];
  let pumping = false;
  function req(op, payload) {                       // queued: two titles in one tick can coalesce
    const id = ++st.id;
    q.push(Object.assign({op, id}, payload || {}));
    if (!pumping) pump();
    return id;
  }
  function raw(t) { q.push({raw: t}); if (!pumping) pump(); }
  function pump() {
    const m = q.shift();
    if (!m) { pumping = false; return; }
    pumping = true;
    document.title = m.raw ? m.raw + ":" + (++st.n) : "req:map:" + encodeURIComponent(JSON.stringify(m)) + ":" + (++st.n);
    setTimeout(pump, 70);
  }

  // ── the look: OpenFreeMap "liberty" by day, recoloured for night ─────
  const N = {bg: "#0a1222", res: "#0f1a2e", park: "#0f3d2b", wood: "#0d3324", grass: "#11402d", water: "#0a2c55", wline: "#1560a8",
    sand: "#29251a", ice: "#1c2a3d", bld: "#17233b", motor: "#f5a524", trunk: "#f0c552", sec: "#8291b8", minor: "#26334f",
    path: "#34476b", casing: "#050b17", rail: "#3a4868", border: "#9a7cf0", text: "#e2eaff", halo: "#08101e", road: "#a7b6da",
    wtext: "#71b8ff", poi: "#ffc98a"};
  function nightStyle(base) {
    const s = JSON.parse(JSON.stringify(base));
    for (const l of s.layers) {
      const id = l.id, p = l.paint = l.paint || {};
      if (l.type === "background") p["background-color"] = N.bg;
      else if (l.type === "raster") { p["raster-opacity"] = 0.07; p["raster-saturation"] = -0.7; }
      else if (l.type === "fill") {
        const c = /water/.test(id) ? N.water : /park/.test(id) ? N.park : /wood/.test(id) ? N.wood : /grass|pitch|cemetery|wetland|track/.test(id) ? N.grass
          : /sand/.test(id) ? N.sand : /ice/.test(id) ? N.ice : /hospital/.test(id) ? "#2b1628" : /school/.test(id) ? "#1f1d3a"
          : /building/.test(id) ? N.bld : /aeroway/.test(id) ? "#18213a" : N.res;
        p["fill-color"] = c;
        if ("fill-outline-color" in p) p["fill-outline-color"] = /park/.test(id) ? "#1d7a52" : c;
        if (p["fill-pattern"]) { delete p["fill-pattern"]; p["fill-color"] = "#1a2541"; }
      } else if (l.type === "fill-extrusion") {          // towers lit from below, taller = brighter
        p["fill-extrusion-color"] = ["interpolate", ["linear"], ["coalesce", ["get", "render_height"], 0], 0, "#1a2742", 25, "#22396a", 80, "#2f58a8", 200, "#4f86ff"];
        p["fill-extrusion-opacity"] = 0.9;
      } else if (l.type === "line") {
        p["line-color"] = /casing/.test(id) ? N.casing : /water/.test(id) ? N.wline : /motorway/.test(id) ? N.motor
          : /trunk_primary/.test(id) ? N.trunk : /secondary_tertiary/.test(id) ? N.sec : /rail/.test(id) ? N.rail
          : /path|pedestrian/.test(id) ? N.path : /boundary/.test(id) ? N.border : /aeroway/.test(id) ? "#2a3654"
          : /park_outline/.test(id) ? "#1d7a52" : N.minor;
        if (/^tunnel/.test(id)) p["line-opacity"] = 0.45;
      } else if (l.type === "symbol" && !/shield|one_way/.test(id)) {
        p["text-color"] = /water/.test(id) ? N.wtext : /poi|airport/.test(id) ? N.poi : /highway-name/.test(id) ? N.road : N.text;
        p["text-halo-color"] = N.halo; p["text-halo-width"] = 1.3; p["text-halo-blur"] = 0.4;
      }
    }
    s.light = {anchor: "viewport", color: "#bcd4ff", intensity: 0.38};
    return s;
  }
  function dayStyle(base) {
    const s = JSON.parse(JSON.stringify(base));
    for (const l of s.layers) if (l.type === "fill-extrusion") {
      l.paint["fill-extrusion-color"] = ["interpolate", ["linear"], ["coalesce", ["get", "render_height"], 0], 0, "#e6e0d6", 40, "#dedad3", 120, "#cbd4e6", 260, "#b3c4e8"];
    }
    return s;
  }
  const FALLBACK = {version: 8, sources: {esri: {type: "raster", tileSize: 256, maxzoom: 16, attribution: "Esri, HERE, Garmin, © OpenStreetMap",
    tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"]}},
    layers: [{id: "background", type: "background", paint: {"background-color": N.bg}}, {id: "esri", type: "raster", source: "esri"}]};
  const styleFor = () => st.base ? (st.theme === "day" ? dayStyle(st.base) : nightStyle(st.base)) : FALLBACK;
  const RT = () => st.theme === "day" ? {a: "#1a73e8", b: "#7b4dff", casing: "#ffffff", glow: "#1a73e8"} : {a: "#38bdf8", b: "#a78bfa", casing: "#041022", glow: "#38bdf8"};

  // ── the map ──────────────────────────────────────────────────────────
  function build() {
    if (st.map) return;
    const probe = document.createElement("canvas");
    if (!ml || !(probe.getContext("webgl2") || probe.getContext("webgl"))) throw new Error("no webgl");
    st.map = new ml.Map({container: "map", style: FALLBACK, center: [46.7, 24.7], zoom: 11, pitch: 0, maxPitch: 65,
      attributionControl: {compact: true}, fadeDuration: 150, dragRotate: true});
    st.map.addControl(new ml.NavigationControl({visualizePitch: true}), "bottom-right");
    st.map.on("style.load", () => { st.ready = true; routeLayers(); });
    fetch(STYLE).then(r => r.json()).then(j => { st.base = j; st.map.setStyle(styleFor(), {diff: false}); })
      .catch(() => status("Street detail is unreachable right now -- showing a simple map."));
    st.map.on("contextmenu", e => menu(e.lngLat));
    const POI = ["poi_r1", "poi_r7", "poi_r20", "poi_transit", "airport"];
    const poiAt = pt => st.map.queryRenderedFeatures(pt, {layers: POI.filter(id => st.map.getLayer(id))})[0];
    st.map.on("click", e => { const f = poiAt(e.point); if (f) poiCard(f, e.lngLat); });
    st.map.on("mousemove", e => { st.map.getCanvas().style.cursor = poiAt(e.point) ? "pointer" : ""; });
    controls();
    req("places"); req("locate");
  }
  function controls() {
    const box = document.createElement("div"); box.id = "mctl";
    box.innerHTML = `<button data-c="theme" title="Day / night">${ic(st.theme === "day" ? "moon" : "sun")}</button>
      <button data-c="3d" class="${st.pitch ? "on" : ""}" title="3D buildings">${ic("cube")}</button>
      <button data-c="me" title="Where am I">${ic("locate")}</button><button data-c="fs" title="Full screen">${ic("expand")}</button>`;
    box.onclick = e => { const b = e.target.closest("button"); if (!b) return; const c = b.dataset.c;
      if (c === "theme") { st.theme = st.theme === "day" ? "night" : "day"; pref("theme", st.theme); b.innerHTML = ic(st.theme === "day" ? "moon" : "sun");
        document.body.classList.toggle("mapday", st.theme === "day"); st.map.setStyle(styleFor(), {diff: false}); }
      else if (c === "3d") { st.pitch = st.pitch ? 0 : 50; pref("3d", st.pitch ? "1" : "0"); b.classList.toggle("on", !!st.pitch);
        st.map.easeTo({pitch: st.pitch, bearing: st.pitch ? -18 : 0, duration: 900}); }
      else if (c === "me") { if (st.me) st.map.flyTo({center: [st.me.lon, st.me.lat], zoom: 15.5, pitch: st.pitch, duration: 1200}); req("locate"); }
      else raw("req:fullscreen"); };
    document.body.appendChild(box);
    document.body.classList.toggle("mapday", st.theme === "day");
  }
  function pad() { const w = innerWidth < 980 ? 320 : 380; return {left: w + 30, top: 110, right: 80, bottom: 60}; }
  function fit(pts) {                                  // pts: [[lat, lon], ...]
    if (!pts.length) return;
    if (pts.length === 1) return st.map.flyTo({center: [pts[0][1], pts[0][0]], zoom: 15, pitch: st.pitch, duration: 1000});
    const b = new ml.LngLatBounds();
    pts.forEach(p => b.extend([p[1], p[0]]));
    const bearing = st.pitch ? -18 : 0, cam = st.map.cameraForBounds(b, {padding: pad(), maxZoom: 16, bearing});
    if (cam) st.map.flyTo(Object.assign(cam, {zoom: cam.zoom - (st.pitch ? .35 : 0), pitch: st.pitch, bearing, duration: 1100}));
  }

  // ── markers (DOM: a handful, cheap, crisp) ───────────────────────────
  function clear(kind) { (st.mk[kind] || []).forEach(m => m.remove()); st.mk[kind] = []; }
  function marker(kind, lat, lon, html, cls, onClick, anchor) {
    const el = document.createElement("div"); el.className = "mk " + (cls || ""); el.innerHTML = html;
    if (onClick) el.addEventListener("click", ev => { ev.stopPropagation(); onClick(); });
    const m = new ml.Marker({element: el, anchor: anchor || "center"}).setLngLat([lon, lat]).addTo(st.map);
    (st.mk[kind] = st.mk[kind] || []).push(m);
    return el;
  }
  const pinHtml = (color, icon, label, n) => `<div class="pin" style="--c:${color}${n != null ? `;animation-delay:${n * 45}ms` : ""}">
    <svg viewBox="0 0 32 42" class="drop"><path d="M16 41S3 26.5 3 15.5a13 13 0 0 1 26 0C29 26.5 16 41 16 41z"/></svg><i>${ic(icon, 15)}</i>${label ? `<b>${esc(label)}</b>` : ""}</div>`;
  function drawMe() {
    clear("me");
    if (st.me) marker("me", st.me.lat, st.me.lon, '<div class="me"><span></span></div>', "", null);
  }

  // ── the route: glow + casing + gradient core + flowing light ─────────
  const EMPTY = {type: "FeatureCollection", features: []};
  function routeLayers() {
    const m = st.map, c = RT();
    if (!m.getSource("rt")) m.addSource("rt", {type: "geojson", lineMetrics: true, data: st.routeGeo || EMPTY});
    const before = m.getLayer("waterway_line_label") ? "waterway_line_label" : undefined;   // above buildings, under labels
    const w = k => ["interpolate", ["exponential", 1.4], ["zoom"], 8, k * .45, 13, k, 18, k * 2.6];
    const lay = (id, paint) => { if (!m.getLayer(id)) m.addLayer({id, type: "line", source: "rt", layout: {"line-cap": "round", "line-join": "round"}, paint}, before); };
    lay("rt-glow", {"line-color": c.glow, "line-width": w(20), "line-blur": 10, "line-opacity": .45});
    lay("rt-case", {"line-color": c.casing, "line-width": w(11)});
    lay("rt-core", {"line-width": w(7), "line-gradient": grad(1)});
    lay("rt-flow", {"line-color": "#ffffff", "line-width": w(2.6), "line-opacity": .85, "line-dasharray": DASH[0]});
  }
  function grad(p) {                                   // the gradient core, drawn in up to progress p
    const c = RT(), g = ["interpolate", ["linear"], ["line-progress"], 0, c.a, 1, c.b];
    return p >= 1 ? g : ["case", ["<=", ["line-progress"], Math.max(.001, p)], g, "rgba(0,0,0,0)"];
  }
  const DASH = [[0, 4, 3], [.5, 4, 2.5], [1, 4, 2], [1.5, 4, 1.5], [2, 4, 1], [2.5, 4, .5], [3, 4, 0],
    [0, .5, 3, 3.5], [0, 1, 3, 3], [0, 1.5, 3, 2.5], [0, 2, 3, 2], [0, 2.5, 3, 1.5], [0, 3, 3, 1], [0, 3.5, 3, .5]];
  let flowT = 0, flowI = 0, drawT0 = 0;
  function tick(t) {
    const m = st.map, live = st.routeGeo && st.ready && document.body.classList.contains("mapmode") && !document.hidden;
    if (!live) { flowT = 0; return; }
    if (drawT0) {                                      // draw-in: the line grows from you to them
      const p = Math.min(1, (t - drawT0) / 950), e = 1 - Math.pow(1 - p, 3);
      if (m.getLayer("rt-core")) m.setPaintProperty("rt-core", "line-gradient", grad(e));
      if (p >= 1) drawT0 = 0;
    }
    if (t - flowT > 70 && m.getLayer("rt-flow")) { flowT = t; flowI = (flowI + 1) % DASH.length; m.setPaintProperty("rt-flow", "line-dasharray", DASH[flowI]); }
    requestAnimationFrame(tick);
  }
  function setRoute(line) {
    st.routeGeo = line && line.length ? {type: "Feature", properties: {}, geometry: {type: "LineString", coordinates: line.map(p => [p[1], p[0]])}} : null;
    const src = st.ready && st.map.getSource("rt");
    if (src) src.setData(st.routeGeo || EMPTY);
    if (st.routeGeo) { drawT0 = performance.now(); if (!flowT) { flowT = 1; requestAnimationFrame(tick); } }
  }

  // ── popups ───────────────────────────────────────────────────────────
  let pop = null;
  function popup(lngLat, html, onClick) {
    if (pop) pop.remove();
    pop = new ml.Popup({closeButton: false, className: "mpop", offset: 14, maxWidth: "260px"}).setLngLat(lngLat).setHTML(html).addTo(st.map);
    pop.getElement().addEventListener("click", ev => { const a = ev.target.closest("[data-a]"); if (a) { pop.remove(); onClick(a.dataset.a); } });
  }
  function menu(ll) {
    popup(ll, `<div class="ctx"><b data-a="go">${ic("route", 15)} Directions here</b><b data-a="me">${ic("locate", 15)} I'm here</b><b data-a="save">${ic("star", 15)} Save this place</b></div>`, a => {
      const pt = {name: "Dropped pin", lat: ll.lat, lon: ll.lng};
      if (a === "me") { req("setme", {lat: ll.lat, lon: ll.lng}); window.globe.map.setMe({lat: ll.lat, lon: ll.lng, label: "Your location", source: "device"}); status("Got it -- this is where you are."); }
      else if (a === "go") setDest(pt);
      else { view("home"); $("saveForm").style.display = "flex"; $("sWhere").value = `${ll.lat.toFixed(5)},${ll.lng.toFixed(5)}`; $("sName").focus(); }
    });
  }
  function poiCard(f, ll) {
    const p = f.properties || {}, name = p.name_en || p.name || "Place", kind = String(p.subclass || p.class || "").replace(/_/g, " ");
    const [icon, color] = I.kind(kind), at = f.geometry && f.geometry.coordinates ? {lat: f.geometry.coordinates[1], lon: f.geometry.coordinates[0]} : {lat: ll.lat, lon: ll.lng};
    popup([at.lon, at.lat], `<div class="pcard"><div class="ph"><i style="--c:${color}">${ic(icon, 16)}</i><div><b>${esc(name)}</b><small>${esc(kind)}${st.me ? " · " + dist(km(st.me, at) * 1000) : ""}</small></div></div>
      <div class="pa"><span data-a="go">${ic("route", 14)} Directions</span><span data-a="save">${ic("star", 14)} Save</span></div></div>`, a => {
      if (a === "go") setDest({name, lat: at.lat, lon: at.lon});
      else { view("home"); $("saveForm").style.display = "flex"; $("sName").value = ""; $("sWhere").value = `${at.lat.toFixed(5)},${at.lon.toFixed(5)}`; $("sName").focus(); }
    });
  }

  // ── the panel ────────────────────────────────────────────────────────
  function panel() {
    const nav = document.createElement("div"); nav.id = "nav"; nav.dataset.v = "home";
    nav.innerHTML = `
      <div class="sbar"><span class="si">${ic("search")}</span><input id="mTo" placeholder="Search places, addresses, Home…" autocomplete="off">
        <button id="mBack" class="x" title="Clear">${ic("close", 16)}</button><button id="mDir" title="Directions">${ic("route")}</button></div>
      <button id="askBtn"><span>${ic("spark", 16)}</span>Ask JARVIS</button>
      <div id="sugg"></div>
      <section class="v-route"><div class="fld"><span class="dot o"></span><input id="mFrom" placeholder="My location"><button id="mSwap" title="Swap">${ic("swap", 16)}</button></div>
        <div class="modes">${MODES.map(([k, n]) => `<button data-m="${k}" class="${k === "car" ? "on" : ""}">${ic(k, 19)}<em>${n}</em><small></small></button>`).join("")}</div>
        <div id="sum"><div class="eta"><span id="mEta"></span><i id="mArr"></i></div><div class="meta" id="mMeta"></div></div>
        <div id="steps"></div></section>
      <section class="v-ask"><div class="askbox"><input id="askIn" placeholder="Ask about places near you…" autocomplete="off"><button id="askGo">${ic("send", 17)}</button></div>
        <div class="chips" id="askChips">${ASKS.map(a => `<span>${esc(a)}</span>`).join("")}</div><div id="askOut"></div></section>
      <section class="v-list"><div id="res"></div></section>
      <section class="v-home"><h5>Saved places</h5><div class="chips" id="mPlaces"></div>
        <div id="saveForm"><div class="fld"><span class="si">${ic("star", 15)}</span><input id="sName" placeholder="Name -- Home, Work, School…"></div>
          <div class="fld"><span class="si">${ic("pin", 15)}</span><input id="sWhere" placeholder="Address or place (or “here”)"><button id="sOk">Save</button></div></div>
        <h5>Try</h5><div class="hint">Right-click the map for directions or to save a spot · click any place label for details</div></section>
      <div id="mstat"></div>`;
    document.body.appendChild(nav);
    nav.insertAdjacentHTML("beforeend", '<svg width="0" height="0" style="position:absolute"><defs><linearGradient id="mapAi" x1="0" y1="0" x2="1" y2="1">'
      + '<stop offset="0" stop-color="#38bdf8"/><stop offset="1" stop-color="#a855f7"/></linearGradient></defs></svg>');
    const cats = document.createElement("div"); cats.id = "cats";
    cats.innerHTML = CATS.map(([n, qq, icon]) => `<span data-q="${qq}" style="--c:${I.kind(qq)[1]}">${ic(icon, 15)}${n}</span>`).join("");
    cats.onclick = e => { const s = e.target.closest("span"); if (s) near(s.dataset.q, s.textContent); };
    document.body.appendChild(cats);

    $("mTo").onkeydown = e => {
      const items = [...$("sugg").querySelectorAll("div[data-i]")], open = $("sugg").style.display === "flex";
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { if (!open || !items.length) return; e.preventDefault();
        st.sel = ((st.sel ?? -1) + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
        items.forEach((d, i) => d.classList.toggle("sel", i === st.sel)); }
      else if (e.key === "Enter") { if (open && st.sel != null && items[st.sel]) items[st.sel].click(); else if (st.to) go(); else search($("mTo").value); }
      else if (e.key === "Escape") hideSugg(); };
    $("mTo").oninput = () => { clearTimeout(st.sugT); const v = $("mTo").value.trim(); st.to = null; st.sel = null;
      if (v.length < 2) return hideSugg(); st.sugT = setTimeout(() => req("suggest", {q: v}), 220); };
    $("mTo").onfocus = () => { if ($("mTo").value.trim().length >= 2 && $("sugg").children.length) $("sugg").style.display = "flex"; };
    $("mBack").onclick = reset;
    $("mDir").onclick = () => { view("route"); if (st.to || $("mTo").value.trim()) go(); else $("mTo").focus(); };
    $("mFrom").onkeydown = e => { if (e.key === "Enter") go(); };
    $("mSwap").onclick = () => { const a = $("mFrom").value, b = $("mTo").value; $("mFrom").value = b; $("mTo").value = a; [st.from, st.to] = [st.to, st.from]; if (b || a) go(); };
    nav.querySelector(".modes").onclick = e => { const b = e.target.closest("button"); if (!b || b.disabled) return;
      st.mode = b.dataset.m; paintModes(st.route && st.route.eta); if (st.route) go(); };
    $("askBtn").onclick = () => { view(nav.dataset.v === "ask" ? "home" : "ask"); if (nav.dataset.v === "ask") $("askIn").focus(); };
    $("askGo").onclick = () => ask($("askIn").value); $("askIn").onkeydown = e => e.key === "Enter" && ask($("askIn").value);
    $("askChips").onclick = e => { const s = e.target.closest("span"); if (s) { $("askIn").value = s.textContent; ask(s.textContent); } };
    $("sOk").onclick = savePlace; $("sWhere").onkeydown = e => e.key === "Enter" && savePlace();
    document.addEventListener("keydown", e => { if (e.key === "Escape" && document.body.classList.contains("mapmode") && document.activeElement.tagName !== "INPUT") reset(); });
  }
  function view(v) { $("nav").dataset.v = v; document.body.classList.toggle("routing", v === "route"); }
  function reset() {
    st.to = st.from = st.route = null; st.res = []; st.wait = {}; $("mTo").value = ""; $("mFrom").value = ""; hideSugg();
    clear("res"); clear("dest"); clear("step"); setRoute(null); $("sum").style.display = "none"; $("steps").innerHTML = ""; $("res").innerHTML = "";
    paintModes(); view("home"); status("");
  }
  function status(t, busy) { const s = $("mstat"); if (!s) return; s.textContent = t || ""; s.classList.toggle("busy", !!busy); }
  function paintModes(eta) {
    document.querySelectorAll("#nav .modes button").forEach(b => {
      b.classList.toggle("on", b.dataset.m === st.mode);
      const e = eta && eta[b.dataset.m]; b.querySelector("small").textContent = e ? dur(e.duration_s) : (eta ? "--" : "");
      b.disabled = !!eta && !e;
    });
  }
  const dur = s => { let m = Math.round(s / 60); if (m < 1) return "<1 min"; const h = Math.floor(m / 60); m %= 60; return h >= 24 ? `${Math.floor(h / 24)}d ${h % 24}h` : h ? `${h} h ${m} min` : `${m} min`; };
  const dist = m => m < 950 ? `${Math.round(m)} m` : m < 20000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m / 1000)} km`;
  function km(a, b) { const r = Math.PI / 180, dl = (b.lat - a.lat) * r, dn = (b.lon - a.lon) * r;
    const h = Math.sin(dl / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dn / 2) ** 2; return 12742 * Math.asin(Math.sqrt(h)); }
  function nearPoint() {                               // looking somewhere else? search there, not at home
    const c = st.map.getCenter(), v = {lat: c.lat, lon: c.lng};
    return st.me && km(v, st.me) > 1.5 ? Object.assign(v, {label: "this area"}) : null;
  }

  function go() {
    const to = st.to || $("mTo").value.trim(); if (!to) return $("mTo").focus();
    const from = st.from || ($("mFrom").value.trim() || null);
    hideSugg(); view("route"); status("Finding the best route…", true);
    st.wait.route = req("route", {to, from, mode: st.mode});
  }
  function setDest(p) { st.to = p; $("mTo").value = p.name || ""; hideSugg(); go(); }
  function search(qs) {                               // Enter with no pick: every match, as pins + a list
    qs = (qs || "").trim(); if (!qs) return $("mTo").focus();
    hideSugg(); status(`Searching for “${qs}”…`, true); st.wait.near = req("search", {q: qs});
  }
  function showRoute(r) {
    if (r.error) { status(r.error); return; }
    st.route = r; st.mode = r.mode; paintModes(r.eta || {}); view("route");
    clear("res"); $("res").innerHTML = ""; $("sum").style.display = "block";
    const t = r.mode === "plane" ? r.door_s : r.duration_s;
    $("mEta").textContent = dur(r.duration_s);
    $("mArr").textContent = "arrive " + new Date(Date.now() + t * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
    $("mMeta").innerHTML = `${ic(r.mode, 14)} ${dist(r.distance_m)}${r.estimate ? " · estimate" : ""} · to <b>${esc(r.to.name || "")}</b>`;
    hideSugg(); $("mTo").value = r.to.name || $("mTo").value;
    $("steps").innerHTML = (r.steps || []).map((s, i) => `<div class="st" data-i="${i}" style="animation-delay:${Math.min(i, 12) * 28}ms"><b>${ic(I.turn(s.text), 18)}</b><div>${esc(s.text)}</div><span>${s.m ? dist(s.m) : ""}</span></div>`).join("");
    $("steps").onmouseover = e => { const d = e.target.closest(".st"); if (!d) return; const s = r.steps[+d.dataset.i]; clear("step");
      if (s && s.at) marker("step", s.at[0], s.at[1], '<div class="stepdot"></div>'); };
    $("steps").onclick = e => { const d = e.target.closest(".st"); const s = d && r.steps[+d.dataset.i];
      if (s && s.at) st.map.flyTo({center: [s.at[1], s.at[0]], zoom: 17, pitch: st.pitch ? 60 : 0, duration: 900}); };
    clear("dest"); clear("step");
    const to = r.to || {};
    if (to.lat != null) marker("dest", to.lat, to.lon, pinHtml("#ef4444", "flag", to.name), "", null, "bottom");
    if (r.from && !st.me) { st.me = {lat: r.from.lat, lon: r.from.lon, label: r.from.label || r.from.name}; drawMe(); }
    setRoute(r.line || []); fit(r.line || []); status("");
  }

  // ── saved places ─────────────────────────────────────────────────────
  function paintPlaces() {
    const ps = Object.entries(st.places || {});
    $("mPlaces").innerHTML = ps.map(([k, p]) => `<span data-k="${esc(k)}" title="${esc(p.address || "")}">${ic(PLACE_ICON[k] || "star", 14)}${esc(p.name)}</span>`).join("")
      + `<span class="add" data-add="1">${ic("star", 14)}Save a place</span>`;
    $("mPlaces").onclick = e => { const s = e.target.closest("span"); if (!s) return;
      if (s.dataset.add) { const f = $("saveForm"); f.style.display = f.style.display === "flex" ? "none" : "flex"; $("sName").focus(); return; }
      const p = st.places[s.dataset.k]; setDest({name: p.name, lat: p.lat, lon: p.lon}); };
    $("mPlaces").oncontextmenu = e => { const s = e.target.closest("span[data-k]"); if (!s) return; e.preventDefault();
      if (confirm(`Forget “${st.places[s.dataset.k].name}”?`)) req("delete", {name: s.dataset.k}); };
    clear("place");
    for (const [k, p] of ps) marker("place", p.lat, p.lon, `<div class="saved">${ic(PLACE_ICON[k] || "star", 13)}<b>${esc(p.name)}</b></div>`, "", () => setDest({name: p.name, lat: p.lat, lon: p.lon}));
  }
  function savePlace() {
    const name = $("sName").value.trim(), where = $("sWhere").value.trim(); if (!name || !where) return;
    status(`Finding “${where}”…`, true); req("save", {name, where});
  }

  // ── nearby / search results ──────────────────────────────────────────
  function near(qs, label) {
    qs = (qs || "").trim(); if (!qs) return;
    $("mTo").value = label || qs; hideSugg(); status(`Looking for ${(label || qs).toLowerCase()} nearby…`, true);
    st.wait.near = req("nearby", {q: qs, near: nearPoint(), radius: 5});
  }
  function pins(rs, ai) {
    clear("res");
    rs.forEach((r, i) => { const [icon, color] = I.kind(r.kind);
      marker("res", r.lat, r.lon, pinHtml(ai ? "url(#mapAi)" : color, icon, ai ? String(i + 1) : null, i), ai ? "ai" : "", () => setDest(r), "bottom")
        .dataset.i = i; });
  }
  function hot(i) { (st.mk.res || []).forEach((m, j) => m.getElement().classList.toggle("hot", j === i)); }
  function showNear(d) {
    if (d.ask) return showAsk(d);
    if (d.error) return status(d.error);
    const rs = d.results || []; st.res = rs;
    clear("dest"); clear("step"); setRoute(null); $("sum").style.display = "none"; $("steps").innerHTML = ""; st.route = null; paintModes();
    view("list");
    if (!rs.length) { $("res").innerHTML = ""; clear("res"); return status(d.search ? `Nothing found for “${d.query}”.` : `No ${d.query} found within ${d.radius_km} km.`); }
    pins(rs, false);
    $("res").innerHTML = rs.map((r, i) => { const [icon, color] = I.kind(r.kind);
      return `<div class="r" data-i="${i}" style="animation-delay:${Math.min(i, 12) * 30}ms"><i style="--c:${color}">${ic(r.saved ? "star" : icon, 16)}</i>
        <div><b>${esc(r.name)}</b><small>${esc(String(r.kind || "").replace(/_/g, " "))}${r.address ? " · " + esc(r.address) : ""}</small></div>
        <span>${r.km != null ? dist(r.km * 1000) : ""}<em>${r.km != null ? dur(r.km / 4.8 * 3600) + " walk" : ""}</em></span></div>`; }).join("");
    $("res").onclick = e => { const x = e.target.closest(".r"); if (x) setDest(rs[+x.dataset.i]); };
    $("res").onmouseover = e => { const x = e.target.closest(".r"); hot(x ? +x.dataset.i : -1); };
    const pts = rs.map(r => [r.lat, r.lon]); if (d.center) pts.push([d.center.lat, d.center.lon]); fit(pts);
    status(d.search ? `${rs.length} places match “${d.query}”` : `${rs.length} nearby · tap one for directions`);
  }

  // ── Ask JARVIS ───────────────────────────────────────────────────────
  let typeT = null;
  function ask(qs) {
    qs = (qs || "").trim(); if (!qs) return $("askIn").focus();
    view("ask"); clear("res"); setRoute(null); clear("dest");
    $("askOut").innerHTML = `<div class="think"><span class="orb"></span>Thinking about places near you…</div>` + "<div class='skel'></div>".repeat(3);
    status(""); st.wait.ask = req("ask", {q: qs, near: nearPoint()});
  }
  function showAsk(d) {
    view("ask"); $("askIn").value = d.query || $("askIn").value; $("mTo").value = ""; st.to = null;
    if (d.error) { $("askOut").innerHTML = `<div class="ans">${esc(d.error)}</div>`; return; }
    const rs = d.results || []; st.res = rs;
    $("askOut").innerHTML = `<div class="ans"><span class="by">${ic("spark", 14)} JARVIS</span><p id="ansT"></p></div>` + rs.map((r, i) => { const [icon, color] = I.kind(r.kind);
      return `<div class="ac" data-i="${i}" style="animation-delay:${200 + i * 90}ms"><div class="ah"><i style="--c:${color}">${ic(icon, 16)}</i>
        <div><b>${i + 1}. ${esc(r.name)}</b><small>${esc(String(r.kind || "").replace(/_/g, " "))} · ${dist(r.km * 1000)}</small></div></div>
        ${r.why ? `<p>${esc(r.why)}</p>` : ""}<div class="aa"><span data-go="${i}">${ic("route", 14)} Directions</span>${r.address ? `<small>${esc(r.address)}</small>` : ""}</div></div>`; }).join("");
    const full = d.answer || "", el = $("ansT"); let n = 0; clearInterval(typeT);
    typeT = setInterval(() => { n += 3; el.textContent = full.slice(0, n); if (n >= full.length) clearInterval(typeT); }, 16);
    $("askOut").onclick = e => { const x = e.target.closest(".ac"); if (x) setDest(rs[+x.dataset.i]); };
    $("askOut").onmouseover = e => { const x = e.target.closest(".ac"); hot(x ? +x.dataset.i : -1); };
    if (rs.length) { pins(rs, true); const pts = rs.map(r => [r.lat, r.lon]); if (d.center) pts.push([d.center.lat, d.center.lon]); fit(pts); }
  }

  // ── suggestions ──────────────────────────────────────────────────────
  function hideSugg() { const s = $("sugg"); if (s) s.style.display = "none"; }
  function showSugg(d) {
    if ((d.q || "") !== $("mTo").value.trim() || document.activeElement !== $("mTo")) return;
    const hits = d.hits || []; if (!hits.length) return hideSugg();
    const box = $("sugg"); st.sel = null;
    box.innerHTML = hits.map((h, i) => { const [icon, color] = h.saved ? ["star", "#fbbf24"] : I.kind(h.kind);
      return `<div data-i="${i}"><i style="--c:${color}">${ic(icon, 15)}</i><span>${esc(h.name)}<small>${esc(h.address || h.kind || "")}</small></span>${h.km != null ? `<em>${dist(h.km * 1000)}</em>` : ""}</div>`; }).join("")
      + `<div class="all" data-all="1">${ic("search", 15)} See all results for “${esc(d.q)}”</div>`;
    box.style.display = "flex";
    box.onclick = e => { const x = e.target.closest("div[data-i]"); if (x) return setDest(hits[+x.dataset.i]);
      if (e.target.closest("div[data-all]")) search(d.q); };
  }

  // ── the API Python calls ─────────────────────────────────────────────
  window.globe = window.globe || {};
  window.globe.map = {
    result(m) {
      const d = m.data || {};
      if (!st.map) return;
      if (m.op === "route" && m.id === st.wait.route) showRoute(d);
      else if ((m.op === "nearby" || m.op === "search") && m.id === st.wait.near) showNear(d);
      else if (m.op === "ask" && m.id === st.wait.ask) showAsk(d);
      else if (m.op === "suggest") showSugg(d);
      else if (m.op === "places" || m.op === "delete") { st.places = d.places || {}; if (d.me) this.setMe(d.me); paintPlaces(); }
      else if (m.op === "save") { if (d.error) return status(d.error); $("sName").value = $("sWhere").value = ""; $("saveForm").style.display = "none";
        status(`Saved ${d.name}.`); req("places"); }
      else if (m.op === "locate") this.setMe(d);
    },
    setMe(loc) {
      if (!loc || loc.source === "none" || !st.map) { if (loc && loc.source !== "none") st.me = loc; return; }
      const first = !st.me; st.me = loc; if (!st.map) return; drawMe();
      const exact = loc.source === "device" || loc.source === "last";
      $("mFrom").placeholder = exact ? "My location" : `My location (approx. -- ${loc.label})`;
      if (!exact) status("Approximate location -- allow Location for Jarvis in System Settings › Privacy & Security, or right-click the map › I'm here.");
      if (first && !st.route && !st.res.length) st.map.jumpTo({center: [loc.lon, loc.lat], zoom: 14.5, pitch: st.pitch, bearing: st.pitch ? -18 : 0});
    },
    // From the voice tool: {kind: "route", route} | {kind: "nearby", nearby} | {kind: "places"}
    show(d) {
      window.globe.setMode && window.globe.setMode("2d");
      if (!d) return;
      if (d.kind === "route" && d.route) { st.wait.route = -1; showRoute(d.route); }
      else if (d.kind === "nearby" && d.nearby) { st.wait.near = st.wait.ask = -1; showNear(d.nearby); }
      if (d.kind) req("places");
    },
    open() {
      panel.done || (panel(), panel.done = true);
      try { build(); } catch (e) {                     // no WebGL: say so rather than a dead panel
        st.map = null; status("The map needs WebGL, which this view can't use right now."); return; }
      setTimeout(() => st.map.resize(), 50); setTimeout(() => st.map.resize(), 400); req("locate");
      if (st.routeGeo && !flowT) { flowT = 1; requestAnimationFrame(tick); } },
    notifyMode(on) { raw("req:mode:" + (on ? "2d" : "3d")); if (on && st.map) setTimeout(() => st.map.resize(), 450); },
  };
})();

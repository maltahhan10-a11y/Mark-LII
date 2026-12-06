// The CarPlay screen: JARVIS's reactor (the desktop's reactor.js and skins)
// beside a clock, the weather and what's next -- or, in map mode, a night map
// with the route, the next turn and the ETA while the reactor shrinks into the
// corner. Swift drives it through window.car (CarScreen.swift) and hears back
// through webkit.messageHandlers.car.
"use strict";
const $ = id => document.getElementById(id);
const post = m => { try { webkit.messageHandlers.car.postMessage(m); } catch (_) {} };

// ── reactor ────────────────────────────────────────────────────────────────
const L = hex => FX.lin(THREE, hex);
const PAL = {speaking: 0xff6b00, thinking: 0x7c4dff, processing: 0xffcc00, sleeping: 0x1f3f57, offline: 0x2a3440};
let accent = L(0x00d4ff), color = accent.clone(), target = accent.clone();
let mode = "offline", level = 0, levelDisp = 0, energy = .45, waveT = 9, talking = false;
const renderer = new THREE.WebGLRenderer({alpha: true, antialias: false, premultipliedAlpha: true, powerPreference: "high-performance"});
renderer.setClearColor(0, 0); renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
$("rx").appendChild(renderer.domElement);
const scene = new THREE.Scene(); scene.environment = FX.studioEnv(THREE, renderer);
const cam = new THREE.PerspectiveCamera(28, 1, .1, 50); cam.position.set(0, 0, 12.2);
const rig = new THREE.Group(); scene.add(rig);
scene.add(new THREE.HemisphereLight(0x9fb4c8, 0x0a0d12, .35));
const key = new THREE.DirectionalLight(0xfff4e6, 1.3); key.position.set(3.5, 4.5, 4); scene.add(key);
const fill = new THREE.DirectionalLight(0x88aaff, .4); fill.position.set(-4, -2, 3); scene.add(fill);
const R = buildReactor(THREE, rig, {color, hudSize: 5.6, hudParent: scene});
const bloom = FX.Bloom(THREE, renderer, {alpha: true, strength: .85, threshold: .9, levels: 4, streak: .5, rays: .8});
JP.init({page: "car", THREE, scene, rig, R, cam, renderer, bloom, accent: () => accent, mode: () => mode});
JP.setEnabled("orb_skin", true);
let rw = 0, rh = 0;
function fit() {
  const w = $("rx").clientWidth || 1, h = $("rx").clientHeight || 1;
  if (w === rw && h === rh) return; rw = w; rh = h;
  renderer.setSize(w, h, false); cam.aspect = w / h; cam.updateProjectionMatrix(); bloom.setSize();
}

// the assembly: the reactor comes apart, says a word, snaps back together
const asmEl = $("asm") || Object.assign(document.body.appendChild(document.createElement("div")), {id: "asm"});
const GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#%&*+<>/\\=";
let asmWord = "", asmShown = "", asmDone = true;
function asmTick() {
  const ph = R.asmPhase();
  if (ph < 0) { asmEl.style.opacity = "0"; return; }
  const settle = Math.min(1, Math.max(0, (ph - .2) / .25));
  asmEl.style.opacity = ph > .18 && ph < .7 ? String(Math.min(1, (ph - .18) * 12, (.7 - ph) * 12)) : "0";
  asmEl.style.letterSpacing = (.55 - .3 * settle) + "em";
  const n = Math.floor(settle * asmWord.length * 1.05);
  let s = ""; for (let i = 0; i < asmWord.length; i++) s += (i < n || asmWord[i] === " ") ? asmWord[i] : GLYPHS[(Math.random() * GLYPHS.length) | 0];
  if (s !== asmShown) { asmShown = s; asmEl.textContent = s; }
}
function assemble(text) {
  asmWord = String(text || "ONLINE").toUpperCase().slice(0, 24);
  asmEl.style.fontSize = Math.max(14, Math.min(innerHeight * .1, (rw * .62) / Math.max(4, asmWord.length * 1.4))) + "px";   // with its letter-spacing, inside the reactor's half
  R.assemble(); asmDone = false;
}

let last = performance.now(), lastDraw = 0;
function frame(now) {
  requestAnimationFrame(frame);
  const busy = talking || mode === "speaking" || mode === "thinking" || levelDisp > .04 || R.asmPhase() >= 0;
  if (now - lastDraw < (busy ? 31 : 48)) return;                 // 30 fps when it matters, 20 at rest
  lastDraw = now; const dt = Math.min(.05, (now - last) / 1000); last = now; const t = now / 1000;
  fit();
  color.lerp(target, 1 - Math.pow(.001, dt));
  levelDisp += (level - levelDisp) * (1 - Math.pow(.0005, dt)); level *= Math.pow(.05, dt);
  const eT = mode === "speaking" || talking ? 1 : mode === "thinking" ? .75 : mode === "offline" || mode === "sleeping" ? .15 : .45;
  energy += (eT - energy) * (1 - Math.pow(.01, dt));
  if (waveT < 1) waveT += dt * 1.4;
  const amp = .3 * energy + .9 * levelDisp;
  R.update(t, dt, {color, energy, level: levelDisp, amp, waveT});
  const ak = R.asmK();
  rig.rotation.x = .4 + .1 * Math.sin(t * .45) + .25 * ak; rig.rotation.y = .5 * Math.sin(t * .27) * (1 - ak) + .95 * ak;
  asmTick(); if (!asmDone && R.asmPhase() < 0) { asmDone = true; waveT = 0; energy = 1.6; }
  JP.frame(t, dt, {color, energy, level: levelDisp, amp, mode, waveT});
  bloom.render(scene, cam);
}
requestAnimationFrame(frame);

// ── clock, weather, what's next ────────────────────────────────────────────
const ICON = {
  sun: '<circle cx="12" cy="12" r="4.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/>',
  cloud: '<path d="M7 18h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.2 10.3 3.9 3.9 0 0 0 7 18z"/>',
  rain: '<path d="M7 15h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.2 7.3 3.9 3.9 0 0 0 7 15z"/><path d="M8 18l-1 3M12 18l-1 3M16 18l-1 3"/>',
  snow: '<path d="M7 15h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.2 7.3 3.9 3.9 0 0 0 7 15z"/><path d="M8 19h.01M12 21h.01M16 19h.01"/>',
  storm: '<path d="M7 15h10a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.2 7.3 3.9 3.9 0 0 0 7 15z"/><path d="M12 15l-2 4h3l-2 4"/>',
  fog: '<path d="M4 9h16M3 13h18M5 17h14"/>'};
const svg = (p, sw = 1.6) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round" style="color:var(--pri)">${p}</svg>`;
const sky = c => c <= 1 ? "sun" : c <= 3 ? "cloud" : c <= 48 ? "fog" : c >= 95 ? "storm" : (c >= 71 && c <= 77) || c >= 85 ? "snow" : "rain";
const SKY = {sun: "Clear", cloud: "Cloudy", fog: "Fog", storm: "Storms", snow: "Snow", rain: "Rain"};
const pad = n => String(n).padStart(2, "0");
function tick() {
  const d = new Date();
  $("clock").innerHTML = `${pad(d.getHours())}:${pad(d.getMinutes())}<small>${pad(d.getSeconds())}</small>`;
  $("date").textContent = d.toLocaleDateString(undefined, {weekday: "long", day: "numeric", month: "short"});
}
setInterval(tick, 1000); tick();

const STATE_TEXT = {listening: "Listening", active: "Online", idle: "Online", speaking: "Speaking", thinking: "Thinking",
  processing: "Working", sleeping: "Asleep", offline: "Offline"};
function chips(extra) {
  const st = `<span class="chip"><i style="background:${"#" + target.clone().convertLinearToSRGB().getHexString()}"></i>${STATE_TEXT[mode] || mode}</span>`;
  $("chips").innerHTML = st + (extra || []).map(x => `<span class="chip">${x}</span>`).join("");
}
let extras = [];

// ── map ────────────────────────────────────────────────────────────────────
const N = {bg: "#0a1222", res: "#0f1a2e", park: "#0f3d2b", water: "#0a2c55", bld: "#17233b", motor: "#f5a524", trunk: "#f0c552",
  sec: "#8291b8", minor: "#26334f", casing: "#050b17", text: "#e2eaff", halo: "#08101e"};
function night(base) {
  const s = JSON.parse(JSON.stringify(base));
  for (const l of s.layers) {
    const id = l.id, p = l.paint = l.paint || {};
    if (l.type === "background") p["background-color"] = N.bg;
    else if (l.type === "fill") { p["fill-color"] = /water/.test(id) ? N.water : /park|wood|grass/.test(id) ? N.park : /building/.test(id) ? N.bld : N.res; delete p["fill-pattern"]; }
    else if (l.type === "fill-extrusion") { p["fill-extrusion-color"] = "#1c2f55"; p["fill-extrusion-opacity"] = .85; }
    else if (l.type === "line") p["line-color"] = /casing/.test(id) ? N.casing : /water/.test(id) ? "#1560a8" : /motorway/.test(id) ? N.motor
      : /trunk_primary/.test(id) ? N.trunk : /secondary|tertiary/.test(id) ? N.sec : N.minor;
    else if (l.type === "symbol" && !/shield|one_way/.test(id)) { p["text-color"] = N.text; p["text-halo-color"] = N.halo; p["text-halo-width"] = 1.3; }
  }
  return s;
}
let map = null, puck = null, here = null, follow = true, route = null, styled = false;   // isStyleLoaded() stays false while tiles load
function ensureMap() {
  if (map || !window.maplibregl) return;
  map = new maplibregl.Map({container: "map", style: {version: 8, sources: {}, layers: [{id: "bg", type: "background", paint: {"background-color": N.bg}}]},
    center: here ? [here.lon, here.lat] : [46.7, 24.7], zoom: 15.5, pitch: 55, attributionControl: false, interactive: false});
  fetch("https://tiles.openfreemap.org/styles/liberty").then(r => r.json()).then(j => { styled = false; map.setStyle(night(j), {diff: false}); }).catch(() => {});
  map.on("style.load", () => { styled = true; drawRoute(); });
  const el = document.createElement("div"); el.className = "puck";
  el.innerHTML = '<svg viewBox="0 0 24 24"><path d="M12 2l7 19-7-4-7 4z" fill="#00d4ff" stroke="#e8fbff" stroke-width="1.2" style="filter:drop-shadow(0 0 6px #00d4ff)"/></svg>';
  puck = new maplibregl.Marker({element: el, rotationAlignment: "map", pitchAlignment: "map"}).setLngLat(map.getCenter()).addTo(map);
}
function drawRoute() {
  if (!map || !styled) return;
  const data = {type: "Feature", geometry: {type: "LineString", coordinates: route ? route.line.map(p => [p[1], p[0]]) : []}};
  if (map.getSource("route")) { map.getSource("route").setData(data); return; }
  map.addSource("route", {type: "geojson", data});
  map.addLayer({id: "route-glow", type: "line", source: "route", paint: {"line-color": "#00d4ff", "line-width": 18, "line-opacity": .25, "line-blur": 8}});
  map.addLayer({id: "route", type: "line", source: "route", layout: {"line-cap": "round", "line-join": "round"}, paint: {"line-color": "#7fe9ff", "line-width": 6}});
}

// turn-by-turn from the route's own steps
const RAD = Math.PI / 180;
const metres = (a, b) => { const x = (b[1] - a[1]) * RAD * Math.cos((a[0] + b[0]) * RAD / 2), y = (b[0] - a[0]) * RAD; return Math.hypot(x, y) * 6371000; };
const fmtD = m => m < 1000 ? `${Math.max(10, Math.round(m / 10) * 10)} m` : `${(m / 1000).toFixed(m < 10000 ? 1 : 0)} km`;
const ARROW = {
  left: '<path d="M14 20v-7a3 3 0 0 0-3-3H5M9 6l-4 4 4 4"/>', right: '<path d="M10 20v-7a3 3 0 0 1 3-3h6M15 6l4 4-4 4"/>',
  uturn: '<path d="M8 20V9a4 4 0 0 1 8 0v4M13 10l3 3 3-3"/>', round: '<circle cx="12" cy="9" r="4"/><path d="M12 13v7M15 6l2-2"/>',
  arrive: '<path d="M12 21s-6-5.5-6-11a6 6 0 0 1 12 0c0 5.5-6 11-6 11z"/><circle cx="12" cy="10" r="2"/>', straight: '<path d="M12 20V4M7 9l5-5 5 5"/>'};
const arrowFor = t => /arriv|destination/i.test(t) ? "arrive" : /u-turn|uturn/i.test(t) ? "uturn" : /roundabout|rotary/i.test(t) ? "round"
  : /left/i.test(t) ? "left" : /right/i.test(t) ? "right" : "straight";
let cum = [], stepAt = [], idx = 0, off = 0, spoken = -1;
function prepRoute() {
  cum = [0]; for (let i = 1; i < route.line.length; i++) cum.push(cum[i - 1] + metres(route.line[i - 1], route.line[i]));
  stepAt = route.steps.map(s => { let b = 0, bd = 1e18; route.line.forEach((p, i) => { const d = metres(p, s.at); if (d < bd) { bd = d; b = i; } }); return cum[b]; });
  idx = 0; off = 0; spoken = -1;
}
function guide() {
  if (!route || !here || !route.line.length) return;
  const at = [here.lat, here.lon]; let best = idx, bd = 1e18;
  for (let i = Math.max(0, idx - 20); i < Math.min(route.line.length, idx + 300); i++) { const d = metres(at, route.line[i]); if (d < bd) { bd = d; best = i; } }
  idx = best; const done = cum[idx], total = cum[cum.length - 1] || 1;
  off = bd > 80 ? off + 1 : 0;
  if (off === 4) post({type: "reroute"});                           // well off the line for a while: plan again from here
  const k = stepAt.findIndex(d => d > done + 15);
  const step = k >= 0 ? route.steps[k] : route.steps[route.steps.length - 1];
  const togo = k >= 0 ? stepAt[k] - done : total - done;
  $("tIcon").innerHTML = svg(ARROW[arrowFor(step ? step.text : "")], 2.2);
  $("tDist").textContent = fmtD(togo); $("tText").textContent = step ? step.text : "";
  if (step && k !== spoken && togo < 250) { spoken = k; post({type: "turn", text: step.text}); }
  const left = Math.max(0, total - done), secs = route.duration_s * left / total;
  const eta = new Date(Date.now() + secs * 1000);
  $("etaT").textContent = `${pad(eta.getHours())}:${pad(eta.getMinutes())}`;
  $("etaD").textContent = `${fmtD(left)} · ${Math.round(secs / 60)} min`;
  if (left < 30) post({type: "arrived"});
}

// ── what Swift calls ───────────────────────────────────────────────────────
window.car = {
  setState(s) {
    s = String(s || "idle").toLowerCase(); if (s === "active") s = "listening";
    const was = mode; mode = s; target = PAL[s] ? L(PAL[s]) : accent.clone();
    if ((s === "listening" || s === "speaking") && s !== was) waveT = 0;
    if ((was === "offline" || was === "sleeping") && s !== was && s !== "offline" && s !== "sleeping") assemble("ONLINE");
    chips(extras);
  },
  setLevel(v) { level = Math.max(level, Math.min(1, +v || 0)); if (v > .05 && mode !== "speaking") this.setState("speaking"); },
  setTalking(on) { talking = !!on; if (on) { waveT = 0; this.setState(mode === "offline" ? "listening" : mode); } },
  setAccent(hex) { accent = L(parseInt(String(hex).replace("#", ""), 16)); target = PAL[mode] ? L(PAL[mode]) : accent.clone(); },
  setSkin(name) { JP.call("orb_skin", "set", name || "mark1"); },
  assemble(text) { assemble(text); },
  caption(text) {
    const el = $("cap"); el.textContent = text ? `JARVIS · ${text}` : ""; el.classList.toggle("on", !!text);
    clearTimeout(el._t); if (text) el._t = setTimeout(() => el.classList.remove("on"), 12000);
  },
  setGlance(g) {
    g = g || {};
    if (g.weather) { const w = g.weather, k = sky(w.code);
      $("wxI").innerHTML = svg(ICON[k]); $("wxT").textContent = `${Math.round(w.temp)}°`;
      $("wxD").innerHTML = `${SKY[k]}<br>H ${Math.round(w.hi)}° · L ${Math.round(w.lo)}°${w.rain ? ` · ${w.rain}% rain` : ""}`; }
    $("next").textContent = g.next || "Nothing else today";
    extras = g.chips || []; chips(extras);
  },
  setMode(m) { document.body.classList.toggle("map", m === "map"); if (m === "map") { ensureMap(); setTimeout(() => map && map.resize(), 650); } },
  setLocation(p) {
    here = p; if (!map) return;
    puck.setLngLat([p.lon, p.lat]); if (p.heading >= 0) puck.setRotation(p.heading);
    if (follow) map.easeTo({center: [p.lon, p.lat], bearing: p.heading >= 0 && p.speed > 2 ? p.heading : map.getBearing(), duration: 900});
    guide();
  },
  setRoute(r) {
    route = r && r.line && r.line.length ? r : null; document.body.classList.toggle("route", !!route);
    if (route) { prepRoute(); this.setMode("map"); guide(); }
    drawRoute();
  },
  zoom(d) { ensureMap(); map && map.easeTo({zoom: Math.max(3, Math.min(19, map.getZoom() + d)), duration: 300}); },
};
car.setState("offline");
post({type: "ready"});

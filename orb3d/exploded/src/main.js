// The Helix Core as a page. It answers to the same names as orb.html and hub.html (window.orb,
// window.hub), so Python does not care which look is on.
import * as THREE from 'three';
import font from '@fontsource/share-tech-mono/files/share-tech-mono-latin-400-normal.woff2';
import {Callouts} from './callouts.js';
import {Film} from './film.js';
import {helix} from './helix.js';
import {Live, STATES, CYAN} from './states.js';
import {shine} from './light.js';
import {View} from './view.js';

const HUB = /[?&]hub/.test(location.search), live = new Live(), view = new View(), $ = id => document.getElementById(id);
const mono = new FontFace('Share Tech Mono', `url(${font})`); document.fonts.add(mono);
const canvas = $('c'), renderer = new THREE.WebGLRenderer({canvas, alpha: true, antialias: false, depth: false, stencil: false, premultipliedAlpha: true, powerPreference: 'low-power'});
renderer.setClearColor(0, 0); renderer.toneMapping = THREE.NoToneMapping; renderer.info.autoReset = false;
const scene = new THREE.Scene(), film = new Film(renderer, {opaque: HUB}), callouts = HUB ? new Callouts($('parts')) : null;
scene.matrixWorldAutoUpdate = true;
let core = null, dirty = true;

// ── the timer's arc, and the specks behind him in the hub ──────────────────
const timer = new THREE.Mesh(new THREE.RingGeometry(1.278, 1.300, 160), shine({depthTest: false, side: THREE.DoubleSide, uniforms: {c: {value: new THREE.Color()}, f: {value: 1}},
  vertexShader: 'varying vec2 p; void main(){ p = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }', fragmentShader: 'uniform vec3 c; uniform float f; varying vec2 p; void main(){ float u = fract(atan(p.x, p.y) / 6.28318 + 1.); gl_FragColor = vec4(c * (u < f ? 1. : .12), 0.); }'}));
timer.visible = false; timer.renderOrder = 9; const WARM = new THREE.Color('#ffab3d');
function tick() {
  const t = live.timer; timer.visible = !!t; if (!t) return;
  const left = t.paused != null ? 1e9 : t.end - Date.now(), done = t.paused != null ? t.paused : (Date.now() - t.start) / Math.max(1, t.end - t.start);
  timer.material.uniforms.f.value = Math.max(0, 1 - done);
  timer.material.uniforms.c.value.copy(left < 10500 ? WARM : live.colour).multiplyScalar(1.3 + (left < 10500 ? Math.sin(live.t * 12) * .4 : 0));
}
function specks() {
  const n = 380, a = new Float32Array(n * 3); for (let i = 0; i < n; i++) a.set([(Math.random() - .5) * 9, (Math.random() - .5) * 6, -1 - Math.random() * 5], i * 3);
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(a, 3));
  const m = shine({uniforms: {uT: core.lit.u.uT, uPx: core.lit.u.uPx}, vertexShader: 'uniform float uT, uPx; varying float k; void main(){ vec3 q = position; q.x += sin(uT * .05 + q.z * 9.) * .3; q.y += mod(uT * .012 * (1. + fract(q.x)) + q.y + 3., 6.) - 3. - q.y; vec4 p = viewMatrix * vec4(q, 1.); gl_Position = projectionMatrix * p; k = fract(q.z * 31.7); gl_PointSize = max(1., uPx * .006 * (.5 + k) / -p.z); }',
    fragmentShader: 'varying float k; void main(){ float d = smoothstep(.5, .1, length(gl_PointCoord - .5)); gl_FragColor = vec4(vec3(.16, .30, .38) * (.25 + .75 * k) * d, 0.); }'});
  const o = new THREE.Points(g, m); o.frustumCulled = false; o.renderOrder = -1; return o;
}

// ── how much to spend ──────────────────────────────────────────────────────
// 2 everything, 1 no rays or lens and fewer pixels, 0 the least. `eco` (battery, meetings) and a Mac that
// cannot keep up both lower it; it never climbs back more than twice, so it cannot flicker between two looks.
const q = {tier: 2, eco: false, drops: 0, gap: 16.7, slow: 0, good: 0, before: 0, locked: false};
const tier = () => Math.min(q.tier, q.eco ? 1 : 2);
function quality() {
  const t = tier(), small = !HUB;
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, small ? [1, 2, 2][t] : [1, 1.25, 1.5][t]));
  film.set({samples: t ? 4 : 0, levels: small ? 4 : [3, 4, 5][t], rays: HUB && t > 1, lens: HUB && t > 1, focus: HUB && t > 1});
  if (core) core.parts.dust.geometry.setDrawRange(0, [160, 420, 900][small ? Math.min(t, 1) : t]);
  size(true);
}
function size(force) {
  const w = innerWidth, h = innerHeight; if (!w || !h) return;
  renderer.setSize(w, h, false); const d = renderer.getDrawingBufferSize(new THREE.Vector2()); film.resize(d.x, d.y);
  const brief = w < 860 || h < 520;
  if (HUB) view.fit(w, h, 1.48, .86, brief ? 56 : 96, brief ? 112 : 148); else view.fit(w, h, 1.425, .985, h * .04, h * .08);
  if (core) { core.lit.u.uPx.value = d.y / (2 * Math.tan(Math.PI / 12)); core.lit.mat.bars.uniforms.uReach.value = HUB ? .14 : .092; }
  callouts?.hide(); wake(.3);
}
function watch(gap, want) {
  if (want > 17 || gap > 250 || q.locked || live.t < 4) { q.slow = q.good = 0; return; }      // only when he is meant to be running at full speed
  q.gap += (gap - q.gap) * .05;
  if (q.gap > want * 1.45) { q.good = 0; if (++q.slow > 110) { q.slow = 0;
    if (q.before && q.gap > q.before * .92) { q.locked = true; q.tier = Math.min(2, q.tier + 1); quality(); }          // it did not help: the screen itself is slow, so keep the look
    else if (q.tier) { q.before = q.gap; q.tier--; q.drops++; q.gap = want; quality(); } } }
  else { q.slow = 0; if (q.gap < want * 1.12 && q.tier < 2 && q.drops < 3 && ++q.good > 1500) { q.good = 0; q.before = 0; q.tier++; quality(); } }
}

// ── when to draw ───────────────────────────────────────────────────────────
let last = 0, until = 0, paused = false, hidden = false, calmCut = 0;
const wake = (s = .5) => { until = Math.max(until, performance.now() + s * 1000); };
function pace() {                                                   // milliseconds between pictures: 60 a second awake, 30 at rest (20 on battery)
  const m = live.shown, busy = performance.now() < until || live.moving || (live.amp > .03 && m !== 'sleeping');
  if (busy || m === 'speaking' || m === 'thinking' || m === 'processing' || m === 'listening' || m === 'attending') return 1000 / 60;
  return m === 'sleeping' ? (q.eco ? 100 : 66) : q.eco ? 50 : 1000 / 30;
}
function loop(now) {
  requestAnimationFrame(loop);
  if (!core || paused || hidden || document.hidden) { last = 0; return; }
  const want = pace(), gap = now - last; if (last && gap < want - 4) return;
  if (last) watch(gap, want);
  last = now; draw(Math.min(.05, gap / 1000 || .016));
}
const mid = new THREE.Vector3(), shot = {core: [.5, .5], colour: live.colour, side: 0, rays: 0, focus: 0, at: 6, power: 1, seed: 0, reach: .3};
function draw(dt) {
  live.step(dt); view.set(live.open.x); core.update(live, view.camera); tick();
  scene.updateMatrixWorld();
  core.layers.core.getWorldPosition(mid); shot.core = view.spot(mid); shot.side = view.side; shot.power = live.power * Math.min(1, live.iris.x * 1.6);
  const rest = live.shown === 'idle' || live.shown === 'sleeping'; shot.rays += ((rest && !live.apart ? 0 : 1) - shot.rays) * (1 - Math.exp(-4 * dt));
  shot.focus = Math.max(0, live.open.x * 2 - 1); shot.at = core.layers.coil.getWorldPosition(mid).distanceTo(view.camera.position); shot.seed = (shot.seed + .137) % 1; shot.reach = .60 / (2 * Math.tan(Math.PI / 12) * view.camera.position.distanceTo(mid));
  renderer.info.reset(); film.render(scene, view.camera, shot);
  if (callouts) { if (live.apart && live.open.x > .992 && live.open.still) { if (!callouts.on) callouts.show(view, core.layers, innerWidth, innerHeight); } else callouts.hide(); }
}

// ── the names Python calls ─────────────────────────────────────────────────
const badge = $('badge'), cap = $('cap'), word = $('word'); let rest = 0, shut = 0;
const LABEL = {speaking: 'Speaking', thinking: 'Thinking', processing: 'Working', listening: 'Listening', attending: 'Listening', sleeping: 'Asleep', idle: 'Ready', error: 'Something went wrong'};
const label = () => { badge.textContent = live.muted ? 'Microphone off' : LABEL[live.mode] || ''; };
const level = v => Math.max(0, Math.min(1, +v || 0));
function apart(on) {
  if (live.calm) {                                                  // Reduce Motion: a soft cut instead of flying parts
    if (!!live.apart === !!on) return;
    canvas.style.opacity = 0; clearTimeout(calmCut); calmCut = setTimeout(() => { live.jump(on); wake(.5); canvas.style.opacity = 1; }, 220); return;
  }
  live.apart = on ? 1 : 0; wake(2);
}
function say(text) { word.textContent = text; word.classList.toggle('on', !!text); }
const api = {
  setState(s) {
    s = String(s || 'idle').toLowerCase(); if (!STATES[s]) s = 'idle';
    if (s === live.mode) return;
    live.enter(s); label(); clearTimeout(rest);
    if (s === 'error') rest = setTimeout(() => api.setState('listening'), 4000);
    wake(1);
  },
  setLevel(v) { live.level = level(v); },
  setMuted(m) { live.muted = !!m; live.retint(); label(); wake(1); },
  setAccent(h) { live.base = /^#[0-9a-f]{6}$/i.test(h) ? h : CYAN; live.retint(); wake(1); },
  setTimer(t) { live.timer = t || null; wake(); },
  setGaze(x, y) { live.gaze = [Math.max(-1, Math.min(1, +x || 0)), Math.max(-1, Math.min(1, +y || 0))]; wake(.4); },
  setPet(on) { live.pet = !!on; wake(); },
  setHands(n) { if (n) live.flare = Math.max(live.flare, .35); wake(); },
  setPower(p) { p = p || {}; paused = !!p.paused; const calm = !!p.calm;
    if (calm !== live.calm) { live.calm = calm; if (calm) live.jump(live.apart); }
    if (!!p.eco !== q.eco) { q.eco = !!p.eco; quality(); } wake(); },
  setVisible(v) { hidden = !v; wake(); },
  pulse() { live.flare = 1; wake(); }, timerDone() { live.timer = null; live.flare = 1.4; wake(1); },
  explode(on = true) { clearTimeout(shut); say(''); apart(!!on); },
  isApart: () => !!live.apart,
  // The show: apart, a word, together again with a flash. Used at start-up and by "transform".
  assemble(text) {
    if (live.calm) return api.pulse();
    const was = live.apart; clearTimeout(shut); apart(true); setTimeout(() => say(String(text || '').slice(0, 28)), 700);
    shut = setTimeout(() => { say(''); if (!was) { apart(false); shut = setTimeout(() => { live.flare = 1; live.wake(); wake(1); }, 1150); } }, 2500);
  },
  boot() { if (live.calm) return; live.jump(true); apart(false); },
  setCaption(s) { cap.textContent = String(s || '').slice(0, 260); cap.classList.toggle('on', !!s); clearTimeout(cap._t); cap._t = setTimeout(() => cap.classList.remove('on'), 5000 + 45 * cap.textContent.length); },
  setTheme(t) { film.last.uniforms.grid.value = t?.backdrop === 'grid' ? 1.1 : .45; wake(); },
};
// Calls for things this look has no place for (part colours, figures) are simply ignored.
const any = new Proxy(api, {get: (o, k) => (k in o ? o[k] : () => {})});
window.orb = any; window.hub = any; window.JP = {init() {}, frame() {}, register() {}, call() {}};
label();

function start() {
  core = helix(renderer, scene, {full: HUB, font: '"Share Tech Mono", monospace'});
  core.layers.hud.add(timer); if (HUB) scene.add(specks());
  quality(); window.__core = {live, q, film, core, view, renderer, scene, draw, tier, calls: () => renderer.info.render.calls};
  addEventListener('resize', () => size());
  // Building the parts leaves about 80 MB of scraps that the engine is in no hurry to sweep up, and it would let
  // the pile double from there. Asking for a large block and letting it go makes it sweep now (the block is never
  // touched, so it costs nothing): the page settles at a third of the memory.
  setTimeout(() => { for (let i = 0; i < 2; i++) new ArrayBuffer(1 << 27); }, 1500);
  canvas.addEventListener('webglcontextrestored', () => location.reload());
}
mono.load().catch(() => {}).finally(start);
requestAnimationFrame(loop);

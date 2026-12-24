// The reactor on its stage: the page behind the floating orb and the
// overview. Both load this one file, so they move and answer alike.
//
//   stage({page: "orb" | "hub", small, tilt, swing, distance})  ->  window.orb / window.hub
//
// Smoothness rules. The loop is locked to the display and skips refreshes to
// hit its pace: 60 a second while anything is happening, 30 at rest, 20
// asleep, nothing at all while hidden or locked. If the graphics card cannot
// keep up, sharpness goes first (`QUALITY`), then the light shafts, and only
// then the pace, so motion stays even on a slow laptop.
function stage(opts) {
"use strict";
const L = hex => FX.lin(THREE, hex);
// one accent in every state; only the moods that must be told apart differ
const PAL = {thinking: 0x8b7bff, processing: 0xffb02e, muted: 0xff4060};
let accent = L(opts.accent || 0x24b8ff), muted = false;
let color = accent.clone(), target = color.clone();
const colourFor = s => muted ? L(PAL.muted) : PAL[s] ? L(PAL[s]) : accent.clone();
let level = 0, levelDisp = 0, energy = .3, energyT = .3, mode = 'idle', waveT = 9;
let visible = true, running = false, eco = false, paused = false, lastBusy = performance.now();

// ── how it moves ─────────────────────────────────────────────────────────
// Everything a hand, a pointer or a throw does to the reactor lands on a
// spring, never on the pose itself, so the motion is smooth whatever rate the
// orders arrive at (the camera gives 30 a second) and two can overlap.
const spring = (k, d, x = 0) => ({x, v: 0, to: x, k, d});
const S = {
  lookX: spring(60, 11), lookY: spring(60, 11),        // turned to a hand or the pointer
  leanX: spring(90, 9), leanY: spring(90, 9),          // tipped by its own travel; swings a little past upright
  flip: spring(16, 7.4),                               // whole turns, thrown by a swipe
  push: spring(150, 11),                               // knocked back into the screen
  grip: spring(230, 17, 1),                            // drawn in while it is held
  pull: spring(120, 19),                               // held apart, 0 to 1
};
const roll = {x: 0, to: 0, v: 0, from: null};          // turned like a dial; keeps turning when let go
function swing(dt) {
  const n = Math.max(1, Math.ceil(dt*120)), h = dt/n; let stir = Math.abs(roll.v)*.4;
  for (const name in S) { const q = S[name];
    for (let i = 0; i < n; i++) { q.v += ((q.to - q.x)*q.k - q.v*q.d)*h; q.x += q.v*h; }
    if (Math.abs(q.v) < .002 && Math.abs(q.to - q.x) < .001) { q.x = q.to; q.v = 0; }
    stir += Math.abs(q.v) + Math.abs(q.to - q.x); }
  if (S.flip.x === S.flip.to) S.flip.x = S.flip.to = 0;                // a whole turn is no turn
  if (gripped) { const was = roll.x; roll.x += (roll.to - roll.x)*(1 - Math.pow(1e-8, dt)); roll.v += ((roll.x - was)/Math.max(dt, .001) - roll.v)*.35; }
  else { roll.x += roll.v*dt; roll.to = roll.x; roll.v *= Math.pow(.22, dt); if (Math.abs(roll.v) < .01) roll.v = 0; }
  return stir;
}
const lim = (v, a = 1) => Math.max(-a, Math.min(a, +v || 0));
let front = true;
let gripped = '', clenched = false, handOn = false, pointer = [0, 0], stir = 0;
const aim = (x, y) => { S.lookX.to = lim(x); S.lookY.to = lim(y); };
const hold = () => { S.grip.to = clenched ? .86 : gripped ? .93 : 1; };
const gauge = {t: 0, x: 0, to: 0};
let zoom = 1;                                          // share of the page the reactor takes

const renderer = new THREE.WebGLRenderer({alpha: true, antialias: false, premultipliedAlpha: true, powerPreference: "high-performance"});
{ // Drawn by the processor this would stall the whole window: leave it to the
  // painted reactor (reactor_view.py), which costs next to nothing.
  const gl = renderer.getContext(), info = gl.getExtension('WEBGL_debug_renderer_info');
  const who = String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER));
  if (/swiftshader|llvmpipe|softpipe|basic render|software/i.test(who) && location.hash !== '#anyway') { renderer.dispose(); console.log('[reactor] no graphics card: ' + who); return; }
}
renderer.setClearColor(0x000000, 0); renderer.physicallyCorrectLights = false;
document.body.appendChild(renderer.domElement);
const scene = new THREE.Scene(); scene.environment = FX.studioEnv(THREE, renderer);
const cam = new THREE.PerspectiveCamera(26, 1, .1, 50);
const rig = new THREE.Group(); scene.add(rig);
scene.add(new THREE.HemisphereLight(0xb4c6da, 0x0a0d12, .45));
const key = new THREE.DirectionalLight(0xfff4e6, 1.5); key.position.set(3.5, 4.5, 4); scene.add(key);
const fill = new THREE.DirectionalLight(0x88aaff, .5); fill.position.set(-4, -2, 3); scene.add(fill);
const R = buildReactor(THREE, rig, {color, small: opts.small});
const bloom = FX.Bloom(THREE, renderer, {alpha: true, strength: .50, threshold: 1.0, levels: 5, streak: .22, rays: .45, samples: 4});

// ── countdown ring: the running timer / focus phase, on the HUD plane ──────
// Sits between the HUD's dashed ring and its outer arcs. The arc is the time
// LEFT, shrinking clockwise from 12 o'clock; its head is an HDR spark the
// bloom (and the lens streak) pick up. Last ten seconds: it pulses and warms.
// Finishing fires a shockwave. One quad, fragments far from the ring discard.
const TR = 2.30;
const timerU = {uTime:{value:0}, uFrac:{value:0}, uOn:{value:0}, uBurst:{value:-1}, uUrgent:{value:0},
  uPaused:{value:0}, uColor:{value:accent.clone()}};
const timerRing = new THREE.Mesh(new THREE.PlaneGeometry(6.4, 6.4), new THREE.ShaderMaterial(FX.additive(THREE, {
  uniforms: timerU, depthTest: false,
  vertexShader: `varying vec2 vP; void main(){ vP = position.xy; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
  fragmentShader: `uniform float uTime, uFrac, uOn, uBurst, uUrgent, uPaused; uniform vec3 uColor; varying vec2 vP;
    const float R = ${TR.toFixed(3)}, TAU = 6.2831853;
    float ln(float d, float w){ return exp(-d*d/(w*w)); }
    void main(){
      float r = length(vP), dr = r - R;
      if (dr < -.12 || dr > .62) discard;
      float u = fract(atan(vP.x, vP.y) / TAU + 1.);              // 0 at 12 o'clock, clockwise
      float rem = clamp(1. - uFrac, 0., 1.);
      vec3 warm = mix(uColor, vec3(1., .42, .12), uUrgent);
      float pulse = 1. + uUrgent*.6*(.5 + .5*sin(uTime*12.)) - uPaused*.45*(.5 + .5*sin(uTime*3.));
      vec3 c = vec3(0.);
      // track: hairline + 60 fine ticks, majors every 5
      float tk = fract(u*60.), m12 = fract(u*12.);
      float isMajor = clamp(step(m12, .02) + step(.98, m12), 0., 1.);
      float tick = ln(min(tk, 1. - tk), .035) * ln(dr - .07, .03 + .02*isMajor) * mix(.55, 1.8, isMajor);
      c += uColor * (ln(dr, .005)*.14 + tick*.22) * uOn;
      // the time left: brighter toward the head
      float inArc = step(u, rem) * step(.0005, rem);
      float tail = smoothstep(0., max(rem, .001), u);
      c += warm * ln(dr, .011) * inArc * (.25 + .85*tail) * pulse * uOn;
      c += warm * ln(dr, .035) * inArc * (.012 + .05*tail) * pulse * uOn;         // a faint bed for the bloom
      // head spark + a short comet trail glinting along the ring
      float du = abs(u - rem); du = min(du, 1. - du);
      float head = ln(du*TAU*R, .045) * ln(dr, .04);
      c += (warm*1.8 + vec3(1.2)) * head * step(.0005, rem) * pulse * uOn;
      // shockwave when it lands
      if (uBurst >= 0.) {
        float b = uBurst, rr = .02 + b*.55;
        c += warm * ln(dr - rr, .03 + .05*b) * (1. - b) * (1. - b) * 3.;
        c += vec3(1.) * ln(dr, .02) * (1. - b) * (1. - b) * 1.6;
      }
      gl_FragColor = vec4(c, 0.);
    }`})));
timerRing.renderOrder = 20; scene.add(timerRing);              // on the HUD plane: true radius
let timer = null, burstT = -1, timerOn = 0;

// ── hand reticle: the camera sees a hand -> brackets close on the core;
// a pose held -> they lock into a bright ring. Feedback, so a gesture never
// has to be guessed at. One quad; nothing drawn when no hand is in view.
const retU = {uTime:{value:0}, uSeen:{value:0}, uHeld:{value:0}, uColor:{value:accent.clone()}};
const reticle = new THREE.Mesh(new THREE.PlaneGeometry(3.4, 3.4), new THREE.ShaderMaterial(FX.additive(THREE, {
  uniforms: retU, depthTest: false,
  vertexShader: `varying vec2 vP; void main(){ vP = position.xy; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
  fragmentShader: `uniform float uTime, uSeen, uHeld; uniform vec3 uColor; varying vec2 vP;
    float ln(float d, float w){ return exp(-d*d/(w*w)); }
    void main(){
      float r = length(vP), a = atan(vP.y, vP.x) + uTime*.7*(1. - uHeld);
      float R = mix(1.42, 1.04, uSeen);
      float seg = fract(a/1.5707963 + .5);                               // four brackets
      float bracket = smoothstep(.2, .16, abs(seg - .5)) * mix(1., 0., uHeld) + uHeld;
      float ring = ln(r - R, mix(.024, .014, uHeld)) * bracket;
      float inner = ln(r - R + .05, .008) * bracket * (1. - uHeld);           // a second, finer bracket line
      float ticks = ln(r - R - .09, .025) * step(.82, fract(a*24./6.2831853 + .5)) * uSeen;
      float lock = ln(r - R, .06) * uHeld * (.6 + .4*sin(uTime*6.));
      vec3 c = uColor*(ring*2.6 + inner*1.4 + ticks*1.1 + lock*.9) + vec3(1.)*ring*(.35 + .8*uHeld);
      gl_FragColor = vec4(c*uSeen, 0.);
    }`})));
reticle.position.z = .9; reticle.renderOrder = 25; reticle.visible = false; scene.add(reticle);
let handsSeen = 0, poseHeld = false;
let pet = false, petK = 0, blinkAt = 2.5, blinkT = -1;


const ENERGY = {speaking: .85, listening: .55, thinking: .8, processing: .8, sleeping: .06, initialising: .5};
const api = {
  setState(s) { s = (s || 'idle').toLowerCase(); if (s === mode) return; const was = mode; mode = s;
    target = colourFor(s); energyT = ENERGY[s] ?? .3;
    if (s === 'speaking' || (s === 'listening' && was !== 'speaking')) waveT = 0;
    if (was === 'sleeping') assembleWith('ONLINE'); wake(); },
  setLevel(v) { level = Math.max(0, Math.min(1, v)); },
  setMuted(m) { muted = !!m; target = colourFor(mode); },
  setAccent(hex) { accent = L(hex); target = colourFor(mode); },
  pulse() { waveT = 0; energy = Math.max(energy, 1.2); },
  boot() { R.boot(); },
  // the reactor comes apart, says `text` in the middle, and snaps back together
  assemble(text) { assembleWith(text); wake(); },
  setParts(parts) { R.setParts(parts); },
  // {start, end} in epoch ms, or {paused: frac}; null hides the ring.
  setTimer(t) { timer = t || null; },
  setHands(n, pose) { handsSeen = n | 0; poseHeld = !!pose; },
  timerDone() { burstT = 0; waveT = 0; energy = 1.2; timer = null; },
  // where the pointer is, -1 to 1 across the view: the reactor turns to it
  lookAt(x, y) { pointer = [x, y]; if (!handOn) aim(x, y); wake(); },
  // a hand in front of the camera, -1 to 1 across its view; `tilt` is how far
  // it leans, in radians. The reactor faces it, and turns with it when held.
  hand(x, y, tilt) {
    if (x == null) { handOn = false; aim(...pointer); return; }
    handOn = true; aim(x*1.1, y*1.1);
    if (gripped === 'one') { if (roll.from == null) roll.from = roll.to - tilt; roll.to = roll.from + tilt; } else roll.from = null;
    wake(); },
  // 'one' hand holds it, 'two' do, or '' lets go
  grab(how) { if (how === gripped) return; if (!how) { waveT = Math.min(waveT, .35); S.grip.v += 1.6; } gripped = how; roll.from = null; hold(); wake(); },
  twist(a) { roll.to += lim(a, .6); wake(); },
  pull(k) { S.pull.to = lim(k); wake(); },
  // the desktop pet: it bobs, breathes and blinks, and lookAt() has it watch the pointer
  setPet(on) { pet = !!on; if (pet) { waveT = 0; energy = 1.2; } wake(); },
  // how fast its window is travelling, in orb widths a second
  travel(vx, vy) { S.leanY.to = lim(vx*.085, .62); S.leanX.to = lim(vy*.085, .62); wake(); },
  // it met the edge of the screen, going (vx, vy)
  bump(vx, vy) { S.leanY.v -= lim(vx, 9)*.9; S.leanX.v -= lim(vy, 9)*.9; S.push.v -= 5; waveT = 0; energy = Math.max(energy, 1); wake(); },
  spin(dir) { S.flip.to += (dir < 0 ? -1 : 1)*Math.PI*2; energy = Math.max(energy, .9); wake(); },
  recoil() { S.push.v -= 17; S.leanX.v -= 3.2; waveT = 0; wake(); },
  clench(on) { clenched = !!on; hold(); wake(); },
  // How large it is, as a share of the page. The orb's page never changes size:
  // Chromium is slow to follow a window that does, and shows it blank or cut.
  zoom(z) { zoom = Math.max(.05, Math.min(1, +z || 1)); document.documentElement.style.setProperty('--zoom', zoom); fitSoon(); wake(); },
  // the volume or brightness being turned, 0 to 1, on the ring round the reactor
  gauge(v) { gauge.to = Math.max(0, lim(v)); if (gauge.t <= 0) gauge.x = gauge.to; gauge.t = 1.8; wake(); },
  setBackground(css) { document.body.style.background = css || 'transparent'; },
  setVisible(v) { visible = !!v; wake(); },
  setFront(on) { front = !!on; },                              // behind other windows it rests at 20 a second

  setName() {}, setTelemetry() {},
  // run the clock on without drawing (the icon, and tests)
  advance(sec) { for (let i = 0; i < sec*60; i++) { skew += 1/60; real = 0; step(performance.now()/1000 + skew, 1/60); } },
  // eco: battery, Low Power or a meeting. paused: locked or display asleep,
  // nothing renders at all.
  setPower(p) { p = p || {}; if (!!p.eco !== eco) { eco = !!p.eco; quality(0); } paused = !!p.paused; wake(); },
  pose() { return Object.assign({roll: +roll.x.toFixed(3), hand: handOn, apart: +R.asmK().toFixed(3)}, ...Object.entries(S).map(([n, q]) => ({[n]: +q.x.toFixed(3)}))); },
  stats() { return {tier, interval, ms: +avg.toFixed(1), px: renderer.getPixelRatio(), calls: renderer.info.render.calls, tris: renderer.info.render.triangles}; },
};
window[opts.page] = api;

// ── assembly word: decodes in the middle while the reactor is apart ───────
const asmEl = document.createElement('div'); asmEl.id = 'asm'; document.body.appendChild(asmEl);
const MAXPX = opts.page === 'hub' ? 44 : 24;
let asmWord = '', asmShown = '';
const GLYPHS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#%&*+<>/\\=';
function asmTick(){
  const ph = R.asmPhase();
  if (ph < 0) { if (asmEl.style.opacity !== '0') asmEl.style.opacity = '0'; return; }
  const vis = ph > .18 && ph < .7, settle = Math.min(1, Math.max(0, (ph - .2) / .25));
  asmEl.style.opacity = vis ? String(Math.min(1, (ph - .18) * 12, (.7 - ph) * 12)) : '0';
  asmEl.style.letterSpacing = (.55 - .3 * settle) + 'em';
  const n = Math.floor(settle * asmWord.length * 1.05);           // decode left to right
  let s = ''; for (let i = 0; i < asmWord.length; i++) s += (i < n || asmWord[i] === ' ') ? asmWord[i] : GLYPHS[(Math.random() * GLYPHS.length) | 0];
  if (s !== asmShown) { asmShown = s; asmEl.textContent = s; }
}
function assembleWith(text){
  asmWord = String(text || 'ONLINE').toUpperCase().slice(0, 28);
  const fit = Math.min(MAXPX, (innerWidth * zoom * .82) / Math.max(4, asmWord.length * .95));
  asmEl.style.fontSize = Math.max(9, fit) + 'px';
  R.assemble(); asmDone = false;
}
let asmDone = true;

// ── sharpness that fits the machine ──────────────────────────────────────
const QUALITY = [[2, 1], [1.5, 1], [1.25, 1], [1, 0], [.75, 0]];      // [pixels per point at most, light shafts]
let tier = 0, avg = 16, slow = 0, held = false;
function quality(d) {
  tier = Math.max(eco ? (opts.small ? 1 : 3) : 0, Math.min(QUALITY.length - 1, tier + d));
  // The orb is so small that drawing it at twice the size of the screen's own
  // pixels costs less than the overview does, and it takes the shimmer out.
  const dpr = devicePixelRatio || 1;
  const px = Math.min(opts.small ? Math.max(dpr, Math.min(2, 900/((innerWidth || 1)*zoom))) : dpr, QUALITY[tier][0]);
  if (px !== renderer.getPixelRatio()) { renderer.setPixelRatio(px); resize(); }
  bloom.uniforms.rays.value = QUALITY[tier][1] ? .45 : 0;
}
function measure(gap) {                                              // called for every drawn frame
  if (gap > 2500) return;                                            // the window was hidden, not slow
  avg += (gap - avg)*.08;
  if (avg > interval*1.35 + 3) { if ((slow += gap > 120 ? 6 : 1) > 40) { slow = 0; if (tier < QUALITY.length - 1) quality(avg > 200 ? 2 : 1); else if (held && avg > 75 && location.hash !== '#anyway') { document.title = 'too slow'; paused = true; } else held = true; } } else slow = 0;
}
function resize() {
  const w = (innerWidth || 1)*zoom, h = (innerHeight || 1)*zoom;
  renderer.setSize(w, h, false); cam.aspect = w/h; cam.position.z = opts.distance/Math.min(1, w/h); cam.updateProjectionMatrix(); bloom.setSize();
}
// While it is being resized the browser stretches the last picture; new
// buffers thirty times a second would cost more than the drawing.
let sizing = 0;
addEventListener('resize', fitSoon);
function fitSoon() { clearTimeout(sizing); sizing = setTimeout(() => { quality(0); resize(); }, renderer.domElement.width < 3 ? 0 : 90); }
quality(0); resize(); setTimeout(resize, 100); setTimeout(resize, 600);

JP.init({page: opts.page, THREE, scene, rig, R, cam, renderer, bloom, accent: () => accent, mode: () => mode});
R.boot();

let last = performance.now(), lastDraw = 0, interval = 16.7;
function wake() { if (!running && visible && !paused) { running = true; last = lastDraw = performance.now(); requestAnimationFrame(frame); } }
const ease = (rate, dt) => 1 - Math.pow(rate, dt);
let skew = 0, real = 0;
// everything that moves, by `dt` seconds; returns how lively it is
function step(t, dt) {
  color.lerp(target, ease(.004, dt));
  levelDisp += (level - levelDisp)*ease(level > levelDisp ? .000002 : .004, dt);        // up at once, down softly
  energy += (energyT - energy)*ease(.05, dt);
  const amp = .3*energy + .9*levelDisp;
  if (waveT < 1) waveT += dt*1.15;
  const dim = mode === 'sleeping' || muted;
  R.update(t, dt, {color, energy: muted ? .05 : energy, level: muted ? 0 : levelDisp, amp: dim ? .04 : amp, waveT, dim, real, think: !muted && (mode === 'thinking' || mode === 'processing')});

  timerOn += ((timer ? 1 : 0) - timerOn)*ease(.02, dt);
  retU.uSeen.value += ((handsSeen ? 1 : 0) - retU.uSeen.value)*ease(.002, dt);
  retU.uHeld.value += ((poseHeld ? 1 : 0) - retU.uHeld.value)*ease(.0005, dt);
  reticle.visible = retU.uSeen.value > .01;
  if (reticle.visible) { retU.uTime.value = t % 1000; retU.uColor.value.copy(color); }
  gauge.t = Math.max(0, gauge.t - dt); gauge.x += (gauge.to - gauge.x)*ease(.00001, dt);
  timerRing.visible = !!timer || timerOn > .01 || burstT >= 0 || gauge.t > 0;
  if (timerRing.visible) {
    const nowMs = Date.now();
    if (timer) {
      const span = Math.max(1, timer.end - timer.start);
      timerU.uFrac.value = timer.paused != null ? timer.paused : Math.min(1, Math.max(0, (nowMs - timer.start)/span));
      timerU.uPaused.value = timer.paused != null ? 1 : 0;
      const left = timer.paused != null ? 1e9 : timer.end - nowMs;
      timerU.uUrgent.value += ((left < 10500 ? 1 : 0) - timerU.uUrgent.value)*ease(.05, dt);
    }
    if (burstT >= 0) { burstT += dt/1.3; if (burstT >= 1) burstT = -1; }
    if (gauge.t > 0) { timerU.uFrac.value = 1 - gauge.x; timerU.uPaused.value = timerU.uUrgent.value = 0; }
    timerU.uBurst.value = burstT; timerU.uOn.value = Math.max(timerOn, Math.min(1, gauge.t*3)); timerU.uTime.value = t % 1000; timerU.uColor.value.copy(accent);
  }

  // tipped toward you and swinging slowly, so its depth stays in view; side
  // on while it is apart, so the layers read
  // to the clock: a slow computer drops frames, not speed
  stir = swing(Math.max(dt, real));
  R.pull(S.pull.x);
  const ak = R.asmK(), sw = opts.swing*(handOn || gripped ? .35 : 1);
  rig.rotation.x = opts.tilt + .08*Math.sin(t*.45)*sw + S.lookY.x*.42 + S.leanX.x + .10*ak;
  rig.rotation.y = lim(.34*Math.sin(t*.31)*sw + S.lookX.x*.55 + S.leanY.x, 1.05)*(1 - ak*.8) + 1.0*ak + S.flip.x;
  rig.rotation.z = -roll.x;                              // clockwise is positive, as you see it
  rig.position.z = -2.6*ak + S.push.x; rig.position.x = -.40*ak;
  rig.scale.setScalar(Math.max(.5, S.grip.x));
  petK += ((pet ? 1 : 0) - petK)*ease(.02, dt);
  if (petK > .001) {
    if (blinkT >= 0) { blinkT += dt/.22; if (blinkT >= 1) blinkT = -1; }
    else if (pet && (blinkAt -= dt) < 0) { blinkT = 0; blinkAt = 2.2 + 3.6*Math.random(); }
    const shut = blinkT >= 0 ? Math.sin(blinkT*Math.PI) : 0, breath = 1 + .018*petK*Math.sin(t*1.3);
    rig.position.y = petK*.07*Math.sin(t*1.6);
    rig.rotation.x -= petK*.05*Math.sin(t*.8);
    rig.scale.x *= breath*(1 + .05*shut*petK); rig.scale.y *= breath*(1 - .4*shut*petK);
  } else rig.position.y = 0;
  asmTick(); if (!asmDone && R.asmPhase() < 0) { asmDone = true; waveT = 0; energy = 1.2; }
  if (R.asmPhase() >= 0) document.documentElement.style.setProperty('--asm', '#' + accent.clone().convertLinearToSRGB().getHexString());
  return amp;
}
function frame(now) {
  if (paused || !visible) { running = false; return; }
  // One steady loop: a timer in front of this landed on alternating gaps,
  // which reads as judder however low the average cost is.
  requestAnimationFrame(frame);
  if (now - lastDraw < interval - 4) return;
  measure(now - lastDraw); lastDraw = now;
  real = Math.min(.25, (now - last)/1000);                           // power-up keeps to the clock on a slow machine
  const dt = Math.min(.05, real); last = now;
  const t = now/1000 + skew, amp = step(t, dt);
  const plugBusy = JP.frame(t, dt, {color, energy, level: levelDisp, amp, mode, waveT});
  bloom.render(scene, cam);

  const busy = mode === 'speaking' || mode === 'thinking' || mode === 'processing' || levelDisp > .04 || waveT < 1 || burstT >= 0 || handsSeen > 0
    || (timer && timerU.uUrgent.value > .05) || plugBusy || R.asmPhase() >= 0 || stir > .02 || gauge.t > 0 || now - born < 3500;
  if (busy) lastBusy = now;
  const deep = now - lastBusy > 45000;
  const want = busy ? (eco || held ? 33.3 : 16.7) : (mode === 'sleeping' || deep || eco || !front) ? 50 : 33.3;
  if (want !== interval) { interval = want; avg = want; slow = 0; }
}
const born = performance.now();
wake();
}

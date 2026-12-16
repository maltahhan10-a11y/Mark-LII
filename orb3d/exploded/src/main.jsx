// The exploded core as a page. It answers to the same names as orb.html and hub.html
// (window.orb, window.hub), so Python does not care which look is on.
import {createRoot} from 'react-dom/client';
import {useEffect, useState} from 'react';
import {Canvas, useThree} from '@react-three/fiber';
import {PerformanceMonitor} from '@react-three/drei';
import {Bloom, EffectComposer} from '@react-three/postprocessing';
import * as THREE from 'three';
import gsap from 'gsap';
import font from '@fontsource/share-tech-mono/files/share-tech-mono-latin-400-normal.woff2';
import {Core, LAYERS, TimerRing} from './Core.jsx';
import {live, STATES} from './state.js';

document.fonts.add(new FontFace('Share Tech Mono', `url(${font})`));
live.hub = /[?&]hub/.test(location.search);
live.wobble = 0;

// ── apart and together: one timeline, played either way ────────────────────
// Each part leans in a little, flies out from the core in turn, overshoots and settles.
const tl = gsap.timeline({paused: true, onUpdate: wake, onReverseComplete: () => shiver()});
LAYERS.forEach(([name], i) => tl.to(live.layers, {[name]: 1, duration: 1.15 + i * .05, ease: 'back.inOut(1.35)'}, i * .075));
function shiver() { if (live.calm) return; gsap.fromTo(live, {wobble: 1}, {wobble: 0, duration: .5, ease: 'power2.out', overwrite: 'auto'}); }
function apart(on, fast = false) {
  if (live.calm) {                                          // Reduce motion: no flying parts, only the light changes
    tl.pause(); gsap.to(tl, {progress: on ? .0 : 0, duration: 0}); wake(); return;
  }
  if (on) tl.timeScale(fast ? 1.6 : .75).play();
  else tl.timeScale(2.6).reverse();                         // under a second, start to finish
  wake(1.2);
}

// ── when to draw ───────────────────────────────────────────────────────────
// React Three Fiber only draws when asked (frameloop="demand"); this asks at the pace the moment needs.
let draw = null, last = 0, moveUntil = 0;
function wake(s = .4) { moveUntil = Math.max(moveUntil, performance.now() + (typeof s === 'number' ? s : .4) * 1000); }
function pace() {
  const busy = performance.now() < moveUntil || live.flare > .05;
  if (live.eco) return busy ? 33 : live.mode === 'sleeping' ? 200 : 50;
  if (busy) return 16.6;
  return live.mode === 'speaking' || live.level > .04 || live.mode === 'thinking' || live.mode === 'processing' ? 16.6 : live.mode === 'sleeping' ? 100 : performance.now() - moveUntil > 45000 ? 66 : 33;
}
function loop(now) {
  requestAnimationFrame(loop);
  if (live.paused || live.hidden || document.hidden || !draw) return;
  if (now - last < pace() - 3) return;
  last = now; draw();
}
requestAnimationFrame(loop);

function Hook() {
  const {invalidate, gl, scene, camera} = useThree();
  useEffect(() => {
    draw = invalidate; gl.info.autoReset = false;
    window.__core = {gl, scene, camera, live, tl, calls: () => { gl.info.reset(); invalidate(); return new Promise(r => setTimeout(() => r(gl.info.render.calls), 120)); }};
    if (live.hub) scene.background = new THREE.Color('#0a0c0f');
  }, []);
  return null;
}
function Page() {
  const [rich, setRich] = useState(true), [eco, setEco] = useState(false);
  live.setEco = setEco;
  const drop = v => { live.rich = v; setRich(v); };
  return <Canvas frameloop="demand" dpr={[1, eco ? 1 : 1.5]} camera={{fov: 30, position: [0, 0, live.hub ? 11.5 : 10.2], near: 1, far: 40}}
    gl={{alpha: true, antialias: false, powerPreference: 'low-power', premultipliedAlpha: true, stencil: false}}
    onCreated={({gl}) => { gl.toneMapping = THREE.ACESFilmicToneMapping; gl.setClearColor(0, 0); }}>
    <Hook />
    <PerformanceMonitor bounds={() => [22, 55]} flipflops={3} onDecline={() => drop(false)} onIncline={() => drop(true)} onFallback={() => drop(false)}>
      <directionalLight position={[3, 4, 5]} intensity={1.5} color="#fff3e2" /><directionalLight position={[-4, -2, 3]} intensity={.5} color="#7fb4ff" />
      <Core /><TimerRing />
      {/* Only what is brighter than white glows: the metal stays crisp and nothing needs a layer. */}
      <EffectComposer multisampling={rich && !eco ? 4 : 0} frameBufferType={THREE.HalfFloatType}>
        <Bloom mipmapBlur luminanceThreshold={1} luminanceSmoothing={.15} intensity={rich ? .85 : .6} radius={.62} levels={rich && !eco ? 6 : 4} />
      </EffectComposer>
    </PerformanceMonitor>
  </Canvas>;
}
createRoot(document.getElementById('root')).render(<Page />);

// ── the names Python calls ─────────────────────────────────────────────────
let rest = 0;
const badge = document.getElementById('badge'), cap = document.getElementById('cap');
const LABEL = {speaking: 'Speaking', thinking: 'Thinking', processing: 'Working', listening: 'Listening', sleeping: 'Asleep', idle: 'Ready', error: 'Something went wrong'};
const label = () => { if (badge) badge.textContent = live.muted ? 'Microphone off' : LABEL[live.mode] || ''; };
const api = {
  setState(s) {
    s = String(s || 'idle').toLowerCase(); if (!STATES[s]) s = 'idle';
    const was = live.mode; if (s === was) return;
    live.mode = s; label(); clearTimeout(rest);
    const whole = STATES[s].spread === 0;
    if (whole) { if (STATES[was]?.spread !== 0) live.flare = 1; apart(false); }
    // Back at rest he stays whole for a moment: the next sentence usually follows.
    else if (s === 'error') { gsap.to(tl, {progress: .35, duration: .5}); rest = setTimeout(() => api.setState('listening'), 4000); }
    else rest = setTimeout(() => apart(true), s === 'sleeping' ? 4000 : tl.progress() > 0 ? 0 : 5000);
    wake(1);
  },
  setLevel(v) { live.level = Math.max(0, Math.min(1, +v || 0)); },
  setMuted(m) { live.muted = !!m; label(); wake(); },
  setAccent(h) { live.accent.set(h); wake(); },
  setTimer(t) { live.timer = t || null; wake(); },
  setGaze(x, y) { live.gaze = [Math.max(-1, Math.min(1, +x || 0)), Math.max(-1, Math.min(1, +y || 0))]; },
  setPet(on) { live.pet = !!on; wake(); },
  setHands(n) { live.hands = n | 0; live.flare = Math.max(live.flare, n ? .35 : 0); },
  setPower(p) { p = p || {}; live.paused = !!p.paused; const calm = !!p.calm;
    if (calm !== live.calm) { live.calm = calm; if (calm) { tl.pause().progress(0); } else if (STATES[live.mode].spread) apart(true); }
    if (!!p.eco !== live.eco) { live.eco = !!p.eco; live.setEco?.(live.eco); } wake(); },
  setVisible(v) { live.hidden = !v; wake(); },
  pulse() { live.flare = 1; wake(); }, timerDone() { live.timer = null; live.flare = 1.4; wake(1); },
  boot() { if (!live.calm) { tl.progress(1).pause(); live.flare = 1.2; apart(false); rest = setTimeout(() => apart(true), 2600); } },
  assemble() { if (live.calm) return api.pulse(); tl.timeScale(1.6).play(); rest = setTimeout(() => { live.flare = 1; apart(false); }, 1500); wake(3); },
  setCaption(s) { if (cap) { cap.textContent = String(s || '').slice(0, 260); cap.classList.toggle('on', !!s); clearTimeout(cap._t); cap._t = setTimeout(() => cap.classList.remove('on'), 5000 + 45 * cap.textContent.length); } },
  setTheme(t) { document.documentElement.style.setProperty('--pri', t?.pri || '#31d7ff'); },
};
// Calls for things this look has no place for (part colours, figures) are simply ignored.
const any = new Proxy(api, {get: (o, k) => (k in o ? o[k] : () => {})});
window.orb = any; window.hub = any;
window.JP = {init() {}, frame() {}, register() {}, call() {}};
tl.progress(1); label();

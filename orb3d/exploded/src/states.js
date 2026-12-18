// What each state asks for, and the numbers that move towards it. Nothing here draws.
// The table is the one in the Helix Core spec; "sleeping" is ours, because JARVIS has that state too.
import * as THREE from 'three';
import {CELLS, CELL_R, LAST, LAYERS} from './layers.js';

export const CYAN = '#38e8ff', VIOLET = '#7a55ff', AMBER = '#ffb547', RED = '#ff4d5e', ASLEEP = '#5d7f96';
//   iris, glow, speed, HUD, voice bars at rest, lightning, colour; sway: how much he tilts as he floats,
//   turn: how far he looks round (radians), arm: how far the armour stands open
export const STATES = {
  idle:      {iris: .90, gain: 1.0,  speed: 1.0, hud: .7,  bars: 0,   arcs: 0, sway: 1,   turn: .22, arm: .12},
  listening: {iris: 1,   gain: 1.1,  speed: 1.4, hud: 1,   bars: .35, arcs: 0, sway: .6,  turn: .08, arm: .40},
  thinking:  {iris: .70, gain: 1.0,  speed: 3.2, hud: 1,   bars: 0,   arcs: 6, sway: 1.3, turn: .20, arm: .75, hue: VIOLET, mix: .7},
  speaking:  {iris: 1,   gain: 1.15, speed: 1.8, hud: 1,   bars: .12, arcs: 0, sway: 1,   turn: .13, arm: .25},
  error:     {iris: .35, gain: .8,   speed: .4,  hud: .85, bars: 0,   arcs: 2, sway: .3,  turn: .05, arm: 0,   hue: AMBER, mix: 1},
  sleeping:  {iris: .42, gain: .34,  speed: .22, hud: .28, bars: 0,   arcs: 0, sway: .5,  turn: .12, arm: 0,   hue: ASLEEP, mix: .8},
};
STATES.processing = STATES.thinking;
STATES.attending = STATES.listening;

// A spring, so a change that arrives in the middle of a move carries the speed it already has.
export class Spring {
  constructor(x = 0, stiffness = 170, damping = 26) { this.x = x; this.v = 0; this.to = x; this.k = stiffness; this.c = damping; }
  step(dt) {
    for (let left = dt; left > 1e-6; left -= 1 / 120) {
      const h = Math.min(left, 1 / 120);
      this.v += (this.k * (this.to - this.x) - this.c * this.v) * h;
      this.x += this.v * h;
    }
    return this.x;
  }
  set(x) { this.x = this.to = x; this.v = 0; }
  get still() { return Math.abs(this.to - this.x) < 1e-3 && Math.abs(this.v) < 1e-3; }
}

const mixed = (a, b, k) => { const p = new THREE.Color(a), q = new THREE.Color(b), s = THREE.SRGBColorSpace, x = p.getRGB({}, s), y = q.getRGB({}, s);
  return p.setRGB(x.r + (y.r - x.r) * k, x.g + (y.g - x.g) * k, x.b + (y.b - x.b) * k, s); };
const KICK_S = .4, LEAVE_S = .070, RETURN_S = .045;      // how long after its neighbour a layer sets off, and comes home
const FACE = [-.23, .17];                                 // he is never seen dead straight on: turned and leaned a little, so every step in depth shows
const BORN = 2.5, TAU = Math.PI * 2;
const HEARD = .07, ATTENTIVE_S = 7;        // a sound this loud counts as somebody talking, and he stays attentive this long after

const ease = k => (k <= 0 ? 0 : k >= 1 ? 1 : 1 - (1 - k) ** 3), ramp = (t, from, long) => Math.min(1, Math.max(0, (t - from) / long));
// The power-up, 2.4 seconds: what is lit, and how far, `t` seconds in. The times are the spec's.
export function born(t) {
  const flick = (t > .90 && t < .95) || (t > .99 && t < 1.04) || (t > 1.08 && t < 1.13) || t > 1.17 ? 1 : 0;
  return {ring: ramp(t, 0, .3), spin: ease(ramp(t, .45, .9)), plasma: flick, core: ease(ramp(t, .9, .7)), collar: ramp(t, 1.30, .45), iris: t > 1.8 ? 1 : 0, hud: ease(ramp(t, 2.0, .4)), hull: ramp(t, .45, .3),
    cell: i => { const k = t - 1.1 - i * .040; return k < 0 ? 0 : k < .12 ? 2.2 : 1; }, lens: i => ease(ramp(t, 1.5 + i * .08, .16))};
}

export class Live {
  constructor() {
    Object.assign(this, {mode: 'idle', base: CYAN, muted: false, level: 0, amp: 0, t: 0, phase: 0,
      gain: 1, speed: 1, hud: .7, bars: 0, arcs: 0, lag: 1, stator: 0, cage: 0, beat: 0, sway: 1, violet: 0, amber: 0, talk: 0,
      apart: 0, since: 9, kick: 0, flare: 0, shake: 0, hudWait: 0, attentive: 0, loud: 0, quiet: 0,
      gaze: [0, 0], look: [0, 0], pet: false, calm: false, timer: null, born: 99, show: 99});
    this.iris = new Spring(.9, 170, 26);
    this.open = new Spring(0, 18, 8.5);     // how far apart the whole is, 0 to 1: the camera follows this one
    this.far = Object.fromEntries(LAYERS.map(([name]) => [name, new Spring(0, 18, 8.5)]));      // and each layer has its own
    this.pulled = Object.fromEntries(LAYERS.map(([name]) => [name, new Spring(0, 170, 26)]));  // one layer slid forward to be looked at
    this.arm = new Spring(.12, 60, 12); this.clamp = new Spring(0, 110, 15); this.rise = new Spring(0, 120, 14);
    this.pose = [new Spring(FACE[0], 9, 5.6), new Spring(FACE[1], 9, 5.6)];
    this.cells = new Float32Array(CELLS).fill(.42); this.bands = new Float32Array(CELLS); this.heard = null; this.heardAt = -9;
    this.wave = {r: 9, k: 0, next: 0};     // the ring of light that runs outwards on a syllable
    this.colour = new THREE.Color(CYAN); this.tint = new THREE.Color(CYAN);
    this.retint();
  }
  // What is on show: awake with nobody talking looks like the spec's idle, and wakes at the first sound.
  get shown() { return this.mode === 'listening' && this.attentive <= 0 ? 'idle' : this.mode; }
  retint() {
    const s = STATES[this.shown] || STATES.idle;
    this.tint.copy(this.muted && this.shown !== 'sleeping' ? new THREE.Color(RED) : s.hue ? mixed(this.base, s.hue, s.mix) : new THREE.Color(this.base));
  }
  enter(mode) {
    const was = this.shown;
    this.mode = mode;
    if (mode === 'listening') this.attentive = ATTENTIVE_S;
    if (mode === 'listening' && (was === 'idle' || was === 'sleeping') && !this.muted) this.wake();
    if (mode === 'error' && was !== 'error') this.shake = 1;
    this.retint();
  }
  wake() { this.kick = 1; this.hudWait = .15; }                      // ignition on the plasma; the HUD follows a moment later

  step(dt) {
    const before = this.shown;
    if (this.mode === 'listening') {
      this.loud = this.level > HEARD ? this.loud + dt : 0;             // a click or a cough does not wake the machine
      this.attentive = this.loud > .12 ? ATTENTIVE_S : Math.max(0, this.attentive - dt);
    }
    if (this.shown !== before) { this.retint(); if (before === 'idle') this.hudWait = .15; }
    const s = STATES[this.shown] || STATES.idle, k = 1 - Math.exp(-4 * dt), calm = this.calm, talking = this.mode === 'speaking';
    this.t += dt; if (this.born < BORN) this.born += dt; if (this.show < 9) this.show += dt;
    this.quiet = this.shown === 'idle' && !this.apart ? this.quiet + dt : 0;
    this.hudWait = Math.max(0, this.hudWait - dt);
    const speed = calm ? Math.min(s.speed, .5) : s.speed;
    this.speed += (speed - this.speed) * k;
    this.gain += (s.gain - this.gain) * k;
    this.sway += (s.sway - this.sway) * k;
    this.violet += ((s.hue === VIOLET ? 1 : 0) - this.violet) * k; this.amber += ((s.hue === AMBER ? 1 : 0) - this.amber) * k;
    this.talk += ((talking ? 1 : 0) - this.talk) * (1 - Math.exp(-dt / (talking ? .08 : .04)));          // talk over him and the voice is gone from the light within 120 ms
    if (!this.hudWait) { this.hud += ((this.muted ? Math.min(s.hud, .6) : s.hud) - this.hud) * k; this.bars += ((this.muted ? 0 : s.bars) - this.bars) * k; }
    this.arcs = calm ? 0 : s.arcs;
    this.colour.lerp(this.tint, k);
    this.kick = Math.max(0, this.kick - dt / KICK_S);
    this.flare *= Math.exp(-dt / .28);
    this.shake = Math.max(0, this.shake - dt / .15);
    // the voice: quick up, slower down, so syllables punch without flickering (the same at any frame rate)
    const f = dt * 60, a = this.level > this.amp ? .5 : .12, rose = this.level - this.amp;
    this.amp += (this.level - this.amp) * (1 - Math.pow(1 - a, f));
    if (talking && !calm && rose > .22 && this.t > this.wave.next) this.ring(.5 + rose);
    if (this.wave.k > 0) { this.wave.r += dt * 1.9; this.wave.k = this.wave.r > 1.7 ? 0 : this.wave.k * Math.exp(-dt * 1.5); }
    // one shared phase; the stator answers about 120 ms late and the cage runs on a little
    const spin = this.born < BORN ? born(this.born).spin : 1, on = dt * this.speed * spin;
    this.phase += on;
    this.lag += (this.speed - this.lag) * (1 - Math.exp(-dt / .12));
    this.stator += dt * this.lag * spin;
    this.cage += spin * dt * (this.speed + (this.speed - this.lag) * 1.5);
    this.beat += dt * Math.min(this.speed, 2) * .6 * TAU;
    this.light(talking, dt);
    // the shutter opens a touch past its mark and settles; it closes without bouncing
    const to = this.born < BORN && !born(this.born).iris ? 0 : this.open.to > .5 ? 1 : this.muted && s.iris > .75 ? .75 : s.iris;
    if (to !== this.iris.to) { this.iris.c = to > this.iris.to && !calm ? 18.7 : 26; this.iris.to = to; }
    this.iris.step(dt);
    // apart and together: every layer has its own spring and sets off a moment after its neighbour
    this.since += dt; this.open.to = this.apart;
    for (const [name, , , order] of LAYERS) { if (this.since >= (this.apart ? order * LEAVE_S : (LAST - order) * RETURN_S)) this.far[name].to = this.apart; this.far[name].step(dt); this.pulled[name].step(dt); }
    this.open.step(dt);
    this.clamp.to = this.apart > .02 ? 1 : 0; this.clamp.step(dt);
    this.arm.to = calm ? .1 : s.arm + (talking ? this.amp * .5 : 0); this.arm.step(dt);
    if (this.born < BORN && this.born > .3) this.rise.to = 0; this.rise.step(dt);
    // where he faces: turned a little to one side, wandering slowly, and swinging right round when he is shown off
    const w = s.turn * (calm ? 0 : 1), swing = this.show < 5 ? Math.sin(Math.PI * Math.min(1, this.show / 5)) : 0, r = this.show / 5 * TAU;
    this.pose[0].to = FACE[0] * (1 - swing) + w * Math.sin(this.t * .17) + swing * .54 * Math.sin(r); this.pose[1].to = FACE[1] + w * .34 * Math.sin(this.t * .113 + 1) + swing * .12 * (1 - Math.cos(r)) / 2;
    if (this.shown === 'listening' || this.shown === 'attending') this.pose[0].to *= .62;                // somebody is talking to him: he turns to face them
    this.pose[0].step(dt); this.pose[1].step(dt);
    for (const i of [0, 1]) this.look[i] += (this.gaze[i] - this.look[i]) * (1 - Math.exp(-dt / .2));
  }
  ring(k) { this.wave.r = 0; this.wave.k = Math.min(1.1, k); this.wave.next = this.t + .42; }
  // How bright each of the eighteen cells is. The formula is the spec's; the voice comes from real sound bands when somebody sends them.
  light(talking, dt) {
    const t = this.t, real = this.heard && t - this.heardAt < .25, b = this.born < BORN ? born(this.born) : null;
    for (let i = 0; i < CELLS; i++) {
      const voice = talking || this.mode === 'attending' || this.shown === 'listening' ? (real ? this.heard[i] : this.amp * (.55 + .45 * Math.sin(1.3 * i + 7 * t) * Math.sin(.47 * i - 3.1 * t))) : 0;
      const band = this.bands[i] += (voice - this.bands[i]) * (1 - Math.exp(-dt / (voice > this.bands[i] ? .03 : .18)));
      const chase = this.violet * (.5 + .5 * Math.sin(5 * this.phase - i * TAU / 6)) ** 6, blink = this.amber > .8 && i % 2 === (Math.floor(t * 2.4) & 1) ? -.5 : 0;
      const wave = this.wave.k > 0 ? this.wave.k * .5 * Math.exp(-(((CELL_R - this.wave.r) * 7) ** 2)) : 0;
      this.cells[i] = Math.max(.02, .42 + .08 * Math.sin(1.1 * t + .35 * i) + band * 1.2 + chase * .9 + blink * .8 + wave) * (b ? b.cell(i) : 1);
    }
  }
  send(bands) { this.heard = bands; this.heardAt = this.t; }
  go(amount) { this.apart = Math.min(1, Math.max(0, amount)); this.since = 0; if (!this.apart) this.pull(''); }
  pull(name) { for (const n in this.pulled) this.pulled[n].to = n === name && !this.pulled[n].to ? 1 : 0; }
  jump(apart) { this.apart = apart ? 1 : 0; this.since = 9; this.open.set(this.apart); this.clamp.set(this.apart); for (const n in this.far) { this.far[n].set(this.apart); this.pulled[n].set(0); } }      // Reduce Motion: no flying parts
  start() { if (this.calm) return; this.born = 0; this.rise.set(1); this.rise.to = 1; this.iris.set(0); this.show = 1.2; }
  get settled() { return [this.open, ...Object.values(this.far)].every(s => Math.abs(s.to - s.x) < .004 && Math.abs(s.v) < .02); }
  get moving() { return !this.settled || !this.iris.still || this.kick > 0 || this.flare > .04 || this.born < BORN || this.show < 5 || this.wave.k > .02; }
  // How bright the core and plasma are: the state, the voice, a slow breath and the kick on waking.
  get power() { return (this.gain * (1 + this.amp * (this.mode === 'speaking' ? .35 : .12) + .05 * Math.sin(this.t * 2.2)) + this.kick * this.kick * .3 + this.flare * .5) * (this.born < BORN ? born(this.born).core : 1); }
}

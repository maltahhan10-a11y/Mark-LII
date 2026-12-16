// What each state asks for, and the numbers that move towards it. Nothing here draws.
// The table is the one in the Helix Core spec; "sleeping" is ours, because JARVIS has that state too.
import * as THREE from 'three';

export const CYAN = '#38e8ff', VIOLET = '#7a55ff', AMBER = '#ffb547', RED = '#ff4d5e', ASLEEP = '#5d7f96';
//              iris  glow  speed  HUD  voice bars at rest  lightning  colour
export const STATES = {
  idle:      {iris: .90, gain: 1.0,  speed: 1.0, hud: .7,  bars: 0,   arcs: 0},
  listening: {iris: 1,   gain: 1.1,  speed: 1.4, hud: 1,   bars: .35, arcs: 0},
  thinking:  {iris: .70, gain: 1.0,  speed: 3.2, hud: 1,   bars: 0,   arcs: 6, hue: VIOLET, mix: .7},
  speaking:  {iris: 1,   gain: 1.15, speed: 1.8, hud: 1,   bars: .12, arcs: 0},
  error:     {iris: .35, gain: .8,   speed: .4,  hud: .85, bars: 0,   arcs: 2, hue: AMBER, mix: 1},
  sleeping:  {iris: .42, gain: .34,  speed: .22, hud: .28, bars: 0,   arcs: 0, hue: ASLEEP, mix: .8},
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
const APART_S = 1.4, TOGETHER_S = 1.2, KICK_S = .4;
const HEARD = .07, ATTENTIVE_S = 7;        // a sound this loud counts as somebody talking, and he stays attentive this long after

export class Live {
  constructor() {
    Object.assign(this, {mode: 'idle', base: CYAN, muted: false, level: 0, amp: 0, t: 0, phase: 0,
      gain: 1, speed: 1, hud: .7, bars: 0, arcs: 0, lag: 1, coil: 1, stator: 0, cage: 0, beat: 0, beat01: 0,
      apart: 0, ramp: 0, kick: 0, flare: 0, shake: 0, hudWait: 0, attentive: 0, loud: 0,
      gaze: [0, 0], look: [0, 0], pet: false, calm: false, sway: 0, timer: null});
    this.iris = new Spring(.9, 170, 26);
    this.open = new Spring(0);             // how far apart, 0 to 1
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
    const s = STATES[this.shown] || STATES.idle, k = 1 - Math.exp(-4 * dt), calm = this.calm;
    this.t += dt;
    this.hudWait = Math.max(0, this.hudWait - dt);
    const speed = calm ? Math.min(s.speed, .5) : s.speed;
    this.speed += (speed - this.speed) * k;
    this.gain += (s.gain - this.gain) * k;
    if (!this.hudWait) { this.hud += ((this.muted ? Math.min(s.hud, .6) : s.hud) - this.hud) * k; this.bars += ((this.muted ? 0 : s.bars) - this.bars) * k; }
    this.arcs = calm ? 0 : s.arcs;
    this.colour.lerp(this.tint, k);
    this.kick = Math.max(0, this.kick - dt / KICK_S);
    this.flare *= Math.exp(-dt / .28);
    this.shake = Math.max(0, this.shake - dt / .15);
    // the voice: quick up, slower down, so syllables punch without flickering (the same at any frame rate)
    const f = dt * 60, a = this.level > this.amp ? .5 : .12;
    this.amp += (this.level - this.amp) * (1 - Math.pow(1 - a, f));
    // one shared phase; the stator answers about 120 ms late and the cage runs on a little
    this.phase += dt * this.speed;
    this.lag += (this.speed - this.lag) * (1 - Math.exp(-dt / .12));
    this.stator += dt * this.lag;
    this.cage += dt * (this.speed + (this.speed - this.lag) * 1.5);
    this.beat += dt * Math.min(this.speed, 2) * .6 * Math.PI * 2;
    // the shutter opens a touch past its mark and settles; it closes without bouncing
    const to = this.muted && s.iris > .75 ? .75 : s.iris;
    if (to !== this.iris.to) { this.iris.c = to > this.iris.to && !calm ? 18.7 : 26; this.iris.to = to; }
    this.iris.step(dt);
    // apart and together: an even ramp with the spring following it
    const step = dt / (this.apart ? APART_S : TOGETHER_S);
    this.ramp = this.apart ? Math.min(1, this.ramp + step) : Math.max(0, this.ramp - step);
    this.open.to = this.ramp; this.open.step(dt);
    this.look[0] += (this.gaze[0] - this.look[0]) * (1 - Math.exp(-dt / .2));
    this.look[1] += (this.gaze[1] - this.look[1]) * (1 - Math.exp(-dt / .2));
  }
  jump(apart) { this.apart = this.ramp = apart ? 1 : 0; this.open.set(this.ramp); }        // Reduce Motion: no flying parts
  get moving() { return this.ramp !== this.apart || !this.open.still || !this.iris.still || this.kick > 0 || this.flare > .04; }
  // How bright the core and plasma are: the state, the voice, a slow breath and the kick on waking.
  get power() { return this.gain * (1 + this.amp * (this.mode === 'speaking' ? .35 : .12) + .05 * Math.sin(this.t * 2.2)) + this.kick * this.kick * .3 + this.flare * .5; }
}

// How far one layer has gone when the whole is `open` apart: the inner ones leave first.
export function travel(open, offset) {
  const p = Math.min(1, Math.max(0, open * 1.35 - Math.abs(offset) / 2 * .35));
  return p < .5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2;
}

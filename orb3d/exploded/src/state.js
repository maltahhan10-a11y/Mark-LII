// Everything that changes every frame lives here, outside React: nothing re-renders
// because a number moved.
import * as THREE from 'three';

export const CYAN = '#31d7ff', AMBER = '#ffab3d', RED = '#ff4d5e';
// What each state asks for. spread: 0 assembled, 1 apart. spin: gear speed. glow: the core.
export const STATES = {
  idle:       {spread: 1,   spin: .22, glow: .9,  hue: null},
  listening:  {spread: 1,   spin: .30, glow: 1.1, hue: null},       // the resting state: awake, waiting
  attending:  {spread: 0,   spin: .55, glow: 1.6, hue: null},       // somebody is talking to him
  thinking:   {spread: 0,   spin: 2.4, glow: 1.5, hue: null},
  processing: {spread: 0,   spin: 3.0, glow: 1.5, hue: null},
  speaking:   {spread: 0,   spin: .9,  glow: 1.5, hue: null},
  error:      {spread: .35, spin: .05, glow: 1.2, hue: AMBER},
  sleeping:   {spread: 1,   spin: .03, glow: .25, hue: '#5d7386'},
};
export const live = {
  mode: 'idle', muted: false, accent: new THREE.Color(CYAN), colour: new THREE.Color(CYAN),
  level: 0, bass: 0, mid: 0, high: 0, spin: .2, glow: 1, flare: 0, turn: 0, t: 0,
  layers: {},                                             // GSAP writes how far each layer has moved, 0 to 1
  eco: false, paused: false, calm: false, hidden: false, rich: true, moving: 0, hub: false,
  gaze: [0, 0], look: [0, 0], pet: false, hands: 0, timer: null,
};
const ease = (dt, s) => 1 - Math.exp(-dt / s);
const target = new THREE.Color();

export function step(dt) {
  const s = STATES[live.mode] || STATES.idle, k = ease(dt, .16);       // blends over about half a second
  live.t += dt;
  live.spin += ((live.calm ? Math.min(s.spin, .12) : s.spin) - live.spin) * k;
  live.glow += (s.glow - live.glow) * k;
  target.set(live.muted ? RED : s.hue || '#' + live.accent.getHexString());
  live.colour.lerp(target, k);
  live.flare *= Math.exp(-dt / .28);
  // One loudness comes from Python (the speaker's own level). Three followers of different speed
  // stand in for low, middle and high: the core swells, the rings answer, the light flickers.
  const f = dt * 60, v = live.level;
  live.bass += (v - live.bass) * Math.min(1, .12 * f);
  live.mid += (v - live.mid) * Math.min(1, .08 * f);
  live.high += (Math.abs(v - live.bass) * 2.2 - live.high) * Math.min(1, .30 * f);
  live.turn += dt * (live.spin + live.mid * 1.6);
  live.look[0] += (live.gaze[0] - live.look[0]) * ease(dt, .2);
  live.look[1] += (live.gaze[1] - live.look[1]) * ease(dt, .2);
}

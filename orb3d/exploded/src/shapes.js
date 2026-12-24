// Shapes that gears.js does not have: turned rings, pieces of a ring, wound wire.
import * as THREE from 'three';
import {solid} from './gears.js';

const TAU = Math.PI * 2;
export const M = () => new THREE.Matrix4();
export const box = (x, y, z) => new THREE.BoxGeometry(x, y, z);
export const hex = (r, h) => new THREE.CylinderGeometry(r, r, h, 6).rotateX(Math.PI / 2);
export const rod = (r, h, n = 10) => new THREE.CylinderGeometry(r, r, h, n).rotateX(Math.PI / 2);
export const ball = (r, w = 12, h = 8) => new THREE.SphereGeometry(r, w, h);
export const screw = (r, h, n = 12) => new THREE.CylinderGeometry(r * .78, r, h, n).rotateX(Math.PI / 2);
// A block with its edges taken off, so every edge catches the light.
export const block = (x, y, z, ch) => { const s = new THREE.Shape(), a = x / 2 - ch, b = y / 2 - ch; s.moveTo(-a, -b); s.lineTo(a, -b); s.lineTo(a, b); s.lineTo(-a, b); s.closePath(); return solid(s, z - ch * 2, ch); };

// One turned face: the ring swept by the line from (r0, z0) to (r1, z1), or only the part of it between two
// angles. Faces meet in a crisp edge. Seen from outside, go round the section anticlockwise (r to the right, z up).
export function face(r0, z0, r1, z1, seg = 128, a0 = 0, a1 = TAU) {
  const L = Math.hypot(r1 - r0, z1 - z0), nr = (z1 - z0) / L, nz = -(r1 - r0) / L, p = new Float32Array(seg * 6 + 6), n = new Float32Array(seg * 6 + 6), idx = new Uint16Array(seg * 6);
  for (let i = 0; i <= seg; i++) {
    const a = a0 + i / seg * (a1 - a0), c = Math.cos(a), s = Math.sin(a), o = i * 6, k = i * 2;
    p[o] = c * r0; p[o + 1] = s * r0; p[o + 2] = z0; p[o + 3] = c * r1; p[o + 4] = s * r1; p[o + 5] = z1;
    n[o] = n[o + 3] = c * nr; n[o + 1] = n[o + 4] = s * nr; n[o + 2] = n[o + 5] = nz;
    if (i < seg) { idx[o] = k; idx[o + 1] = k + 2; idx[o + 2] = k + 1; idx[o + 3] = k + 1; idx[o + 4] = k + 2; idx[o + 5] = k + 3; }
  }
  return made(p, n, idx);
}
export function made(p, n, idx) {
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(Float32Array.from(p), 3)); g.setAttribute('normal', new THREE.BufferAttribute(Float32Array.from(n), 3)); g.setIndex(new THREE.BufferAttribute(Uint16Array.from(idx), 1));
  return g;
}
// The flat end of a piece of ring: the section itself, standing at angle a.
function end(section, a, side) {
  const c = Math.cos(a), s = Math.sin(a), p = [], n = [], idx = [];
  for (const [r, z] of section) { p.push(c * r, s * r, z); n.push(-s * side, c * side, 0); }
  for (let i = 1; i < section.length - 1; i++) idx.push(0, side > 0 ? i + 1 : i, side > 0 ? i : i + 1);
  return made(p, n, idx);
}
// A whole ring, or a piece of one, from its section: a list of [r, z] corners, anticlockwise.
export function turned(bag, look, section, seg = 128, a0, a1, at) {
  section.forEach((a, i) => { const b = section[(i + 1) % section.length]; bag.add(face(...a, ...b, seg, a0, a1), typeof look === 'function' ? look(i) : look, at); });
  if (a1 !== undefined) for (const [a, side] of [[a0, -1], [a1, 1]]) bag.add(end(section, a, side), typeof look === 'function' ? look(-1) : look, at);
}
export const chamfered = (ri, ro, z0, z1, ch = .006) => [[ri, z0], [ro, z0], [ro, z1 - ch], [ro - ch, z1], [ri + ch, z1], [ri, z1 - ch]];
export const ring = (bag, look, ri, ro, z0, z1, ch = .006, seg = 128) => turned(bag, look, chamfered(ri, ro, z0, z1, ch), seg);
export const bolts = (bag, n, r, z, look, {size = .016, off = 0, h = .016} = {}) => bag.round(n, r, hex(size, h), look, {z: z + h / 2, off});

// One turn of wire round a block y by z, with its corners rounded. The block's axis is x.
export function loop(y, z, corner, wire, round = 5, bend = 3) {
  const path = [], p = [], n = [], idx = [];
  for (const [sy, sz, a0] of [[1, 1, 0], [-1, 1, 1], [-1, -1, 2], [1, -1, 3]]) for (let i = 0; i <= bend; i++) {
    const a = (a0 + i / bend) * Math.PI / 2, c = Math.cos(a), s = Math.sin(a); path.push([sy * (y / 2 - corner) + c * corner, sz * (z / 2 - corner) + s * corner, c, s]);
  }
  const P = path.length;
  path.forEach(([cy, cz, oy, oz]) => { for (let k = 0; k < round; k++) { const b = k / round * TAU, u = Math.cos(b), v = Math.sin(b); p.push(v * wire, cy + oy * u * wire, cz + oz * u * wire); n.push(v, oy * u, oz * u); } });
  for (let i = 0; i < P; i++) for (let k = 0; k < round; k++) { const a = i * round + k, b = i * round + (k + 1) % round, c = (i + 1) % P * round + k, d = (i + 1) % P * round + (k + 1) % round; idx.push(a, c, b, b, c, d); }
  return made(p, n, idx);
}

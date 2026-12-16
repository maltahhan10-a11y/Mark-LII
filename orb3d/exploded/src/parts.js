// The shapes of the ten layers, back to front. Sizes are fractions of the crown bezel's radius.
// Where the spec's table and its pictures disagree on the rotor and stator (0.6 in one, 0.9 in the
// other) these follow the pictures.
import * as THREE from 'three';
import {Bag, LOOK} from './metal.js';
import {circle, gear, plate, ringGear, solid} from './gears.js';

const TAU = Math.PI * 2, M = () => new THREE.Matrix4();
const box = (x, y, z) => new THREE.BoxGeometry(x, y, z);
const hex = (r, h) => new THREE.CylinderGeometry(r, r, h, 6).rotateX(Math.PI / 2);
const rod = (r, h, n = 10) => new THREE.CylinderGeometry(r, r, h, n).rotateX(Math.PI / 2);

// One turned face: the ring swept by the line from (r0, z0) to (r1, z1). Faces meet in a crisp edge.
// Seen from outside, go round the section anticlockwise (r to the right, z up).
export function face(r0, z0, r1, z1, seg = 128) {
  const L = Math.hypot(r1 - r0, z1 - z0), nr = (z1 - z0) / L, nz = -(r1 - r0) / L, p = new Float32Array(seg * 6 + 6), n = new Float32Array(seg * 6 + 6), idx = new Uint16Array(seg * 6);
  for (let i = 0; i <= seg; i++) {
    const a = i / seg * TAU, c = Math.cos(a), s = Math.sin(a), o = i * 6, k = i * 2;
    p[o] = c * r0; p[o + 1] = s * r0; p[o + 2] = z0; p[o + 3] = c * r1; p[o + 4] = s * r1; p[o + 5] = z1;
    n[o] = n[o + 3] = c * nr; n[o + 1] = n[o + 4] = s * nr; n[o + 2] = n[o + 5] = nz;
    if (i < seg) { idx[o] = k; idx[o + 1] = k + 2; idx[o + 2] = k + 1; idx[o + 3] = k + 1; idx[o + 4] = k + 2; idx[o + 5] = k + 3; }
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3)); g.setAttribute('normal', new THREE.BufferAttribute(n, 3)); g.setIndex(new THREE.BufferAttribute(idx, 1));
  return g;
}
// A whole ring from its section: a list of [r, z] corners, anticlockwise.
function turned(bag, look, section, seg) {
  section.forEach((a, i) => { const b = section[(i + 1) % section.length]; bag.add(face(...a, ...b, seg), look); });
}
const ring = (bag, look, ri, ro, z0, z1, ch = .006, seg = 128) =>
  turned(bag, look, [[ri, z0], [ro, z0], [ro, z1 - ch], [ro - ch, z1], [ri + ch, z1], [ri, z1 - ch]], seg);
const bolts = (bag, n, r, z, look, {size = .016, off = 0, h = .016} = {}) => bag.round(n, r, hex(size, h), look, {z: z + h / 2, off});

// 01: the back plate, its fins, vents and hub
function basePlate(mat) {
  const b = new Bag();
  b.add(plate(.94, .07, .045, .007, 24), LOOK.graphite);
  b.round(72, .775, box(.30, .011, .052), LOOK.gunmetal, {z: .046});
  b.round(36, .43, box(.12, .022, .004), LOOK.black, {z: .031});
  for (const r of [.535, .57, .30]) b.add(face(r + .007, .0312, r, .0312), LOOK.black);
  ring(b, LOOK.gunmetal, .07, .235, .02, .075);
  bolts(b, 6, .17, .075, LOOK.bare, {size: .024, h: .02});
  b.add(face(.949, .018, .949, .030), LOOK.light); b.add(face(.949, .030, .938, .0315), LOOK.light);
  return {still: b.mesh(mat.metal)};
}

// 02: forty twisted blades between a hub and a shroud
function blade(r0, r1) {
  const R = 7, C = 3, p = [], idx = [];
  for (let i = 0; i <= R; i++) for (let j = 0; j <= C; j++) {
    const t = i / R, turn = .42 + t * .75, h = (.034 + t * .016) * (j / C * 2 - 1), bow = (1 - (j / C * 2 - 1) ** 2) * .008;
    p.push(r0 + (r1 - r0) * t, h * Math.cos(turn) - bow * Math.sin(turn), h * Math.sin(turn) + bow * Math.cos(turn));
    if (i < R && j < C) { const k = i * (C + 1) + j; idx.push(k, k + C + 1, k + 1, k + 1, k + C + 1, k + C + 2); }
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3)); g.setIndex(idx); g.computeVertexNormals();
  return g;
}
function turbine(mat) {
  const b = new Bag(), wing = new Bag();
  ring(b, LOOK.titanium, .345, .42, -.04, .04); ring(b, LOOK.titanium, .872, .915, -.035, .035);
  bolts(b, 24, .383, .04, LOOK.polished, {size: .011, h: .012});
  b.round(20, .894, box(.014, .062, .004), {...LOOK.light, e: -1.9}, {z: .037});
  wing.round(40, 0, blade(.415, .876), {c: '#aab4c0', r: .26, m: 1, b: 0});
  return {still: b.mesh(mat.metal), blades: wing.mesh(mat.blade)};
}

// 03: vanes leaning the other way
function stator(mat) {
  const b = new Bag();
  ring(b, LOOK.graphite, .40, .432, -.02, .02); ring(b, {...LOOK.graphite, c: '#2a323d'}, .90, .932, -.022, .022);
  b.round(28, .666, box(.476, .046, .007), {...LOOK.graphite, c: '#252d37'}, {lay: M().makeRotationX(-.85)});
  return {still: b.mesh(mat.metal)};
}

// 04: sun, six planets and a ring gear that really mesh, and the carrier that holds the planets
export const TEETH = {sun: 24, planet: 12, ring: 48, module: .022}, ORBIT = TEETH.module * (TEETH.sun + TEETH.planet) / 2;
function gearbox(mat) {
  const {sun, planet, ring: rg, module: m} = TEETH, still = new Bag(), s = new Bag(), p = new Bag(), c = new Bag();
  still.add(ringGear(rg, m, .05, .112), LOOK.brass);
  s.add(gear(sun, m, .04, {hole: .34, windows: 6}), LOOK.titanium);
  p.add(gear(planet, m, .042, {hole: .3}), {...LOOK.gunmetal, c: '#5a6675'});
  // the carrier: a lobe over every planet, a jewel in each, holes between
  const sh = new THREE.Shape(), N = 144;
  for (let i = 0; i <= N; i++) { const a = i / N * TAU, r = .404 + .052 * Math.cos(6 * a); sh[i ? 'lineTo' : 'moveTo'](r * Math.cos(a), r * Math.sin(a)); }
  sh.holes.push(circle(.155));
  for (let i = 0; i < 6; i++) { const a = (i + .5) / 6 * TAU, h = new THREE.Path(); h.absarc(.285 * Math.cos(a), .285 * Math.sin(a), .042, 0, TAU, true); sh.holes.push(h); }
  c.add(solid(sh, .012, .004), LOOK.titanium, M().makeTranslation(0, 0, .042));
  for (let i = 0; i < 6; i++) {
    const a = i / 6 * TAU, at = M().makeTranslation(ORBIT * Math.cos(a), ORBIT * Math.sin(a), .05);
    c.add(face(.036, 0, .036, .010, 28), LOOK.brass, at); c.add(face(.036, .010, .021, .012, 28), LOOK.brass, at);
    c.add(new THREE.SphereGeometry(.021, 14, 8, 0, TAU, 0, Math.PI / 2).rotateX(Math.PI / 2), LOOK.ruby, at);
  }
  c.round(12, .345, rod(.011, .01), LOOK.blued, {z: .054, off: .5 + .0});
  return {still: still.mesh(mat.metal), sun: s.mesh(mat.metal), planet: p.mesh(mat.metal), carrier: c.mesh(mat.metal)};
}

// 05: the balance wheel and its hairspring
function balance(mat) {
  const w = new Bag(), h = new Bag();
  ring(w, LOOK.brass, .482, .53, -.016, .016, .005);
  for (let i = 0; i < 3; i++) w.add(box(.98, .026, .012), LOOK.brass, M().makeRotationZ(i / 3 * Math.PI));
  w.add(rod(.042, .03, 20), LOOK.brass); w.add(rod(.02, .038, 12), LOOK.blued);
  w.round(12, .548, new THREE.CylinderGeometry(.011, .011, .036, 8).rotateZ(Math.PI / 2), k => (k % 3 ? LOOK.blued : LOOK.polished));
  const p = [], n = [], idx = [], S = 11 * 44;                                    // eleven turns of flat blue ribbon
  for (let i = 0; i <= S; i++) { const a = i / 44 * TAU, r = .06 + .36 * i / S; for (const q of [-.0024, .0024]) { p.push((r + q) * Math.cos(a), (r + q) * Math.sin(a), -.012); n.push(0, 0, 1); } if (i < S) { const k = i * 2; idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); } }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3)); g.setAttribute('normal', new THREE.Float32BufferAttribute(n, 3)); g.setIndex(idx);
  h.add(g, LOOK.hair);
  return {wheel: w.mesh(mat.metal), spring: h.mesh(mat.metal)};
}

// 06: the housing and the three gimbal rings (the light inside is in light.js)
function gimbals(mat) {
  const b = new Bag();
  ring(b, LOOK.gunmetal, .30, .345, -.05, .05, .008);
  b.round(8, .3225, box(.016, .03, .006), {...LOOK.light, e: -2.2}, {z: .051, off: .5});
  const rings = [[.276, LOOK.titanium], [.238, LOOK.polished], [.201, LOOK.titanium]].map(([r, look]) => {
    const g = new Bag(); ring(g, {...look, b: 0}, r - .011, r + .008, -.010, .010, .003, 96);
    g.round(2, r + .010, new THREE.CylinderGeometry(.009, .009, .026, 10).rotateZ(Math.PI / 2), LOOK.amber);
    return g.mesh(mat.metal);
  });
  return {still: b.mesh(mat.metal), rings};
}

// 07: eighteen thin D-shaped coils, each leaning half a radian, so they wind round the plasma like a spring
export const PLASMA_R = .5;
function coils(mat) {
  const b = new Bag(), D = (r, flat) => { const s = new THREE.Shape(); s.moveTo(flat, -r); s.absarc(flat + r * .12, 0, r, -Math.PI / 2, Math.PI / 2, false); s.lineTo(flat, r); s.closePath(); return s; };
  const s = D(.100, -.082), inner = D(.084, -.066); s.holes.push(inner);
  const coil = solid(s, .014, .003, 9).rotateX(Math.PI / 2);                     // out along x, up along z
  const led = box(.016, .020, .016);
  for (let i = 0; i < 18; i++) {
    const at = M().makeRotationZ(i / 18 * TAU).multiply(M().makeTranslation(PLASMA_R + .012, 0, 0)).multiply(M().makeRotationX(.5));
    b.add(coil, i % 2 ? LOOK.copper : LOOK.brass, at);
    if (i % 2) b.add(led, {...LOOK.light, e: -10 - (i - 1) / 2}, at.clone().multiply(M().makeTranslation(.038, 0, 0)));
  }
  return {cage: b.mesh(mat.metal)};
}

// 08: the track and pins of the shutter (the blades are drawn by iris.js)
function irisTrack(mat) {
  const b = new Bag();
  ring(b, LOOK.gunmetal, .722, .78, -.022, .022, .006);
  b.round(9, .705, rod(.0085, .014), LOOK.brass, {z: .012, off: .35});
  return {still: b.mesh(mat.metal)};
}

// 09: the crown
function bezel(mat) {
  const b = new Bag(), top = .045, low = -.045;
  b.add(face(.982, top, .760, top, 192), LOOK.titanium);
  b.add(face(1.0, top - .018, .982, top, 192), LOOK.polished); b.add(face(.760, top, .742, top - .016, 192), LOOK.polished);
  b.add(face(.742, top - .016, .742, low, 160), LOOK.graphite); b.add(face(.742, low, 1.0, low, 160), LOOK.graphite);
  b.add(face(1.0, low, 1.0, top - .018, 192), LOOK.titanium);
  b.round(240, 1.0, box(.010, .0125, .046), LOOK.bare, {z: -.010});
  for (const r of [.772, .912, .948]) b.add(face(r + .0022, top + .0006, r, top + .0006, 160), LOOK.black);
  b.round(12, .930, rod(.026, .003, 20), LOOK.brass, {z: top + .001, off: .5}); bolts(b, 12, .930, top, {...LOOK.gunmetal, c: '#1d232b', r: .3}, {size: .0205, off: .5, h: .014});
  for (let i = 0; i < 4; i++) {                                                  // status ports; the one at the top right is amber
    const at = M().makeRotationZ((i + .5) * Math.PI / 2).multiply(M().makeTranslation(.855, 0, top));
    b.add(face(.0215, 0, .0215, .004, 24), LOOK.black, at); b.add(face(.0215, .004, .014, .004, 24), LOOK.black, at);
    b.add(rod(.0145, .006, 18), i ? LOOK.port : {...LOOK.amber, e: 3}, at);
  }
  return {still: b.mesh(mat.metal)};
}

export const build = mat => ({base: basePlate(mat), turbine: turbine(mat), stator: stator(mat), gears: gearbox(mat), balance: balance(mat),
  core: gimbals(mat), coil: coils(mat), iris: irisTrack(mat), bezel: bezel(mat)});

// The solid parts of the twelve layers, back to front. Sizes are the spec's, with its version 5 scales already in them.
import * as THREE from 'three';
import {ball, block, bolts, box, face, hex, loop, M, made, ring, rod, screw, turned} from './shapes.js';
import {Bag, LOOK, lamp, led} from './metal.js';
import {circle, gear, plate, ringGear, solid} from './gears.js';
import {CANT, CELL_R, CELLS, GROW, SWEEP} from './layers.js';

const TAU = Math.PI * 2, turn = a => M().makeRotationZ(a), move = (x, y, z) => M().makeTranslation(x, y, z);
const DARK = {...LOOK.gunmetal, c: '#1d232b', r: .3};

// 01: the puck he floats over. Only its light ring shows while he is whole.
function cradle(mat, full) {
  const b = new Bag();
  turned(b, i => (i === 2 || i === 4 ? LOOK.polished : LOOK.graphite), [[.02, -.075], [1.03, -.075], [1.10, -.045], [1.10, .010], [1.075, .032], [.985, .032], [.985, .012], [.02, .012]], 144);
  b.add(face(1.1015, -.030, 1.1015, -.008, 144), lamp(0)); b.add(face(1.066, .0325, 1.040, .0325, 144), lamp(0));
  for (let i = 0; i < 4; i++) {                                                 // pancake coils: twelve turns, a ferrite core, a chrome cap
    const at = move(.46 * Math.cos((i + .5) * TAU / 4), .46 * Math.sin((i + .5) * TAU / 4), .016), bumps = [];
    for (let t = 0; t < 12; t++) for (let k = 0; k < 4; k++) bumps.push([.066 + (t + k / 3.4) * .0115, .020 + .0085 * Math.sin(Math.PI * Math.min(1, k / 3))]);
    for (let k = 0; k < bumps.length - 1; k++) b.add(face(bumps[k + 1][0], bumps[k + 1][1], bumps[k][0], bumps[k][1], 40), LOOK.copper, at);
    b.add(face(.205, 0, .205, .020, 40), LOOK.copper, at); b.add(rod(.060, .05, 24), LOOK.graphite, at.clone().multiply(move(0, 0, .022))); b.add(screw(.036, .012, 20), LOOK.chrome, at.clone().multiply(move(0, 0, .052)));
  }
  b.add(block(.17, .17, .022, .004), LOOK.black, move(0, 0, .030));             // the driver chip and its 40 legs
  for (let s = 0; s < 4; s++) for (let k = 0; k < 10; k++) b.add(box(.018, .006, .006), LOOK.bare, turn(s * TAU / 4).multiply(move(.094, (k - 4.5) * .0155, .020)));
  b.round(3, .24, block(.034, .024, .016, .003), LOOK.black, {z: .024, off: .25});
  b.round(8, .945, screw(.018, .012), LOOK.chrome, {z: .020, off: .5}); b.round(4, .86, rod(.07, .03, 20), LOOK.graphite, {z: -.088, off: .5}); b.add(block(.12, .09, .05, .008), LOOK.gunmetal, move(0, -1.10, -.028));
  const out = {still: b.mesh(mat.metal)}; if (full) out.board = board(mat); return out;
}
// Its circuit board, painted once.
function board(mat) {
  const c = document.createElement('canvas'), S = 512; c.width = c.height = S; const x = c.getContext('2d'); x.fillStyle = '#0c3a2a'; x.fillRect(0, 0, S, S); x.translate(S / 2, S / 2);
  let seed = 11; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647; x.strokeStyle = '#c99a3c'; x.lineWidth = 1.6; x.fillStyle = '#d9ac4e';
  for (let i = 0; i < 96; i++) { let a = Math.round(rnd() * 72) / 72 * TAU, r = 48 + rnd() * 40; x.beginPath(); x.moveTo(Math.cos(a) * r, Math.sin(a) * r); for (let k = 0; k < 3; k++) { r = Math.min(248, r + 20 + rnd() * 56); x.lineTo(Math.cos(a) * r, Math.sin(a) * r); const b = a + (rnd() - .5) * .22; x.arc(0, 0, r, a, b, b < a); a = b; } x.stroke(); x.beginPath(); x.arc(Math.cos(a) * r, Math.sin(a) * r, 2.8, 0, TAU); x.fill(); }
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 4;
  const g = new THREE.CircleGeometry(.985, 96), n = g.attributes.position.count, col = new Float32Array(n * 3).fill(1), surf = new Float32Array(n * 4); for (let i = 0; i < n; i++) surf.set([.5, .2, 0, 0], i * 4);
  g.setAttribute('color', new THREE.BufferAttribute(col, 3)); g.setAttribute('surf', new THREE.BufferAttribute(surf, 4));
  const m = new THREE.Mesh(g, mat.patch(new THREE.MeshStandardMaterial({vertexColors: true, map: t}), {key: 'board'})); m.position.z = .0135; return m;
}

// 02: the back plate, its fins, vents and hub
function basePlate(mat) {
  const b = new Bag();
  b.add(plate(.94, .07, .045, .007, 24), LOOK.graphite);
  b.round(72, .775, box(.30, .011, .052), LOOK.gunmetal, {z: .046}); b.round(36, .43, box(.12, .022, .004), LOOK.black, {z: .031});
  for (const r of [.535, .57, .30]) b.add(face(r + .007, .0312, r, .0312), LOOK.black);
  ring(b, LOOK.gunmetal, .07, .235, .02, .075); bolts(b, 6, .17, .075, LOOK.bare, {size: .024, h: .02});
  b.add(face(.949, .018, .949, .030), LOOK.light); b.add(face(.949, .030, .938, .0315), LOOK.light);
  return {still: b.mesh(mat.metal)};
}

// 03: forty twisted blades between a hub and a shroud
function blade(r0, r1) {
  const R = 7, C = 3, p = [], idx = [];
  for (let i = 0; i <= R; i++) for (let j = 0; j <= C; j++) {
    const t = i / R, tw = .42 + t * .75, h = (.034 + t * .016) * (j / C * 2 - 1), bow = (1 - (j / C * 2 - 1) ** 2) * .008;
    p.push(r0 + (r1 - r0) * t, h * Math.cos(tw) - bow * Math.sin(tw), h * Math.sin(tw) + bow * Math.cos(tw));
    if (i < R && j < C) { const k = i * (C + 1) + j; idx.push(k, k + C + 1, k + 1, k + 1, k + C + 1, k + C + 2); }
  }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3)); g.setIndex(idx); g.computeVertexNormals();
  return g;
}
const about = (n, off = 0) => Array.from({length: n}, (_, i) => turn((i + off) / n * TAU));
function turbine(mat) {
  const b = new Bag(), wing = new Bag();
  ring(b, LOOK.titanium, .345, .42, -.04, .04); ring(b, LOOK.titanium, .872, .915, -.035, .035); bolts(b, 24, .383, .04, LOOK.polished, {size: .011, h: .012});
  b.round(20, .894, box(.014, .062, .004), {...LOOK.light, e: -1.9}, {z: .037});
  wing.add(blade(.415, .876), {c: '#aab4c0', r: .26, m: 1, b: 0});
  return {still: b.mesh(mat.metal), blades: wing.many(mat.blade, about(40))};
}

// 04: vanes leaning the other way
function stator(mat) {
  const b = new Bag(), v = new Bag();
  ring(b, LOOK.graphite, .40, .432, -.02, .02); ring(b, {...LOOK.graphite, c: '#2a323d'}, .90, .932, -.022, .022);
  v.add(box(.476, .046, .007), {...LOOK.graphite, c: '#2a333f'}, move(.666, 0, 0).multiply(M().makeRotationX(-.85)));
  return {still: b.mesh(mat.metal), vanes: v.many(mat.copies, about(28))};
}

// 05: sun, six planets and a ring gear that really mesh, and the carrier that holds the planets
export const TEETH = {sun: 24, planet: 12, ring: 48, module: .022}, ORBIT = TEETH.module * (TEETH.sun + TEETH.planet) / 2;
function gearbox(mat) {
  const {sun, planet, ring: rg, module: m} = TEETH, still = new Bag(), s = new Bag(), p = new Bag(), c = new Bag();
  still.add(ringGear(rg, m, .05, .112), LOOK.brass); s.add(gear(sun, m, .04, {hole: .34, windows: 6}), LOOK.titanium); p.add(gear(planet, m, .042, {hole: .3}), {...LOOK.gunmetal, c: '#5a6675'});
  const sh = new THREE.Shape(), N = 144;                                        // the carrier: a lobe over every planet, a jewel in each, holes between
  for (let i = 0; i <= N; i++) { const a = i / N * TAU, r = .404 + .052 * Math.cos(6 * a); sh[i ? 'lineTo' : 'moveTo'](r * Math.cos(a), r * Math.sin(a)); }
  sh.holes.push(circle(.155));
  for (let i = 0; i < 6; i++) { const a = (i + .5) / 6 * TAU, h = new THREE.Path(); h.absarc(.285 * Math.cos(a), .285 * Math.sin(a), .042, 0, TAU, true); sh.holes.push(h); }
  c.add(solid(sh, .012, .004), {...LOOK.gunmetal, r: .55}, move(0, 0, .042));
  for (let i = 0; i < 6; i++) {
    const a = i / 6 * TAU, at = move(ORBIT * Math.cos(a), ORBIT * Math.sin(a), .05);
    c.add(face(.036, 0, .036, .010, 28), LOOK.brass, at); c.add(face(.036, .010, .021, .012, 28), LOOK.brass, at);
    c.add(new THREE.SphereGeometry(.021, 14, 8, 0, TAU, 0, Math.PI / 2).rotateX(Math.PI / 2), LOOK.ruby, at);
  }
  c.round(12, .345, rod(.011, .01), LOOK.blued, {z: .054, off: .5});
  return {still: still.mesh(mat.metal), sun: s.mesh(mat.metal), planet: p.many(mat.copies, about(6)), carrier: c.mesh(mat.metal)};
}

// 06: the balance wheel and its hairspring
function balance(mat) {
  const w = new Bag(), h = new Bag();
  ring(w, LOOK.brass, .482, .53, -.016, .016, .005);
  for (let i = 0; i < 3; i++) w.add(box(.98, .026, .012), LOOK.brass, turn(i / 3 * Math.PI));
  w.add(rod(.042, .03, 20), LOOK.brass); w.add(rod(.02, .038, 12), LOOK.blued);
  w.round(12, .548, new THREE.CylinderGeometry(.011, .011, .036, 8).rotateZ(Math.PI / 2), k => (k % 3 ? LOOK.blued : LOOK.polished));
  const p = [], n = [], idx = [], S = 11 * 44;                                    // eleven turns of flat blue ribbon
  for (let i = 0; i <= S; i++) { const a = i / 44 * TAU, r = .06 + .36 * i / S; for (const q of [-.0024, .0024]) { p.push((r + q) * Math.cos(a), (r + q) * Math.sin(a), -.012); n.push(0, 0, 1); } if (i < S) { const k = i * 2; idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); } }
  h.add(made(p, n, idx), LOOK.hair);
  return {wheel: w.mesh(mat.metal), spring: h.mesh(mat.metal)};
}

// 07: the housing, three gimbal rings, and the carrier of the light collar (the lights themselves are in light.js)
function core(mat) {
  const b = new Bag(), up = .12;                                                // the collar stands level with the lens, in front of the core
  ring(b, LOOK.gunmetal, .30, .345, -.05, .05, .008); b.round(8, .3225, box(.016, .03, .006), {...LOOK.light, e: -2.2}, {z: .051, off: .5});
  ring(b, LOOK.gunmetal, .305, .432, up - .050, up - .004, .004); ring(b, LOOK.steel, .303, .3165, up - .004, up + .038, .004); ring(b, LOOK.steel, .4105, .434, up - .004, up + .030, .005);
  b.round(24, .4225, screw(.0068, .007, 8), LOOK.chrome, {z: up + .033, off: .5});
  b.round(24, .363, box(.094, .0075, .034), DARK, {z: up + .012, off: 0});       // ribs between the segments
  const rings = [[.276, LOOK.titanium], [.238, LOOK.polished], [.201, LOOK.titanium]].map(([r, look]) => {
    const g = new Bag(); ring(g, {...look, b: 0}, r - .011, r + .008, -.010, .010, .003, 96); g.round(2, r + .010, new THREE.CylinderGeometry(.009, .009, .026, 10).rotateZ(Math.PI / 2), LOOK.amber); return g.mesh(mat.metal);
  });
  return {still: b.mesh(mat.metal), rings};
}

// 08: what holds the lens: separators stepping down towards the middle, a retainer with 24 holes, five spokes on chrome balls
export const LENS = [[.062, .100, -.034], [.110, .150, -.020], [.160, .200, -.006], [.210, .246, .008]];      // inner and outer radius and depth of the four light rings
function lens(mat, full) {
  const b = new Bag(), s = new THREE.Shape(); s.absarc(0, 0, .300, 0, TAU, false); s.holes.push(circle(.250, 96));
  for (let i = 0; i < 24; i++) { const a = (i + .5) / 24 * TAU, h = new THREE.Path(); for (let k = 0; k < 12; k++) { const b = k / 12 * TAU; h[k ? 'lineTo' : 'moveTo'](.276 * Math.cos(a) + .0085 * Math.cos(b), .276 * Math.sin(a) + .0085 * Math.sin(b)); } h.closePath(); s.holes.push(h); }
  b.add(solid(s, .016, .004, full ? 96 : 48), LOOK.steel, move(0, 0, .018)); b.add(face(.296, -.004, .254, -.004, 96), {...LOOK.light, e: -.8});      // light behind the holes
  for (const [, ro, z] of LENS) ring(b, LOOK.gunmetal, ro, ro + .0095, z - .016, z + .012, .003, 96);
  ring(b, LOOK.steel, .044, .0605, -.050, -.026, .004, 64);
  b.round(5, .155, block(.196, .0095, .010, .0025), LOOK.polished, {z: .020}); b.round(5, .262, ball(.0125, 14, 10), LOOK.chrome, {z: .032}); b.round(5, .054, ball(.0075, 10, 8), LOOK.chrome, {z: .020});
  return {still: b.mesh(mat.metal)};
}

// 09: one cell, made once and placed eighteen times. Its wire runs round x; y points outwards and z at the eye.
export const CELL = {glass: [.066, .122, .106], at: (i, tilt = 0) => turn(Math.PI / 2 - i / CELLS * TAU).multiply(move(CELL_R, 0, 0)).multiply(turn(SWEEP)).multiply(M().makeRotationX(CANT + tilt)).multiply(turn(Math.PI / 2)).multiply(M().makeScale(GROW, GROW, GROW))};
function cells(mat, full) {
  const c = new Bag(), f = new Bag(), wire = loop(.128, .112, .016, .0024, full ? 5 : 4, full ? 2 : 1), band = loop(.137, .121, .018, .0026, full ? 5 : 4, full ? 2 : 1);
  for (const s of [-1, 1]) {
    c.add(block(.030, .120, .104, .004), LOOK.graphite, move(s * .0530, 0, 0));
    for (let k = 0; k < 8; k++) c.add(wire, LOOK.wire, move(s * (.0395 + k * .0040), 0, 0));
    for (let k = 0; k < 5; k++) c.add(band, LOOK.band, move(s * (.0455 + k * .0042), 0, 0));
    for (const x of [.0352, .0706]) c.add(block(.0042, .146, .130, .0012), LOOK.flange, move(s * x, 0, 0));
    c.add(block(.0062, .138, .122, .0018), {...LOOK.gunmetal, r: .5}, move(s * .0738, 0, 0));
    for (const y of [-.05, .05]) for (const z of [-.043, .043]) c.add(new THREE.CylinderGeometry(.0062, .0062, .006, 8).rotateZ(Math.PI / 2), LOOK.chrome, move(s * .0782, y, z));
    c.add(rod(.0042, .030, 8), LOOK.brass, move(s * .060, .060, .068)); c.add(new THREE.CylinderGeometry(.0024, .0024, .036, 6), LOOK.brass, move(s * .060, .078, .080));
    c.add(block(.050, .009, .006, .0018), LOOK.steel, move(0, s * .046, .0555));   // two clips hold the glass
  }
  // the frame, front and back: an outer ring with balls and lights, an inner one whose slots are lit from behind, and spokes swept like the cells
  for (const s of [-1, 1]) {
    const z = s * .112, lay = s > 0 ? [.0, .016] : [-.016, .0];
    ring(f, LOOK.gunmetal, .783, .832, z + lay[0], z + lay[1], .005, 144);
    const sh = new THREE.Shape(); sh.absarc(0, 0, .556, 0, TAU, false); sh.holes.push(circle(.486, 120));
    if (s > 0) for (let i = 0; i < 36; i++) {
      const a = i / 36 * TAU, h = new THREE.Path(), r = .523;                     // a round-ended slot lying along the ring
      for (let k = 0; k < 14; k++) { const b = k % 7 / 6 * Math.PI + (k < 7 ? 0 : Math.PI), q = r + Math.cos(b) * .0095, w = a + ((k < 7 ? 1 : -1) * .0175 + Math.sin(b) * .0095) / r; h[k ? 'lineTo' : 'moveTo'](q * Math.cos(w), q * Math.sin(w)); }
      h.closePath(); sh.holes.push(h);
    }
    f.add(solid(sh, .010, .003, full ? 48 : 30), LOOK.steel, move(0, 0, z + s * .008));
    if (s > 0) f.add(face(.550, z - .004, .492, z - .004, 120), {...LOOK.light, e: -1.15});
    f.round(CELLS, 0, block(.300, .020, .011, .003), LOOK.titanium, {off: .5, lay: move(.672, 0, z + s * .021).multiply(turn(SWEEP))});
    if (s > 0) for (const x of [-.134, 0, .134]) f.round(CELLS, 0, ball(.0088, 12, 8), LOOK.chrome, {off: .5, lay: move(.672, 0, z + .027).multiply(turn(SWEEP)).multiply(move(x, 0, 0))});
  }
  f.round(CELLS, .808, ball(.0112, 12, 8), LOOK.chrome, {z: .131}); f.round(CELLS, .808, block(.020, .030, .010, .002), k => led(k), {z: .131, off: .5});
  f.round(36, .4945, screw(.0052, .006, 8), LOOK.chrome, {z: .127, off: .5});
  f.round(9, .8215, rod(.0075, .22, 8), LOOK.steel, {off: .25});                  // pillars between the two frames
  return {still: f.mesh(mat.metal), cage: c.many(mat.copies, Array.from({length: CELLS}, (_, i) => CELL.at(i)))};
}

// 10: the track and pins of the shutter (the blades are drawn by iris.js)
export const IRIS = .43;
function irisTrack(mat) {
  const b = new Bag(); ring(b, LOOK.gunmetal, .716 * IRIS, .752 * IRIS, -.008, .010, .003); b.round(9, .734 * IRIS, screw(.0048, .007, 10), LOOK.brass, {z: .012, off: .35});
  return {still: b.mesh(mat.metal)};
}

// 11: the engraved crown, twelve armour plates with light between them, and six clamps
export const ARMS = Array.from({length: 6}, (_, i) => (i + .25) / 6 * TAU);         // half a plate away from every slit
export const HINGE = [.985, .120];                                                  // where an arm turns: radius and height
function bezel(mat, full) {
  const b = new Bag(), top = .045, low = -.045, p = new Bag(), a = new Bag(), seg = full ? 192 : 128;
  b.add(face(1.018, top, .850, top, seg), LOOK.titanium); b.add(face(.850, top, .832, top - .016, seg), LOOK.polished); b.add(face(1.028, top - .010, 1.018, top, seg), LOOK.polished);
  b.add(face(.832, top - .016, .832, low, seg), LOOK.gunmetal); b.add(face(.832, low, 1.028, low, seg), LOOK.graphite); b.add(face(1.028, low, 1.028, top - .010, seg), LOOK.gunmetal);
  ring(b, LOOK.graphite, 1.020, 1.092, low - .030, low + .016, .006, seg);          // the belt the plates are bolted to
  for (const r of [.866, 1.004]) b.add(face(r + .0026, top + .0006, r, top + .0006, seg), LOOK.black);
  b.round(12, 1.060, block(.092, .020, .100, .003), lamp(1), {z: .012});            // a slit of light in each gap, right round the edge
  b.round(12, 1.100, block(.026, .030, .060, .004), DARK, {z: -.022});
  for (let i = 0; i < 4; i++) {                                                     // status ports; the one at the top right is amber
    const at = turn((i * 3 + 1) / 12 * TAU).multiply(move(.975, 0, top));
    b.add(face(.0215, 0, .0215, .005, 24), DARK, at); b.add(face(.0215, .005, .0145, .005, 24), LOOK.steel, at); b.add(screw(.0145, .008, 18), i ? lamp(3) : {...LOOK.amber, e: 3}, at.clone().multiply(move(0, 0, .003)));
  }
  for (const t of ARMS) {                                                           // posts of the clamps, and their feet
    const at = turn(t); b.add(block(.070, .084, .094, .006), DARK, at.clone().multiply(move(HINGE[0] + .004, 0, .076)));
    for (const s of [-1, 1]) { b.add(block(.046, .012, .060, .003), LOOK.steel, at.clone().multiply(move(HINGE[0], s * .0405, .118))); b.add(new THREE.CylinderGeometry(.013, .013, .008, 14), LOOK.chrome, at.clone().multiply(move(HINGE[0], s * .049, HINGE[1] + .008))); }
    b.add(hex(.016, .012), LOOK.bare, at.clone().multiply(move(1.010, 0, .128)));
  }
  // one plate, lying along the x axis
  const half = Math.PI / 12 - .0165, sect = [[1.030, -.040], [1.118, -.040], [1.124, -.032], [1.124, .030], [1.108, .052], [1.040, .052], [1.030, .042]];
  turned(p, i => (i === 3 || i === 5 ? LOOK.polished : {...LOOK.titanium, b: .10}), sect, full ? 16 : 10, -half, half);
  for (let k = -9; k <= 9; k++) p.add(box(.0075, .0135, .050), LOOK.bare, turn(k / 9.6 * half).multiply(move(1.1245, 0, -.002)));       // knurling
  for (const s of [-1, 1]) { p.add(rod(.0165, .004, 18), LOOK.brass, turn(s * half * .62).multiply(move(1.074, 0, .0535))); p.add(hex(.0125, .012), LOOK.chrome, turn(s * half * .62).multiply(move(1.074, 0, .060))); }
  p.add(face(1.0765, .0527, 1.0725, .0527, 12, -half * .42, half * .42), LOOK.black);
  // one arm, lying inwards from its hinge
  a.add(block(.236, .060, .022, .006), LOOK.titanium, move(-.108, 0, .030)); a.add(block(.150, .022, .006, .002), DARK, move(-.092, 0, .042)); a.add(block(.030, .050, .026, .004), LOOK.steel, move(-.212, 0, .012));
  for (const x of [-.030, -.178]) a.add(hex(.0125, .012), LOOK.chrome, move(x, 0, .047)); a.add(block(.012, .040, .012, .002), lamp(2), move(-.2275, 0, .026));
  const out = {still: b.mesh(mat.metal), plates: p.many(mat.copies, about(12, .5)), arms: a.many(mat.copies, ARMS.map(arm(0)))}, dark = new THREE.Color(.34, .39, .47), light = new THREE.Color(1, 1, 1);
  for (let i = 0; i < 12; i++) out.plates.setColorAt(i, i % 2 ? dark : light);
  return out;
}
// Where the arm at angle t is when its hinge stands open by `up` radians.
export const arm = up => t => turn(t).multiply(move(HINGE[0], 0, HINGE[1])).multiply(M().makeRotationY(up));
// Where plate i is when it stands out by `out` and forward by `on`.
export const platePlace = (i, out, on, into) => { const a = (i + .5) / 12 * TAU; return into.makeRotationZ(a).setPosition(Math.cos(a) * out, Math.sin(a) * out, on); };

export const build = (mat, full) => ({cradle: cradle(mat, full), base: basePlate(mat), turbine: turbine(mat), stator: stator(mat), gears: gearbox(mat), balance: balance(mat),
  core: core(mat), lens: lens(mat, full), cells: cells(mat, full), iris: irisTrack(mat), bezel: bezel(mat, full)});


// Gears drawn in code: a tooth outline, extruded with a small bevel. Counts and
// sizes are numbers, so every gear of a size shares one shape.
import * as THREE from 'three';

const TAU = Math.PI * 2;

// One side of the outline. `up`: +1 for teeth pointing out, -1 for a ring gear's teeth pointing in.
function teeth(path, z, module, up) {
  const r = module * z / 2, tip = r + up * module * .95, root = r - up * module * 1.15, p = TAU / z;
  const at = (rad, a) => [rad * Math.cos(a), rad * Math.sin(a)];
  for (let i = 0; i < z; i++) {
    const a = i * p;                                        // a tooth is centred on angle 0
    const pts = [at(root, a - p * .31), at(r, a - p * .245), at(tip, a - p * .125), at(tip, a + p * .125), at(r, a + p * .245), at(root, a + p * .31)];
    pts.forEach((q, k) => (i || k ? path.lineTo(...q) : path.moveTo(...q)));
  }
  path.closePath();
}
export const circle = (r, n = 64) => { const p = new THREE.Path(); p.absarc(0, 0, r, 0, TAU, true); return p; };
export const solid = (shape, depth, bevel, curve = 12) => {
  const g = new THREE.ExtrudeGeometry(shape, {depth, bevelEnabled: bevel > 0, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 1, curveSegments: curve});
  g.translate(0, 0, -depth / 2);
  // The bevel leaves a few slivers with no area, and so no normal. One such pixel is "not a number",
  // and the bloom would spread it over the whole picture.
  const n = g.attributes.normal;
  for (let i = 0; i < n.count; i++) if (!(n.getX(i) ** 2 + n.getY(i) ** 2 + n.getZ(i) ** 2 > .5)) n.setXYZ(i, 0, 0, 1);
  return g;
};

// z teeth of `module`, a hole, and lightening holes so it reads as a machined part.
export function gear(z, module, depth, {hole = .3, windows = 0} = {}) {
  const s = new THREE.Shape(); teeth(s, z, module, 1);
  const r = module * z / 2;
  s.holes.push(circle(r * hole));
  for (let i = 0; i < windows; i++) {
    const a0 = (i + .16) / windows * TAU, a1 = (i + .84) / windows * TAU, ri = r * (hole + .13), ro = r - module * 2.6, w = new THREE.Path();
    w.absarc(0, 0, ro, a0, a1, false); w.absarc(0, 0, ri, a1, a0, true); w.closePath(); s.holes.push(w);
  }
  return solid(s, depth, module * .14, 24);
}

// A ring with its teeth on the inside.
export function ringGear(z, module, depth, rim) {
  const s = new THREE.Shape(); s.absarc(0, 0, module * z / 2 + rim, 0, TAU, false);
  const inner = new THREE.Path(); teeth(inner, z, module, -1);
  s.holes.push(inner);
  return solid(s, depth, module * .12, 96);
}

export function plate(ro, ri, depth, bevel = .012, notches = 0) {
  const s = new THREE.Shape();
  if (notches) {
    for (let i = 0; i < notches; i++) {
      const a = i / notches * TAU, w = TAU / notches;
      s.absarc(0, 0, ro, a, a + w * .72, false); s.absarc(0, 0, ro * .955, a + w * .76, a + w * .96, false);
    }
    s.closePath();
  } else s.absarc(0, 0, ro, 0, TAU, false);
  s.holes.push(circle(ri));
  return solid(s, depth, bevel, notches ? Math.ceil(180 / notches) : 96);
}

// Teeth have to fall into gaps, not only turn at the right speed. A planetary set: the sun at
// `a`, planets on fixed axles, the ring outside. Tooth counts with (sun + ring) / planets whole
// let every planet mesh at once.
export const planetAngle = (zs, zp, at, a) => at + Math.PI + (zs * (at - a) - Math.PI) / zp;
export const ringAngle = (zs, zp, zr, a) => -(zp * (0 - planetAngle(zs, zp, 0, a)) + Math.PI) / zr;

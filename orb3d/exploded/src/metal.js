// Every solid part of a layer goes into one buffer and is drawn in one call. What a part is made of
// travels with its corners: its colour, and (roughness, metalness, brushing, light).
// light > 0 glows in its own colour, light < 0 in JARVIS's colour, and -10-n is LED number n of the chase.
import * as THREE from 'three';

export const LOOK = {
  graphite: {c: '#1b2129', r: .48, m: .85, b: .10}, gunmetal: {c: '#434d5a', r: .38, m: .92, b: .12}, titanium: {c: '#bcc7d4', r: .40, m: 1, b: .11},
  bare: {c: '#c6cfd9', r: .30, m: 1, b: 0}, polished: {c: '#e8eef4', r: .12, m: 1, b: 0}, black: {c: '#0b0e12', r: .55, m: .25, b: 0},
  brass: {c: '#dba64a', r: .27, m: 1, b: .12}, copper: {c: '#c8693a', r: .25, m: 1, b: 0}, blued: {c: '#2b55ff', r: .22, m: 1, b: 0},
  ruby: {c: '#d3122b', r: .08, m: .1, b: 0, e: .55}, hair: {c: '#3a63ff', r: .3, m: .9, b: 0, e: .22}, amber: {c: '#ffb547', r: .4, m: 0, b: 0, e: 2.4},
  light: {c: '#000000', r: .5, m: 0, b: 0, e: -1.5}, port: {c: '#000000', r: .5, m: 0, b: 0, e: -2.6},
};

// Cut-out shapes arrive as loose triangles. Corners that are the same point facing the same way become one,
// which is about a quarter of the memory.
function welded(geo) {
  if (geo.index) return geo;
  const p = geo.attributes.position.array, n = geo.attributes.normal.array, N = p.length / 3, idx = new Uint32Array(N), keep = new Uint32Array(N), seen = new Map(), next = new Int32Array(N);
  const same = (a, b) => { for (let k = 0; k < 3; k++) if (Math.abs(p[a * 3 + k] - p[b * 3 + k]) > 1e-5 || Math.abs(n[a * 3 + k] - n[b * 3 + k]) > .02) return false; return true; };
  let count = 0;
  for (let v = 0; v < N; v++) {
    const h = (Math.round(p[v * 3] * 5e4) * 73856093 ^ Math.round(p[v * 3 + 1] * 5e4) * 19349663 ^ Math.round(p[v * 3 + 2] * 5e4) * 83492791) | 0;
    let m = seen.has(h) ? seen.get(h) : -1; const head = m;
    while (m >= 0 && !same(keep[m], v)) m = next[m];
    if (m < 0) { m = count++; keep[m] = v; next[m] = head; seen.set(h, m); }
    idx[v] = m;
  }
  const g = new THREE.BufferGeometry(), np = new Float32Array(count * 3), nn = new Float32Array(count * 3);
  for (let m = 0; m < count; m++) for (let k = 0; k < 3; k++) { np[m * 3 + k] = p[keep[m] * 3 + k]; nn[m * 3 + k] = n[keep[m] * 3 + k]; }
  g.setAttribute('position', new THREE.BufferAttribute(np, 3)); g.setAttribute('normal', new THREE.BufferAttribute(nn, 3)); g.setIndex(new THREE.BufferAttribute(idx, 1));
  return g;
}

export class Bag {
  constructor() { this.list = []; this.known = new Map(); }
  add(geo, look, at = null) {
    if (!this.known.has(geo)) this.known.set(geo, welded(geo));
    this.list.push([this.known.get(geo), look, at]);
    return this;
  }
  // n copies round a circle. `lay` turns the part in its own place first (a Matrix4).
  round(n, r, geo, look, {z = 0, off = 0, lay = null} = {}) {
    for (let k = 0; k < n; k++) {
      const a = (k + off) / n * Math.PI * 2, m = new THREE.Matrix4().makeRotationZ(a).multiply(new THREE.Matrix4().makeTranslation(r, 0, z));
      if (lay) m.multiply(lay);
      this.add(geo, typeof look === 'function' ? look(k) : look, m);
    }
    return this;
  }
  mesh(mat) {
    let V = 0, I = 0; for (const [g] of this.list) { V += g.attributes.position.count; I += g.index.count; }
    const pos = new Float32Array(V * 3), nor = new Int8Array(V * 4), col = new Uint16Array(V * 4), surf = new Float32Array(V * 4), idx = V > 65535 ? new Uint32Array(I) : new Uint16Array(I);
    const N = new THREE.Matrix3(), v = new THREE.Vector3(), c = new THREE.Color(); let o = 0, q = 0;
    for (const [g, look, at] of this.list) {
      const p = g.attributes.position, n = g.attributes.normal; c.set(look.c); if (at) N.getNormalMatrix(at);
      for (const k of g.index.array) idx[q++] = k + o;
      for (let k = 0; k < p.count; k++, o++) {
        v.fromBufferAttribute(p, k); if (at) v.applyMatrix4(at); v.toArray(pos, o * 3);
        v.fromBufferAttribute(n, k); if (at) v.applyMatrix3(N); v.normalize(); nor[o * 4] = v.x * 127; nor[o * 4 + 1] = v.y * 127; nor[o * 4 + 2] = v.z * 127;
        col[o * 4] = Math.min(1, c.r) * 65535; col[o * 4 + 1] = Math.min(1, c.g) * 65535; col[o * 4 + 2] = Math.min(1, c.b) * 65535; col[o * 4 + 3] = 65535;
        surf[o * 4] = look.r; surf[o * 4 + 1] = look.m; surf[o * 4 + 2] = look.b || 0; surf[o * 4 + 3] = look.e || 0;
      }
    }
    const out = new THREE.BufferGeometry(), put = (name, a, size, unit) => out.setAttribute(name, new THREE.BufferAttribute(a, size, unit));
    put('position', pos, 3); put('normal', nor, 4, true); put('color', col, 4, true); put('surf', surf, 4); out.setIndex(new THREE.BufferAttribute(idx, 1));
    this.list = this.known = null;
    return new THREE.Mesh(out, mat);
  }
}

// Lathe marks: a strip of random greys read by distance from the axis. It has smaller copies of itself,
// so the lines blur away with distance instead of shimmering.
function brushed() {
  const n = 1024, d = new Uint8Array(n);
  let a = 128, seed = 7; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  for (let i = 0; i < n; i++) { a += (rnd() * 255 - a) * .55; d[i] = a; }
  const t = new THREE.DataTexture(d, n, 1, THREE.RedFormat);
  t.wrapS = THREE.RepeatWrapping; t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter; t.needsUpdate = true;
  return t;
}

export function metals() {
  const u = {uGlow: {value: new THREE.Color()}, uChase: {value: 0}, uBrush: {value: brushed()}};
  const patch = (mat, extra) => {
    mat.onBeforeCompile = s => {
      Object.assign(s.uniforms, u, extra?.uniforms);
      s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nattribute vec4 surf; varying vec4 vSurf; varying vec2 vAt;')
        .replace('#include <begin_vertex>', '#include <begin_vertex>\nvSurf = surf; vAt = position.xy;');
      s.fragmentShader = s.fragmentShader
        .replace('#include <common>', `#include <common>\nuniform vec3 uGlow; uniform float uChase; uniform sampler2D uBrush; varying vec4 vSurf; varying vec2 vAt;\n${extra?.head || ''}`)
        .replace('#include <color_fragment>', `#include <color_fragment>\nfloat lines = vSurf.z > 0. ? texture2D(uBrush, vec2(length(vAt) * 3.7, .5)).r - .5 : 0.; diffuseColor.rgb *= 1. + lines * vSurf.z;\n${extra?.colour || ''}`)
        .replace('#include <roughnessmap_fragment>', 'float roughnessFactor = clamp(vSurf.x + lines * vSurf.z * .7, .05, 1.);')
        .replace('#include <metalnessmap_fragment>', 'float metalnessFactor = vSurf.y;')
        .replace('#include <normal_fragment_maps>', `#include <normal_fragment_maps>\n${extra?.normal || ''}`)
        .replace('#include <emissivemap_fragment>', `
          if (vSurf.w > 0.) totalEmissiveRadiance += vColor.rgb * vSurf.w;
          else if (vSurf.w > -9.) totalEmissiveRadiance += uGlow * -vSurf.w;
          else { float c = .5 + .5 * cos((-vSurf.w - 10.) / 9. * 6.28318 - uChase); totalEmissiveRadiance += uGlow * (.35 + 2.6 * c * c * c); }`);
    };
    mat.customProgramCacheKey = () => extra?.key || 'metal';
    return mat;
  };
  return {
    uniforms: u, patch,
    metal: patch(new THREE.MeshStandardMaterial({vertexColors: true})),
    copies: patch(new THREE.MeshStandardMaterial({vertexColors: true})),     // for instanced parts: one material used both ways is set up again every frame
    // Only the turbine blades: titanium that has been hot, blue running to gold.
    blade: patch(new THREE.MeshPhysicalMaterial({vertexColors: true, side: THREE.DoubleSide, iridescence: .7, iridescenceIOR: 1.6, iridescenceThicknessMinimum: 190, iridescenceThicknessMaximum: 430}), {key: 'blade'}),
  };
}

// The room the metal reflects: a few glowing panels, photographed once when the page opens.
export function studio(renderer) {
  const room = new THREE.Scene(), black = new THREE.Mesh(new THREE.SphereGeometry(12, 16, 12), new THREE.MeshBasicMaterial({color: '#05080c', side: THREE.BackSide}));
  room.add(black);
  const panel = (w, h, colour, power, x, y, z) => {
    const p = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({color: new THREE.Color(colour).multiplyScalar(power), side: THREE.DoubleSide}));
    p.position.set(x, y, z); p.lookAt(0, 0, 0); room.add(p);
  };
  panel(5, 4, '#ffeedd', 8, -5, 5.5, 4.5);            // warm key, top left
  panel(3, 5, '#bcd8ff', 2.6, 7, 1, 3);           // cool fill, right
  panel(.5, 8, '#38e8ff', 9, -6.5, 0, -4);        // cyan strip behind
  panel(.5, 8, '#ffffff', 8, 5, 1, -6);           // white strip behind
  panel(8, 8, '#0d5f66', .8, 0, -7, 0);           // teal bounce from the floor
  panel(5, 1.2, '#8f7bff', 6, 1.5, 7, -2);        // violet kicker above
  const pm = new THREE.PMREMGenerator(renderer), env = pm.fromScene(room, .03, .1, 40, {size: 128}).texture;
  pm.dispose(); room.traverse(o => { o.geometry?.dispose(); o.material?.dispose(); });
  return env;
}

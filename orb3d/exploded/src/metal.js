// Every solid part of a layer goes into one buffer and is drawn in one call. What a part is made of
// travels with its corners: its colour, and (roughness, metalness, brushing, light).
// light > 0 glows in its own colour, light < 0 in JARVIS's colour, -10 - n/2 is LED number n of the chase,
// w marks the cells' windings, so they can be shown in copper instead;
// and -20 - n is lamp n (0 cradle ring, 1 slits in the armour, 2 clamp tips, 3 status ports), each with its own switch.
import * as THREE from 'three';

export const LOOK = {
  graphite: {c: '#1b2129', r: .48, m: .85, b: .10}, gunmetal: {c: '#434d5a', r: .36, m: .95, b: .12}, titanium: {c: '#a6adb5', r: .33, m: 1, b: .15},
  steel: {c: '#9aa4ae', r: .30, m: 1, b: .16}, bare: {c: '#c6cfd9', r: .28, m: 1, b: 0}, polished: {c: '#e8eef4', r: .12, m: 1, b: 0}, chrome: {c: '#f2f6fa', r: .06, m: 1, b: 0},
  black: {c: '#0b0e12', r: .55, m: .25, b: 0}, flange: {c: '#252c35', r: .34, m: .8, b: 0},
  wire: {c: '#4c84c4', r: .26, m: 1, b: 0, w: 1}, band: {c: '#2ba3ab', r: .22, m: 1, b: 0, w: 2},
  brass: {c: '#dba64a', r: .27, m: 1, b: .12, w: 3}, copper: {c: '#c8693a', r: .25, m: 1, b: 0}, blued: {c: '#2b55ff', r: .22, m: 1, b: 0},
  ruby: {c: '#d3122b', r: .08, m: .1, b: 0, e: .55}, hair: {c: '#3a63ff', r: .3, m: .9, b: 0, e: .22}, amber: {c: '#ffb547', r: .4, m: 0, b: 0, e: 2.4},
  light: {c: '#000000', r: .5, m: 0, b: 0, e: -1.5},
};
export const lamp = n => ({c: '#000000', r: .5, m: 0, b: 0, e: -20 - n}), led = n => ({c: '#000000', r: .5, m: 0, b: 0, e: -10 - n / 2});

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
  geometry() {
    let V = 0, I = 0; for (const [g] of this.list) { V += g.attributes.position.count; I += g.index.count; }
    const pos = new Float32Array(V * 3), nor = new Int8Array(V * 4), col = new Uint16Array(V * 4), surf = new Float32Array(V * 4), idx = V > 65535 ? new Uint32Array(I) : new Uint16Array(I);
    const N = new THREE.Matrix3(), v = new THREE.Vector3(), c = new THREE.Color(); let o = 0, q = 0;
    for (const [g, look, at] of this.list) {
      const p = g.attributes.position, n = g.attributes.normal; c.set(look.c); if (at) N.getNormalMatrix(at);
      for (const k of g.index.array) idx[q++] = k + o;
      for (let k = 0; k < p.count; k++, o++) {
        v.fromBufferAttribute(p, k); if (at) v.applyMatrix4(at); v.toArray(pos, o * 3);
        v.fromBufferAttribute(n, k); if (at) v.applyMatrix3(N); v.normalize(); nor[o * 4] = v.x * 127; nor[o * 4 + 1] = v.y * 127; nor[o * 4 + 2] = v.z * 127;
        col[o * 4] = Math.min(1, c.r) * 65535; col[o * 4 + 1] = Math.min(1, c.g) * 65535; col[o * 4 + 2] = Math.min(1, c.b) * 65535; col[o * 4 + 3] = look.w ? look.w * 16384 : 65535;
        surf[o * 4] = look.r; surf[o * 4 + 1] = look.m; surf[o * 4 + 2] = look.b || 0; surf[o * 4 + 3] = look.e || 0;
      }
    }
    const out = new THREE.BufferGeometry(), put = (name, a, size, unit) => out.setAttribute(name, new THREE.BufferAttribute(a, size, unit));
    put('position', pos, 3); put('normal', nor, 4, true); put('color', col, 4, true); put('surf', surf, 4); out.setIndex(new THREE.BufferAttribute(idx, 1)); out.computeBoundingSphere(); once(out);
    this.list = this.known = null;
    return out;
  }
  mesh(mat) { return solidly(new THREE.Mesh(this.geometry(), mat)); }
  // The same part many times over costs its corners once. `at`: where each one stands.
  many(mat, at) {
    const m = solidly(new THREE.InstancedMesh(this.geometry(), mat, at.length)); m.frustumCulled = false;
    at.forEach((x, i) => m.setMatrixAt(i, x)); return m;
  }
}
// The graphics chip has its own copy once a shape has been drawn, so the page lets go of its one.
function once(g) { for (const a of [...Object.values(g.attributes), g.index]) a.onUpload(function () { this.array = null; }); }
const solidly = m => { m.castShadow = m.receiveShadow = true; return m; };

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

// What makes it look deep. Real metal round a light source is lit by that light, goes dark down in the gaps,
// and, when it has been turned on a lathe, shows a bright fan that swings round as it tilts. All three are
// worked out here from where a point is in the reactor, with no lamps and no extra passes.
const DEPTH = `
  uniform vec4 uZ, uFall; uniform vec3 uEye, uKey, uFill, uWave; uniform float uShut, uRich, uLev[18], uCage;
  varying vec3 vR, vRn;
  vec2 spill(float R, float z, vec3 N, vec3 bounce, float gloss) {               // the light of a glowing ring, from its nearest point
    float r = length(vR.xy); vec3 L = vec3(r > 1e-3 ? vR.xy / r * R : vec2(0.), z) - vR; float q = dot(L, L) + .0012; L *= inversesqrt(q);
    return vec2(max(dot(N, L) * .92 + .08, 0.) / (q * 42. + 1.), pow(max(dot(bounce, L), 0.), gloss) / (q * 9. + 1.));
  }
  vec3 deep(vec3 lit, vec3 base, float rough, float brush, float lines, vec3 N) {
    float r = length(vR.xy), hole = mix(1., mix(.05, 1., smoothstep(-.34, .06, vR.z + max(0., r - .98) * 1.7)), uShut);
    lit *= hole; if (uRich < .5) return lit;
    vec3 V = normalize(uEye - vR), bounce = reflect(-V, N); float gloss = mix(70., 5., rough);
    float turn = fract((1.5707963 - atan(vR.y, vR.x) + uCage) / 6.2831853) * 18.; int i = int(turn); float near = mix(uLev[i % 18], uLev[(i + 1) % 18], fract(turn));
    vec2 s = spill(0., uZ.x, N, bounce, gloss) * vec2(1.5, 1.) * uFall.x + spill(.365, uZ.y, N, bounce, gloss) * uFall.y
           + spill(.66, uZ.z, N, bounce, gloss) * uFall.z * near * 1.9 + spill(1.03, uZ.w, N, bounce, gloss) * uFall.w;
    lit += uGlow * (s.x * (.30 + .70 * hole) * (base * .62 + .012) + s.y * (1. - rough) * .85 * (base * .5 + .5));
    if (brush > 0. && r > .04) {                                                  // lathe marks run round the axis, so they shine where half-way light crosses them
      vec3 T = vec3(-vR.y, vR.x, 0.) / r;
      float a = dot(T, normalize(uKey + V)), b = dot(T, normalize(uFill + V));
      lit += base * hole * (.55 + lines * 1.6) * smoothstep(0., .16, brush) * (vec3(1., .95, .88) * pow(max(1. - a * a, 0.), 150.) * .85 * max(dot(N, uKey), 0.) + vec3(.62, .80, 1.) * pow(max(1. - b * b, 0.), 90.) * .42 * max(dot(N, uFill), 0.));
    }
    float w = r - uWave.x; lit += uGlow * exp(-w * w * uWave.z) * uWave.y * (.25 + .75 * max(N.z, 0.)) * (base + .12);      // a ring of light running outwards
    return lit;
  }`;

export function metals() {
  const u = {uGlow: {value: new THREE.Color()}, uChase: {value: 0}, uTalk: {value: 0}, uWire: {value: new THREE.Vector3(.50, .170, .072)}, uBrass: {value: new THREE.Vector3(1, 1, 1)}, uLamp: {value: new THREE.Vector4(1, 1, 1, 1)}, uDraw: {value: 1}, uBrush: {value: brushed()},
    uFloat: {value: new THREE.Matrix4()}, uZ: {value: new THREE.Vector4()}, uFall: {value: new THREE.Vector4(1, 1, 1, 1)}, uEye: {value: new THREE.Vector3()}, uKey: {value: new THREE.Vector3()}, uFill: {value: new THREE.Vector3()},
    uWave: {value: new THREE.Vector3(9, 0, 300)}, uShut: {value: 1}, uRich: {value: 1}, uLev: {value: new Float32Array(18).fill(.42)}, uCage: {value: 0}};
  const patch = (mat, extra) => {
    mat.onBeforeCompile = s => {
      Object.assign(s.uniforms, u, extra?.uniforms);
      s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nuniform mat4 uFloat; attribute vec4 surf; varying vec4 vSurf; varying vec2 vAt; varying vec3 vR, vRn;')
        .replace('#include <begin_vertex>', `#include <begin_vertex>
          vSurf = surf; vAt = position.xy; vec4 inRoot = vec4(position, 1.); vec3 outRoot = objectNormal;
          #ifdef USE_INSTANCING
            inRoot = instanceMatrix * inRoot; outRoot = mat3(instanceMatrix) * outRoot;
          #endif
          mat4 toRoot = uFloat * modelMatrix; vR = (toRoot * inRoot).xyz; vRn = mat3(toRoot) * outRoot;`);
      s.fragmentShader = s.fragmentShader
        .replace('#include <common>', `#include <common>\nuniform vec3 uGlow; uniform vec3 uWire, uBrass; uniform float uChase, uTalk, uDraw; uniform vec4 uLamp; uniform sampler2D uBrush; varying vec4 vSurf; varying vec2 vAt;\n${DEPTH}\n${extra?.head || ''}`)
        .replace('#include <color_fragment>', `#include <color_fragment>\nif (vColor.a < .9) diffuseColor.rgb = vColor.a > .7 ? diffuseColor.rgb * uBrass : uWire.x < 0. ? diffuseColor.rgb : uWire * (vColor.a < .4 ? 1. : 1.5); diffuseColor.a = 1.;\nfloat lines = vSurf.z > 0. ? texture2D(uBrush, vec2(length(vAt) * 3.7, .5)).r - .5 : 0.; diffuseColor.rgb *= 1. + lines * vSurf.z;\n${extra?.colour || ''}`)
        .replace('#include <roughnessmap_fragment>', 'float roughnessFactor = clamp(vSurf.x + lines * vSurf.z * .7, .05, 1.);')
        .replace('#include <metalnessmap_fragment>', 'float metalnessFactor = vSurf.y;')
        .replace('#include <normal_fragment_maps>', `#include <normal_fragment_maps>\n${extra?.normal || ''}`)
        .replace('#include <emissivemap_fragment>', `
          if (vSurf.w > 0.) totalEmissiveRadiance += vColor.rgb * vSurf.w;
          else if (vSurf.w > -9.) totalEmissiveRadiance += uGlow * -vSurf.w;
          else if (vSurf.w > -19.5) { float n = (-vSurf.w - 10.) * 2., c = .5 + .5 * cos(n / 18. * 6.28318 * 2. - uChase); totalEmissiveRadiance += uGlow * mix(.35 + 2.6 * c * c * c, uLev[int(n + .5) % 18] * 2.6, uTalk); }
          else { int n = int(-vSurf.w - 19.5); totalEmissiveRadiance += uGlow * uLamp[n] * (n == 0 ? step(fract((1.5707963 - atan(vR.y, vR.x)) / 6.2831853), uDraw) : 1.); }`)
        .replace('vec3 outgoingLight = totalDiffuse + totalSpecular + totalEmissiveRadiance;',
          'vec3 outgoingLight = deep(totalDiffuse + totalSpecular, diffuseColor.rgb, roughnessFactor, vSurf.z, lines, normalize(vRn) * (gl_FrontFacing ? 1. : -1.)) + totalEmissiveRadiance;');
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
  const room = new THREE.Scene(), black = new THREE.Mesh(new THREE.SphereGeometry(12, 16, 12), new THREE.MeshBasicMaterial({color: '#04070c', side: THREE.BackSide}));
  room.add(black);
  const panel = (w, h, colour, power, x, y, z) => {
    const p = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({color: new THREE.Color(colour).multiplyScalar(power), side: THREE.DoubleSide}));
    p.position.set(x, y, z); p.lookAt(0, 0, 0); room.add(p);
  };
  panel(4.5, 3, '#fff1e2', 8, -5.5, 6, 4);          // warm key, top left
  panel(2.2, 5, '#c0d6f5', 2.6, 7.5, .5, 3);        // cool fill, right
  panel(7, 2.2, '#9aa6b2', 1.0, 0, -5.5, 6);         // a low strip in front, so faces turned to the eye are steel grey and not black
  panel(.5, 8, '#38e8ff', 9, -6.5, 0, -4);          // cyan strip behind
  panel(.5, 8, '#ffffff', 8, 5, 1, -6);             // white strip behind
  panel(8, 8, '#0d5f66', .8, 0, -7, 0);             // teal bounce from the floor
  panel(5, 1.2, '#8f7bff', 2.6, 1.5, 7, -2);          // violet kicker above
  const pm = new THREE.PMREMGenerator(renderer), env = pm.fromScene(room, .03, .1, 40, {size: 128}).texture;
  pm.dispose(); room.traverse(o => { o.geometry?.dispose(); o.material?.dispose(); });
  return env;
}

// Everything that shines: the core, the lens, the collar, the glass cells, the plasma, lightning and the hologram.
// Light is added to the picture and never touches its transparency, so it can float over the desktop.
import * as THREE from 'three';
import {block, chamfered, face, made} from './shapes.js';
import {CELL, LENS} from './parts.js';
import {CELL_R} from './layers.js';

const TAU = Math.PI * 2, TWO_PI = TAU.toFixed(5);
export const shine = o => new THREE.ShaderMaterial({transparent: true, depthWrite: false, blending: THREE.CustomBlending, blendEquation: THREE.AddEquation,
  blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor, blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor, ...o});
const VIEW = 'varying vec3 vN, vV, vP; varying vec2 vUv; void main(){ vUv = uv; vP = position; vec4 p = modelViewMatrix * vec4(position, 1.); vN = normalMatrix * normal; vV = -p.xyz; gl_Position = projectionMatrix * p; }';
const FACING = 'float facing = clamp(dot(normalize(vN), normalize(vV)), 0., 1.);';
const NOISE = `float hash(vec3 p){ p = fract(p * .3183099 + .1); p *= 17.; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
  float noise(vec3 x){ vec3 i = floor(x), f = fract(x); f = f * f * (3. - 2. * f);
    return mix(mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x), mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
               mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x), mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z); }`;
// For parts that are glass all through: where the eye's ray goes inside them, in their own measurements.
const INSIDE = `varying vec3 vP, vD, vW, vNw; varying float vK; flat varying int vI;
  void main(){ vP = position; vI = gl_InstanceID; mat4 at = modelMatrix * instanceMatrix; vec3 w = (at * vec4(position, 1.)).xyz; mat3 m = mat3(at); vD = (w - cameraPosition) * m / dot(m[0], m[0]);
    vW = w; vNw = m * normal; vK = LEVEL; gl_Position = projectionMatrix * viewMatrix * vec4(w, 1.); }`;
const GLINT = 'vec3 N = normalize(vNw), E = normalize(cameraPosition - vW), bounce = reflect(-E, N); float rim = pow(1. - max(dot(N, E), 0.), 3.), glint = pow(max(dot(bounce, uKeyW), 0.), 60.);';

export function lights(full, keyWay) {
  // shared by every shader here, so one write a frame reaches them all
  const u = {uC: {value: new THREE.Color()}, uT: {value: 0}, uPower: {value: 1}, uGain: {value: 1}, uSpeed: {value: 0}, uHud: {value: .7}, uAmp: {value: 0}, uTalk: {value: 0}, uBars: {value: 0}, uPx: {value: 1}, uKeyW: {value: keyWay},
    uLev: {value: new Float32Array(18).fill(.42)}, uLens: {value: new THREE.Vector4(1, 1, 1, 1)}, uSpread: {value: 0}, uPlasma: {value: 1}};
  const G = CELL.glass.map(v => (v / 2).toFixed(4)).join(', ');
  const mat = {
    core: new THREE.ShaderMaterial({uniforms: u, vertexShader: VIEW, fragmentShader: `uniform vec3 uC; uniform float uT, uPower; varying vec3 vN, vV, vP; ${NOISE}
      void main(){ ${FACING} vec3 q = vP * 17.; float a = uT * .9 + vP.z * 9.; q.xy = mat2(cos(a), -sin(a), sin(a), cos(a)) * q.xy;
        float s = noise(q + noise(q * 1.7 - uT) * 2.2); vec3 c = mix(uC * 1.5, mix(uC * 1.8, vec3(2.4), smoothstep(.30, .80, uPower)), facing * facing * .85) + uC * s * 1.2;
        gl_FragColor = vec4(c * uPower, 1.); }`}),
    shell: shine({uniforms: u, vertexShader: VIEW, fragmentShader: `uniform vec3 uC; uniform float uPower; varying vec3 vN, vV; void main(){ ${FACING} float f = 1. - facing; gl_FragColor = vec4(uC * (f * f * 1.1 + .12) * uPower, 0.); }`}),
    lattice: shine({uniforms: u, vertexShader: 'void main(){ gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }', fragmentShader: 'uniform vec3 uC; uniform float uPower; void main(){ gl_FragColor = vec4((uC + .35) * .9 * uPower, 0.); }'}),
    // a four-point star that always faces the eye
    flare: shine({uniforms: u, depthTest: false, vertexShader: 'varying vec2 vQ; void main(){ vQ = position.xy; vec4 p = modelViewMatrix * vec4(0., 0., 0., 1.); p.xy += position.xy * length(modelMatrix[0].xyz); gl_Position = projectionMatrix * p; }',
      fragmentShader: `uniform vec3 uC; uniform float uPower; varying vec2 vQ; void main(){ vec2 q = abs(vQ) / .5; float d = length(q), fade = max(0., 1. - d);
        float ray = exp(-q.y * 52.) * exp(-q.x * 5.) + exp(-q.x * 52.) * exp(-q.y * 6.5); float halo = exp(-d * 8.5) * .42;
        gl_FragColor = vec4((uC * (ray * .9 + halo) + ray * .22) * fade * uPower, 0.); }`}),
    // Four light rings, each a step further in. A wave of brightness runs outwards through them; a syllable flashes them.
    lens: shine({uniforms: u, side: THREE.DoubleSide, vertexShader: 'attribute float aK; uniform float uSpread; varying float vK; varying vec2 vQ; varying vec3 vV; void main(){ vK = aK; vQ = vec2(uv.x, length(position.xy)); vec4 p = modelViewMatrix * vec4(position.xy, position.z + uSpread * (aK - 1.5) * .07, 1.); vV = p.xyz; gl_Position = projectionMatrix * p; }',
      fragmentShader: `uniform vec3 uC; uniform vec4 uLens; uniform float uT, uGain, uAmp, uTalk; varying float vK; varying vec2 vQ;
        void main(){ int k = int(vK + .5); float wave = .5 + .5 * sin(uT * 3. - vK * .9); float lit = (.40 + .26 * wave + uAmp * uTalk * .9) * uGain * uLens[k];
          float u = vQ.x, body = .45 + .85 * exp(-u * 3.2) + .55 * smoothstep(.86, 1., u); body *= .90 + .10 * sin(vQ.y * 1500.);
          vec3 c = uC * body + vec3(.5, .62, .66) * exp(-u * 9.) * .55; gl_FragColor = vec4(min(c * lit * 1.05, vec3(2.2)), 0.); }`}),
    // The collar: twenty-four lit blocks under glass. Behind the face of each lie three light bars, and they slide as he turns.
    collar: new THREE.ShaderMaterial({uniforms: u, defines: {LEVEL: '0.'}, vertexShader: INSIDE, fragmentShader: `uniform vec3 uC, uKeyW; uniform float uT, uSpeed, uGain, uAmp, uTalk; varying vec3 vP, vD, vW, vNw; flat varying int vI;
      void main(){ ${GLINT} vec3 d = normalize(vD); float i = float(vI), pulse = .5 + .5 * sin(uT * 2.4 - i * ${TWO_PI} / 24. * 2.), eq = .5 + .5 * sin(i * 1.7 + uT * 6.) * sin(i * .6 - uT * 3.1);
        float lit = (1. + .5 * pulse * pulse * pulse + uAmp * uTalk * .8 * eq) * uGain;
        vec2 q = vP.xy + d.xy / max(-d.z, .25) * .030; float r = length(q), bars = 0.; for (int k = 0; k < 3; k++) { float x = (r - .337 - float(k) * .026) * 135.; bars += exp(-x * x); }
        float u = (length(vP.xy) - .318) / .090, wall = smoothstep(0., .10, min(u, 1. - u)), a = abs(atan(vP.y, vP.x)), side = smoothstep(.1155, .104, a);
        float face = mix(.34, 1., wall * side) * step(.5, N.z * 0. + 1.); vec3 c = uC * (.30 + .26 * (1. - u) + bars * .60) * face + vec3(.50, .66, .70) * bars * .22 * face;
        c = min(c * lit, vec3(1.75)) + uC * rim * .5 + vec3(.9, .95, 1.) * glint * .8; gl_FragColor = vec4(c, 1.); }`}),
    // A cell: solid glass with a hot thread, plate lines and a scan line inside. The eye's ray is followed through it in six steps.
    cell: new THREE.ShaderMaterial({uniforms: u, defines: {LEVEL: 'uLev[gl_InstanceID]'}, vertexShader: `uniform float uLev[18]; ${INSIDE}`, fragmentShader: `uniform vec3 uC, uKeyW; uniform float uT, uGain; varying vec3 vP, vD, vW, vNw; varying float vK; flat varying int vI;
      const vec3 H = vec3(${G});
      void main(){ ${GLINT} vec3 d = normalize(vD), out3 = (sign(d) * H - vP) / d; float way = clamp(min(out3.x, min(out3.y, out3.z)), 0., .16), st = way / 6., soft = 0., hot = 0.;
        float jit = fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453), at = (fract(uT * .16 + float(vI) * .381) * 1.5 - .25) * H.y * 2. - H.y;
        for (int i = 0; i < 6; i++) { vec3 q = vP + d * st * (float(i) + .25 + .5 * jit); float r2 = q.x * q.x * 1.5 + q.z * q.z * .50, s = (q.y - at) * 62.;
          float plate = .70 + .30 * sin(q.y * 210.); hot += exp(-r2 * 2300.) * st; soft += (exp(-r2 * 620.) * plate * (1. + 1.8 * exp(-s * s)) + .05) * st; }
        vec3 a = abs(vP) / H; float hi = max(a.x, max(a.y, a.z)), lo = min(a.x, min(a.y, a.z)), edge = smoothstep(.86, .99, a.x + a.y + a.z - hi - lo);
        vec3 c = uC * soft * 15. * vK * uGain + (uC * .6 + .4) * hot * 17. * vK * uGain; c = min(c, vec3(1.5)) + uC * (edge * (.10 + .55 * vK) + rim * (.18 + .4 * vK)) + vec3(.85, .93, 1.) * glint * .9 + vec3(.004, .010, .014);
        gl_FragColor = vec4(c, 1.); }`}),
    plasma: new THREE.ShaderMaterial({uniforms: u, vertexShader: VIEW, fragmentShader: `uniform vec3 uC; uniform float uT, uPower, uPlasma; varying vec3 vN, vV; varying vec2 vUv;
      void main(){ ${FACING} float r = vUv.x * ${TWO_PI}, v = vUv.y * ${TWO_PI};
        float band = .5 + .5 * sin(r * 18. + v * 2. - uT * 2.6), fine = .5 + .5 * sin(r * 41. - v * 3. - uT * 4.1);
        float knot = smoothstep(.55, 1., sin(r * 3. - uT * .9) * .5 + sin(r * 7. + uT * .55 + v) * .5);
        vec3 deep = uC * vec3(.10, .34, .85), c = mix(deep * .9, uC * 1.02 + .10, smoothstep(.05, .75, facing));
        c *= .74 + band * .30 + fine * .12; c += (uC * .9 + .75) * knot * facing * 1.15;
        gl_FragColor = vec4(c * uPower * uPlasma, 1.); }`}),
    // specks that circle the ring and roll round the tube, moved by the graphics chip
    dust: shine({uniforms: u, vertexShader: `uniform float uT, uPx; varying float vB; void main(){ float a = position.x + uT * .6 * (.35 + fract(position.z * 7.3) * .5), b = position.y + uT * .6 * (1. + fract(position.z * 3.1)), d = .10 + position.z * .14;
        vec3 q = vec3((${CELL_R} + cos(b) * d) * vec2(cos(a), sin(a)), sin(b) * d); vec4 p = modelViewMatrix * vec4(q, 1.); gl_Position = projectionMatrix * p;
        vB = .35 + .65 * fract(position.z * 91.7); gl_PointSize = max(1., uPx * .0056 * (.6 + vB) / -p.z); }`,
      fragmentShader: 'uniform vec3 uC; uniform float uPower; varying float vB; void main(){ vec2 q = gl_PointCoord - .5; float k = smoothstep(.5, .1, length(q)); gl_FragColor = vec4((uC + .3) * vB * k * 1.1 * uPower, 0.); }'}),
    arc: shine({uniforms: {...u, uArc: {value: 1}}, side: THREE.DoubleSide, vertexShader: 'attribute float side; varying float vS; void main(){ vS = side; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
      fragmentShader: 'uniform vec3 uC; uniform float uArc; varying float vS; void main(){ float k = 1. - abs(vS); gl_FragColor = vec4((uC * .8 + vec3(2.8) * k) * k * uArc * 1.5, 0.); }'}),
    // above speed 2 the blades run together into faint streaks
    blur: shine({uniforms: u, side: THREE.DoubleSide, vertexShader: 'varying vec2 vQ; void main(){ vQ = position.xy; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
      fragmentShader: `uniform vec3 uC; uniform float uT, uSpeed; varying vec2 vQ; void main(){ float r = length(vQ), a = atan(vQ.y, vQ.x), k = smoothstep(2., 3.2, uSpeed);
        float s = .5 + .5 * sin(a * 7. - uT * 2.3 + r * 5.), w = .5 + .5 * sin(a * 3. - uT * 1.1); float edge = smoothstep(.42, .5, r) * smoothstep(.88, .80, r);
        gl_FragColor = vec4((uC * .30 + .06) * (.25 + .75 * s * w) * edge * k, 0.); }`}),
    hud: shine({uniforms: {...u, uK: {value: 1}}, side: THREE.DoubleSide, vertexShader: 'void main(){ gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
      fragmentShader: 'uniform vec3 uC; uniform float uHud, uK; void main(){ gl_FragColor = vec4((uC * .92 + .05) * uHud * uK, 0.); }'}),
    print: shine({uniforms: {...u, uMap: {value: null}, uSpan: {value: 1.3}}, side: THREE.DoubleSide, vertexShader: 'uniform float uSpan; varying vec2 vQ; void main(){ vQ = position.xy / uSpan * .5 + .5; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
      fragmentShader: 'uniform vec3 uC; uniform float uHud; uniform sampler2D uMap; varying vec2 vQ; void main(){ gl_FragColor = vec4((uC * .95 + .06) * texture2D(uMap, vQ).r * uHud, 0.); }'}),
    // 96 bars round the rim; the graphics chip works out each one's height from his voice
    bars: shine({uniforms: {...u, uReach: {value: .14}, uFrom: {value: 1.312}}, side: THREE.DoubleSide, vertexShader: `uniform float uT, uAmp, uBars, uReach, uFrom; varying float vK; void main(){ float i = float(gl_InstanceID), a = i / 96. * ${TWO_PI};
        float wave = abs(sin(i * .37 + uT * 5.2) * .55 + sin(i * .83 - uT * 3.7) * .30 + sin(i * 1.91 + uT * 7.9) * .25);
        float h = .02 + uAmp * (.22 + .95 * wave) * uReach; vK = uBars; float r = uFrom + (position.y + .5) * h; vec2 d = vec2(cos(a), sin(a));
        gl_Position = projectionMatrix * modelViewMatrix * vec4(d * r + vec2(-d.y, d.x) * position.x * .0085, 0., 1.); }`,
      fragmentShader: 'uniform vec3 uC; uniform float uHud; varying float vK; void main(){ gl_FragColor = vec4((uC * .95 + .12) * uHud * vK, 0.); }'}),
    engraved: new THREE.ShaderMaterial({transparent: true, depthWrite: false, blending: THREE.CustomBlending, blendSrc: THREE.SrcAlphaFactor, blendDst: THREE.OneMinusSrcAlphaFactor, blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor,
      uniforms: {uMap: {value: null}}, vertexShader: 'varying vec2 vQ; void main(){ vQ = position.xy * .5 + .5; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
      fragmentShader: 'uniform sampler2D uMap; varying vec2 vQ; void main(){ gl_FragColor = vec4(.006, .008, .011, texture2D(uMap, vQ).r * .9); }'}),
  };
  const bars = new THREE.InstancedBufferGeometry().copy(new THREE.PlaneGeometry(1, 1)); bars.instanceCount = 96;
  const n = full ? 900 : 420, seeds = new Float32Array(n * 3); for (let i = 0; i < n; i++) seeds.set([Math.random() * TAU, Math.random() * TAU, Math.random()], i * 3);
  const dust = new THREE.BufferGeometry(); dust.setAttribute('position', new THREE.BufferAttribute(seeds, 3));
  const geo = {
    core: new THREE.SphereGeometry(.11, 32, 20), shell: new THREE.SphereGeometry(.15, 32, 20), lattice: new THREE.EdgesGeometry(new THREE.IcosahedronGeometry(.132, 0)), flare: new THREE.PlaneGeometry(1, 1),
    plasma: new THREE.TorusGeometry(CELL_R, .050, 12, 144), dust, bars, blur: new THREE.RingGeometry(.42, .88, 96, 1), cell: block(...CELL.glass, .005), collar: collarBlock(), lens: lensRings(),
    print: new THREE.RingGeometry(1.03, 1.215, 128, 1), engraved: new THREE.RingGeometry(.745, .908, 128, 1),
  };
  return {u, mat, geo};
}

// One block of the collar, lying along the x axis.
function collarBlock() {
  const half = Math.PI / 24 - .0155, s = chamfered(.318, .408, -.004, .030, .006), p = [], n = [], idx = [], put = g => { const o = p.length / 3; p.push(...g.attributes.position.array); n.push(...g.attributes.normal.array); for (const k of g.index.array) idx.push(k + o); };
  s.forEach((a, i) => i && put(face(...a, ...s[(i + 1) % s.length], 6, -half, half)));
  return made(p, n, idx);
}
// The four rings of the lens in one shape: aK says which is which, and uv.x runs from the inner edge to the outer.
function lensRings() {
  const S = 96, p = [], uv = [], k = [], idx = [];
  LENS.forEach(([r0, r1, z], i) => { const o = p.length / 3; for (let j = 0; j <= S; j++) { const a = j / S * TAU; for (const [r, v, up] of [[r0, 0, -.006], [r1, 1, .004]]) { p.push(r * Math.cos(a), r * Math.sin(a), z + up); uv.push(v, j / S); k.push(i); } if (j < S) { const q = o + j * 2; idx.push(q, q + 1, q + 2, q + 1, q + 3, q + 2); } } });
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3)); g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2)); g.setAttribute('aK', new THREE.Float32BufferAttribute(k, 1)); g.setIndex(idx); return g;
}

// Lettering and fine marks are painted once into a one-channel picture with smaller copies of itself.
function painted(size, draw) {
  const c = document.createElement('canvas'); c.width = c.height = size;
  const x = c.getContext('2d', {willReadFrequently: true}); x.translate(size / 2, size / 2); x.fillStyle = x.strokeStyle = '#fff'; x.textAlign = 'center'; x.textBaseline = 'middle';
  draw(x);
  const px = x.getImageData(0, 0, size, size).data, d = new Uint8Array(size * size);
  for (let y = 0; y < size; y++) for (let k = 0; k < size; k++) d[(size - 1 - y) * size + k] = px[(y * size + k) * 4 + 3];   // pictures start at the top, textures at the bottom
  c.width = c.height = 0;
  const t = new THREE.DataTexture(d, size, size, THREE.RedFormat);
  t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter; t.magFilter = THREE.LinearFilter; t.anisotropy = 4; t.needsUpdate = true;
  return t;
}
// Letters along a circle, their feet towards the middle. `at` is in turns, clockwise from the top.
function around(x, words, at, r, gap) {
  const w = [...words].map(ch => x.measureText(ch).width + gap); let a = at * TAU - w.reduce((p, q) => p + q, 0) / r / 2;
  [...words].forEach((ch, i) => { x.save(); x.rotate(a + w[i] / 2 / r); x.fillText(ch, 0, -r); x.restore(); a += w[i] / r; });
}
function marks(x, n, every, r, short, long, w) {
  for (let i = 0; i < n; i++) { const big = i % every === 0, l = big ? long : short, b = big ? w * 1.5 : w; x.save(); x.rotate(i / n * TAU); x.fillRect(-b / 2, -r - l, b, l); x.restore(); }
}
export function letter(mat, font, full) {
  const S = full ? 2048 : 1024, h = S / 2 / 1.3, e = S / 2;
  if (full) mat.print.uniforms.uMap.value = painted(S, x => {
    x.font = `${.046 * h}px ${font}`;
    [['COIL ARRAY 18/18', 0], ['SYS NOMINAL', .155], ['MARK LII', .315], ['CORE OUTPUT 98.4', .5], ['FLUX STABLE', .655], ['GYRO LOCK 3/3', .83]].forEach(([w, at]) => around(x, w, at, 1.15 * h, .012 * h));
    marks(x, 216, 9, 1.052 * h, .012 * h, .046 * h, .0032 * h);
  });
  mat.engraved.uniforms.uMap.value = painted(S, x => {
    x.font = `${.034 * e}px ${font}`;
    [['HELIX CORE', .79], ['·', .835], ['MK-LII', .868], ['·', .895], ['9C-HX', .918], ['·', .942], ['SER 0052-A', .97], ['·', .008], ['REACTOR CLASS H', .06], ['·', .112], ['DO NOT OPEN UNDER LOAD', .19], ['·', .27], ['FLUX RATED 4.2 T', .36], ['·', .44], ['INSPECT SEAL BEFORE SERVICE', .56], ['·', .68]].forEach(([w, at]) => around(x, w, at, .846 * e, .010 * e));
    marks(x, 120, 10, .775 * e, .022 * e, .040 * e, .0045 * e);
  });
}

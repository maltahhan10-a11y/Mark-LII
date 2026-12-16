// Everything that shines: the core, the plasma, lightning, the turbine's blur and the hologram.
// Light is added to the picture and never touches its transparency, so it can float over the desktop.
import * as THREE from 'three';

const TAU = Math.PI * 2;
export const shine = o => new THREE.ShaderMaterial({transparent: true, depthWrite: false, blending: THREE.CustomBlending, blendEquation: THREE.AddEquation,
  blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor, blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor, ...o});
const VIEW = 'varying vec3 vN, vV, vP; varying vec2 vUv; void main(){ vUv = uv; vP = position; vec4 p = modelViewMatrix * vec4(position, 1.); vN = normalMatrix * normal; vV = -p.xyz; gl_Position = projectionMatrix * p; }';
const FACING = 'float facing = clamp(dot(normalize(vN), normalize(vV)), 0., 1.);';
const NOISE = `float hash(vec3 p){ p = fract(p * .3183099 + .1); p *= 17.; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
  float noise(vec3 x){ vec3 i = floor(x), f = fract(x); f = f * f * (3. - 2. * f);
    return mix(mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x), mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
               mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x), mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z); }`;

export function lights(full) {
  // shared by every shader here, so one write a frame reaches them all
  const u = {uC: {value: new THREE.Color()}, uT: {value: 0}, uPower: {value: 1}, uSpeed: {value: 0}, uHud: {value: .7}, uAmp: {value: 0}, uBars: {value: 0}, uPx: {value: 1}};
  const mat = {
    core: new THREE.ShaderMaterial({uniforms: u, vertexShader: VIEW, fragmentShader: `uniform vec3 uC; uniform float uT, uPower; varying vec3 vN, vV, vP; ${NOISE}
      void main(){ ${FACING} vec3 q = vP * 17.; float a = uT * .9 + vP.z * 9.; q.xy = mat2(cos(a), -sin(a), sin(a), cos(a)) * q.xy;
        float s = noise(q + noise(q * 1.7 - uT) * 2.2); vec3 c = mix(uC * 1.7, mix(uC * 1.9, vec3(2.6), smoothstep(.30, .80, uPower)), facing * facing * .9) + uC * s * 1.3;
        gl_FragColor = vec4(c * uPower, 1.); }`}),
    shell: shine({uniforms: u, vertexShader: VIEW, fragmentShader: `uniform vec3 uC; uniform float uPower; varying vec3 vN, vV; void main(){ ${FACING} float f = 1. - facing; gl_FragColor = vec4(uC * (f * f * 1.1 + .12) * uPower, 0.); }`}),
    lattice: shine({uniforms: u, vertexShader: 'void main(){ gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }', fragmentShader: 'uniform vec3 uC; uniform float uPower; void main(){ gl_FragColor = vec4((uC + .35) * .9 * uPower, 0.); }'}),
    // a four-point star that always faces the eye
    flare: shine({uniforms: u, depthTest: false, vertexShader: 'varying vec2 vQ; void main(){ vQ = position.xy; vec4 p = modelViewMatrix * vec4(0., 0., 0., 1.); p.xy += position.xy * length(modelMatrix[0].xyz); gl_Position = projectionMatrix * p; }',
      fragmentShader: `uniform vec3 uC; uniform float uPower; varying vec2 vQ; void main(){ vec2 q = abs(vQ) / .5; float d = length(q), fade = max(0., 1. - d);
        float ray = exp(-q.y * 46.) * exp(-q.x * 5.) + exp(-q.x * 46.) * exp(-q.y * 6.5); float halo = exp(-d * 7.5) * .55;
        gl_FragColor = vec4((uC * (ray * .9 + halo) + ray * .25) * fade * uPower, 0.); }`}),
    plasma: new THREE.ShaderMaterial({uniforms: u, vertexShader: VIEW, fragmentShader: `uniform vec3 uC; uniform float uT, uPower; varying vec3 vN, vV; varying vec2 vUv;
      void main(){ ${FACING} float r = vUv.x * ${TAU.toFixed(5)}, v = vUv.y * ${TAU.toFixed(5)};
        float band = .5 + .5 * sin(r * 18. + v * 2. - uT * 2.6), fine = .5 + .5 * sin(r * 41. - v * 3. - uT * 4.1);
        float knot = smoothstep(.55, 1., sin(r * 3. - uT * .9) * .5 + sin(r * 7. + uT * .55 + v) * .5);
        vec3 deep = uC * vec3(.10, .34, .85), c = mix(deep * .9, uC * 1.02 + .10, smoothstep(.05, .75, facing));
        c *= .74 + band * .30 + fine * .12; c += (uC * .9 + .75) * knot * facing * 1.15;
        gl_FragColor = vec4(c * uPower, 1.); }`}),
    mist: shine({uniforms: u, vertexShader: VIEW, fragmentShader: `uniform vec3 uC; uniform float uPower; varying vec3 vN, vV; void main(){ ${FACING} float f = 1. - facing; gl_FragColor = vec4(uC * (.10 + f * f * f * .75) * uPower, 0.); }`}),
    // nine hundred specks that circle the ring and roll round the tube, moved by the graphics chip
    dust: shine({uniforms: u, vertexShader: `uniform float uT, uPx; varying float vB; void main(){ float a = position.x + uT * .6 * (.35 + fract(position.z * 7.3) * .5), b = position.y + uT * .6 * (1. + fract(position.z * 3.1)), d = .058 + position.z * .085;
        vec3 q = vec3((.5 + cos(b) * d) * vec2(cos(a), sin(a)), sin(b) * d); vec4 p = modelViewMatrix * vec4(q, 1.); gl_Position = projectionMatrix * p;
        vB = .35 + .65 * fract(position.z * 91.7); gl_PointSize = max(1., uPx * .0052 * (.6 + vB) / -p.z); }`,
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
    bars: shine({uniforms: {...u, uReach: {value: .14}}, side: THREE.DoubleSide, vertexShader: `uniform float uT, uAmp, uBars, uReach; varying float vK; void main(){ float i = float(gl_InstanceID), a = i / 96. * ${TAU.toFixed(5)};
        float wave = abs(sin(i * .37 + uT * 5.2) * .55 + sin(i * .83 - uT * 3.7) * .30 + sin(i * 1.91 + uT * 7.9) * .25);
        float h = .02 + uAmp * (.22 + .95 * wave) * uReach; vK = uBars; float r = 1.312 + (position.y + .5) * h; vec2 d = vec2(cos(a), sin(a));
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
    plasma: new THREE.TorusGeometry(.5, .042, 14, 144), mist: new THREE.TorusGeometry(.5, .066, 12, 96), dust, bars, blur: new THREE.RingGeometry(.42, .88, 96, 1),
    print: new THREE.RingGeometry(1.03, 1.215, 128, 1), engraved: new THREE.RingGeometry(.745, .908, 128, 1),
  };
  return {u, mat, geo};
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
  mat.print.uniforms.uMap.value = painted(S, x => {
    x.font = `${.046 * h}px ${font}`;
    [['COIL ARRAY 18/18', 0], ['SYS NOMINAL', .155], ['MARK LII', .315], ['CORE OUTPUT 98.4', .5], ['FLUX STABLE', .655], ['GYRO LOCK 3/3', .83]].forEach(([w, at]) => around(x, w, at, 1.15 * h, .012 * h));
    marks(x, 216, 9, 1.052 * h, .012 * h, .046 * h, .0032 * h);
  });
  mat.engraved.uniforms.uMap.value = painted(S / (full ? 1 : 2), x => {
    const k = e / (full ? 1 : 2);
    x.font = `${.031 * k}px ${font}`;
    [['HELIX CORE', .79], ['·', .835], ['MK-LII', .868], ['·', .895], ['9C-HX', .918], ['·', .942], ['SER 0052-A', .97], ['·', .008], ['REACTOR CLASS H', .06], ['·', .112], ['DO NOT OPEN UNDER LOAD', .19], ['·', .27], ['FLUX RATED 4.2 T', .36], ['·', .44], ['INSPECT SEAL BEFORE SERVICE', .56], ['·', .68]].forEach(([w, at]) => around(x, w, at, .838 * k, .010 * k));
    marks(x, 120, 10, .752 * k, .030 * k, .052 * k, .0045 * k);
  });
}

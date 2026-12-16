// The last look at the picture: glow, rays from the core, a lens streak, colour grade, grain. Written for
// a see-through window, which the stock passes are not: light that spills past the reactor becomes part of
// the window's transparency instead of a black box.
import * as THREE from 'three';

const QUAD = 'varying vec2 uv0; void main(){ uv0 = uv; gl_Position = vec4(position.xy, 0., 1.); }';
const pass = (uniforms, fragmentShader, o) => new THREE.ShaderMaterial({uniforms, vertexShader: QUAD, fragmentShader: 'varying vec2 uv0;\n' + fragmentShader, depthTest: false, depthWrite: false, ...o});
const rt = (w, h, o) => new THREE.WebGLRenderTarget(Math.max(1, w), Math.max(1, h), {type: THREE.HalfFloatType, depthBuffer: false, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, ...o});
const tex = () => ({value: null}), two = () => ({value: new THREE.Vector2()});

export class Film {
  constructor(renderer, {opaque}) {
    this.r = renderer; this.opaque = opaque; this.size = [0, 0]; this.mips = []; this.o = {samples: 4, levels: 5, rays: false, lens: false, focus: false};
    this.cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1); this.quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2)); this.quad.frustumCulled = false;
    this.screen = new THREE.Scene(); this.screen.add(this.quad); this.screen.matrixWorldAutoUpdate = false;
    // only what is brighter than 1.15 glows; the weights stop one hot pixel from twinkling
    this.bright = pass({t: tex(), px: two()}, `uniform sampler2D t; uniform vec2 px; vec3 cut(vec2 d){ vec3 c = min(texture2D(t, uv0 + d * px).rgb, vec3(12.)); float l = max(c.r, max(c.g, c.b)), k = clamp(l - .95, 0., .4); k = k * k * 1.25; return c * max(k, l - 1.15) / max(l, 1e-3); }
      void main(){ vec3 s = vec3(0.); float n = 0.; for (int i = 0; i < 4; i++) { vec2 d = vec2(i % 2 == 0 ? -1. : 1., i < 2 ? -1. : 1.); vec3 c = cut(d); float w = 1. / (1. + max(c.r, max(c.g, c.b))); s += c * w; n += w; } gl_FragColor = vec4(s / n, 1.); }`);
    this.down = pass({t: tex(), px: two()}, 'uniform sampler2D t; uniform vec2 px; void main(){ vec3 c = texture2D(t, uv0).rgb * 4.; c += texture2D(t, uv0 + px).rgb + texture2D(t, uv0 - px).rgb + texture2D(t, uv0 + vec2(px.x, -px.y)).rgb + texture2D(t, uv0 + vec2(-px.x, px.y)).rgb; gl_FragColor = vec4(c / 8., 1.); }');
    this.up = pass({t: tex(), px: two(), k: {value: 1}}, `uniform sampler2D t; uniform vec2 px; uniform float k; void main(){ vec3 c = texture2D(t, uv0 + vec2(px.x * 2., 0.)).rgb + texture2D(t, uv0 - vec2(px.x * 2., 0.)).rgb + texture2D(t, uv0 + vec2(0., px.y * 2.)).rgb + texture2D(t, uv0 - vec2(0., px.y * 2.)).rgb;
      c += 2. * (texture2D(t, uv0 + px).rgb + texture2D(t, uv0 - px).rgb + texture2D(t, uv0 + vec2(px.x, -px.y)).rgb + texture2D(t, uv0 + vec2(-px.x, px.y)).rgb); gl_FragColor = vec4(c / 12. * k, 1.); }`,
      {blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor, transparent: true});
    this.smear = pass({t: tex(), core: two(), wide: {value: 1}, reach: {value: .3}}, `uniform sampler2D t; uniform vec2 core; uniform float wide, reach; void main(){ vec2 d = (core - uv0) * .92 / 32., p = uv0, w = vec2(wide, 1.);
      vec3 s = vec3(0.); float k = 1.; for (int i = 0; i < 32; i++) { s += texture2D(t, p).rgb * k * smoothstep(reach, reach * .55, length((p - core) * w)); p += d; k *= .955; } gl_FragColor = vec4(s / 32., 1.); }`);
    this.last = pass({t: tex(), glow: tex(), beam: tex(), soft: tex(), depth: tex(), core: two(), px: two(), wide: {value: 1}, uC: {value: new THREE.Color()}, k: {value: new THREE.Vector4()}, seed: {value: 0}, grid: {value: .45}, focus: {value: 0}, range: {value: new THREE.Vector3()}}, `
      uniform sampler2D t, glow, beam, soft, depth; uniform vec2 core, px; uniform vec3 uC, range; uniform vec4 k; uniform float wide, seed, grid, focus;   // k: glow, rays, streak, fringe
      vec3 aces(vec3 c){ mat3 a = mat3(.59719, .076, .0284, .35458, .90834, .13383, .04823, .01566, .83777), b = mat3(1.60475, -.10208, -.00327, -.53108, 1.10813, -.07276, -.07367, -.00605, 1.07602);
        c = a * (c * 1.12 / .6); c = (c * (c + .0245786) - .000090537) / (c * (.983729 * c + .4329510) + .238081); return clamp(b * c, 0., 1.); }
      float rnd(vec2 p){ return fract(sin(dot(p, vec2(12.9898, 78.233)) + seed) * 43758.5453); }
      vec4 pick(vec2 p){ vec4 c = texture2D(t, p);
        #ifdef FOCUS
          float z = range.x * range.y / (range.y - texture2D(depth, p).r * (range.y - range.x)); c.rgb = mix(c.rgb, texture2D(soft, p).rgb, clamp(abs(z - range.z) / z * 1.1 - .14, 0., .5) * focus);
        #endif
        return c; }
      void main(){
        vec4 c = pick(uv0); vec2 m = uv0 - .5;
        #ifdef LENS
          vec2 d = m * dot(m, m) * k.w; c.r = pick(uv0 - d).r; c.b = pick(uv0 + d).b;
        #endif
        vec3 light = texture2D(glow, uv0).rgb * k.x;
        #ifdef RAYS
          light += texture2D(beam, uv0).rgb * k.y;
        #endif
        vec2 f = abs(uv0 - core) * vec2(wide, 1.); light += uC * (exp(-f.y * 210.) * exp(-f.x * 4.2) * .9 + exp(-f.y * 60.) * exp(-f.x * 7.) * .12) * k.z;
        #ifndef BACK
          light *= smoothstep(.5, .40, max(abs(m.x), abs(m.y)));      // nothing is cut off at the edge of a see-through window
        #endif
        #ifdef BACK
          vec2 q = m * vec2(wide, 1.); float far = length(q);
          vec3 sky = mix(vec3(.0085, .0165, .032), vec3(.0012, .0018, .0034), smoothstep(0., .78, far));
          vec2 h = q * 15., s = vec2(1., 1.7320508), g1 = mod(h, s) - s * .5, g2 = mod(h + s * .5, s) - s * .5, g = dot(g1, g1) < dot(g2, g2) ? g1 : g2; g = abs(g);
          float line = .5 - max(dot(g, s * .5), g.x), e = max(fwidth(line), 1e-4); sky += vec3(.010, .026, .042) * grid * (1. - smoothstep(0., e * 1.6, line)) * smoothstep(.95, .15, far);
          c.rgb += sky * (1. - c.a); c.a = 1.;
        #endif
        vec3 v = max(c.rgb, 0.) + light;
        v = aces(v); v = mix(v * 12.92, 1.055 * pow(max(v, 1e-5), vec3(1. / 2.4)) - .055, step(.0031308, v));
        float l = dot(v, vec3(.299, .587, .114)); v += (vec3(-.010, .004, .022) * (1. - l) * (1. - l) + vec3(.018, .006, -.016) * l * l) * smoothstep(0., .25, l);      // cool shadows, warm highlights
        #ifdef BACK
          v *= 1. - .55 * smoothstep(.35, .95, length(m) * 1.35);
        #endif
        v += (rnd(gl_FragCoord.xy) - .5) * .035 * (.35 + .65 * (1. - l)) * c.a;
        v = clamp(v, 0., 1.); float a = clamp(max(c.a, max(v.r, max(v.g, v.b))), 0., 1.);
        gl_FragColor = vec4(min(v, a), a); }`, {defines: opaque ? {BACK: ''} : {}, blending: THREE.NoBlending});
  }
  // what to spend: `samples` edge smoothing, `levels` of glow, rays, lens (colour fringe), focus (shallow depth)
  set(o) { const was = JSON.stringify(this.o); Object.assign(this.o, o); if (JSON.stringify(this.o) !== was && this.size[0]) { const [w, h] = this.size; this.size = [0, 0]; this.resize(w, h); } }
  resize(w, h) {
    if (w === this.size[0] && h === this.size[1]) return;
    this.size = [w, h]; this.free(); const {samples, levels, rays, lens, focus} = this.o;
    this.scene = rt(w, h, {depthBuffer: true, samples});
    if (focus) { this.scene.depthTexture = new THREE.DepthTexture(w, h); this.softA = rt(w >> 1, h >> 1); this.softB = rt(w >> 2, h >> 2); }
    for (let i = 0; i < levels; i++) this.mips.push(rt(w >> (i + 1), h >> (i + 1)));
    if (rays) this.beams = rt(w >> 2, h >> 2);
    const d = {...(this.opaque ? {BACK: ''} : {}), ...(rays ? {RAYS: ''} : {}), ...(lens ? {LENS: ''} : {}), ...(focus ? {FOCUS: ''} : {})};
    if (JSON.stringify(d) !== JSON.stringify(this.last.defines)) { this.last.defines = d; this.last.needsUpdate = true; }
  }
  free() { for (const t of [this.scene, this.softA, this.softB, this.beams, ...this.mips]) { t?.depthTexture?.dispose(); t?.dispose(); } this.mips = []; this.scene = this.softA = this.softB = this.beams = null; }
  draw(mat, to, from) { if (from) { mat.uniforms.t.value = from.texture; mat.uniforms.px?.value.set(1 / from.width, 1 / from.height); } this.quad.material = mat; this.r.setRenderTarget(to); this.r.render(this.screen, this.cam); }
  // `f`: {core: [x, y] on screen, colour, side: 0 face on to 1 side on, rays: 0..1, focus: 0..1, at: distance in focus, seed}
  render(scene, camera, f) {
    const {r, mips} = this, n = mips.length, u = this.last.uniforms;
    r.setRenderTarget(this.scene); r.clear(); r.render(scene, camera);
    r.autoClear = false;
    this.draw(this.bright, mips[0], this.scene);
    for (let i = 1; i < n; i++) this.draw(this.down, mips[i], mips[i - 1]);
    const rays = this.beams && f.rays > .01;
    if (rays) { this.smear.uniforms.core.value.set(...f.core); this.smear.uniforms.wide.value = this.size[0] / this.size[1]; this.smear.uniforms.reach.value = f.reach; this.draw(this.smear, this.beams, mips[2]); }
    for (let i = n - 1; i > 0; i--) { this.up.uniforms.k.value = [1, .92, .80, .62, .50][i]; this.draw(this.up, mips[i - 1], mips[i]); }
    const focus = this.softB && f.focus > .01;
    if (focus) { this.draw(this.down, this.softA, this.scene); this.draw(this.down, this.softB, this.softA); u.soft.value = this.softB.texture; u.depth.value = this.scene.depthTexture; u.range.value.set(camera.near, camera.far, f.at); }
    u.focus.value = focus ? f.focus : 0; u.glow.value = mips[0].texture; u.beam.value = this.beams?.texture || null; u.core.value.set(...f.core); u.wide.value = this.size[0] / this.size[1]; u.uC.value.copy(f.colour); u.seed.value = f.seed;
    u.k.value.set(.36, rays ? (.22 + .33 * f.side) * (2.0 + 1.0 * f.side) * f.rays : 0, (.17 + .30 * f.side) * f.power, .012 * 1.6);
    this.draw(this.last, null, this.scene);
    r.autoClear = true;
  }
}

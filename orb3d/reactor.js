// The arc reactor, shared by the floating orb, the overview and the icon.
//
// Built in the layers a real one has, from the outside in: a machined
// housing with a ring of voice slits; a ring of clear acrylic lit from
// inside; ten coils of wound copper wire over it; a polished bezel; a
// perforated plate with light behind the holes; two segmented rotors turning
// against each other; a three-armed frame; and a glass lens over the plasma.
//
//   const R = buildReactor(THREE, rig, {color});
//   R.update(t, dt, {color, energy, level, amp, waveT, think})   // every frame
//   R.boot()                                              // power-up
//   R.assemble()                                          // apart, and back
//   R.pull(k)                                             // held apart by hand, 0 to 1
//
// `opts.small` is the floating orb: the same machine with fewer, bolder
// shapes, because at 170 pixels a fine line only shimmers.
//
// The ring's light is worked out inside the metal's own shader (`lit`): a
// pulse running round the ring sweeps across the copper beside it, without a
// single extra light. Parts that never move apart are one mesh, repeated
// parts are instanced, everything animated in bulk is a shader.
function buildReactor(THREE, rig, opts = {}) {
  const TAU = Math.PI*2, N_COILS = 10, small = !!opts.small, line = small ? 2.1 : 1;      // `line`: how much bolder a hairline is
  const R_RING = 1.52, W_RING = .23;                        // the acrylic: middle radius, half width
  const color = opts.color || new THREE.Color(0x00d4ff);
  const colored = [];                                       // [mat, gain]: follow the state colour
  const glow = (op = 1, gain = 1.6) => { const m = new THREE.MeshBasicMaterial(FX.additive(THREE, {color: color.clone(), opacity: op})); colored.push([m, gain]); return m; };
  const U = {uTime: {value: 0}, uPhase: {value: 0}, uEnergy: {value: .4}, uLevel: {value: 0}, uBoot: {value: 1}, uAmp: {value: 0},
             uGlow: {value: 1}, uColor: {value: color.clone()}};

  // how bright the ring is at `a` (0 to 1, once round): a steady light, two
  // pulses chasing each other, and the voice rippling round it
  const RING = `
    uniform float uTime, uPhase, uEnergy, uLevel, uBoot, uAmp, uGlow; uniform vec3 uColor;
    float ringAt(float a){
      float c1 = pow(fract(a - uPhase), 6.), c2 = pow(fract(a + .5 - uPhase), 6.);
      float v = .62 + (.35 + 1.1*uEnergy)*(c1 + c2) + uLevel*(.45 + .55*sin(a*62.8318 + uTime*11.)*sin(a*18.8495 - uTime*5.));
      return v * smoothstep(a, a + .05, uBoot*1.06) * uGlow;
    }
    float turn(vec2 p){ return fract(atan(p.y, p.x)/6.2831853 + 1.); }`;

  // ── textures ───────────────────────────────────────────────────────────
  const canvasTex = (w, h, draw) => {
    const c = document.createElement('canvas'); c.width = w; c.height = h; draw(c.getContext('2d'), w, h);
    const t = new THREE.CanvasTexture(c); t.anisotropy = 8; return t;
  };
  const glowTex = canvasTex(128, 128, (g, s) => {
    const r = g.createRadialGradient(s/2, s/2, 0, s/2, s/2, s/2);
    r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(.2, 'rgba(255,255,255,.6)');
    r.addColorStop(.55, 'rgba(255,255,255,.12)'); r.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = r; g.fillRect(0, 0, s, s); });
  const sprite = (scale, opacity, col) => {
    const m = new THREE.SpriteMaterial({map: glowTex, color: col, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, opacity});
    const s = new THREE.Sprite(m); s.scale.set(scale, scale, 1); return s;
  };
  let seed = 7; const rnd = () => (seed = (seed*16807) % 2147483647) / 2147483647;     // the same machine every time
  const brushed = canvasTex(512, 64, (g, w, h) => {            // turning marks, as roughness
    g.fillStyle = '#8a8a8a'; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 700; i++) { const v = 90 + rnd()*120 | 0; g.fillStyle = `rgba(${v},${v},${v},.5)`; g.fillRect(rnd()*w - 80, rnd()*h, 60 + rnd()*260, .8); } });
  brushed.wrapS = brushed.wrapT = THREE.RepeatWrapping; brushed.repeat.set(4, 1);

  // ── metal that the ring and the core shine on ────────────────────────────
  const PARTS = {copper: [], brass: [], steel: [], drum: []};
  const DEFAULTS = {copper: 0xe08a4e, brass: 0xb08a4a, steel: 0x8d98a6, drum: 0x2a313b};
  const partCol = (part, hex) => FX.lin(THREE, hex == null || hex === '' ? DEFAULTS[part] : hex);
  function lit(m, extra) {
    m.onBeforeCompile = sh => {
      Object.assign(sh.uniforms, U);
      sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vLp, vLn;')
        .replace('#include <begin_vertex>', `#include <begin_vertex>
          vLp = position; vLn = objectNormal;
          #ifdef USE_INSTANCING
            vLp = (instanceMatrix*vec4(position, 1.)).xyz; vLn = mat3(instanceMatrix)*objectNormal;
          #endif`);
      sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying vec3 vLp, vLn;' + RING + (extra ? extra.head || '' : ''))
        .replace('#include <emissivemap_fragment>', `#include <emissivemap_fragment>
          vec3 lN = normalize(vLn); float lR = length(vLp.xy);
          vec3 lL = vec3(vLp.xy/max(lR, 1e-3)*${R_RING.toFixed(2)}, .12) - vLp; float lD = dot(lL, lL);
          float spill = (max(dot(lN, lL)/sqrt(lD + 1e-4), 0.) + .10)*ringAt(turn(vLp.xy))/(1. + 16.*lD)*2.0;
          lL = vec3(0., 0., .42) - vLp; lD = dot(lL, lL);
          spill += (max(dot(lN, lL)/sqrt(lD), 0.) + .06)*(.55 + 1.6*uAmp)*uBoot*uGlow/(1. + 5.*lD);
          totalEmissiveRadiance += mix(uColor, vec3(1.), .22)*spill*(diffuseColor.rgb*.9 + .07);
          ${extra ? extra.body : ''}`)
        // highlights roll off instead of burning out: only light sources bloom
        .replace('vec3 outgoingLight =', `vec3 sp = reflectedLight.directSpecular + reflectedLight.indirectSpecular;
          reflectedLight.directSpecular = sp/(1. + .85*max(sp.r, max(sp.g, sp.b))); reflectedLight.indirectSpecular = vec3(0.);
          vec3 outgoingLight =`);
    };
    m.customProgramCacheKey = () => 'lit' + (extra ? extra.key : '');
    return m;
  }
  const metal = (part, o = {}, extra) => { const m = lit(new THREE.MeshStandardMaterial(Object.assign({color: partCol(part), metalness: 1, roughness: .34, envMapIntensity: 1.1}, o)), extra);
    PARTS[part].push(m); return m; };
  const M = {
    copper: metal('copper', {roughness: .27, envMapIntensity: 1.25}),
    brass:  metal('brass',  {roughness: .30}),
    steel:  metal('steel',  {roughness: .36, envMapIntensity: 2.0, roughnessMap: brushed}),
    dark:   metal('drum',   {roughness: .42, envMapIntensity: 1.9, roughnessMap: brushed}),
    black:  lit(new THREE.MeshStandardMaterial({color: 0x0a0c10, metalness: .7, roughness: .5, envMapIntensity: .7})),
  };

  // ── geometry helpers ─────────────────────────────────────────────────────
  // A turned part with true edges: every step of the profile is its own band,
  // so chamfers catch the light as chamfers.
  function turned(pts, seg = 160) {
    const pos = [], nor = [], uv = [], idx = [];
    for (let k = 0; k < pts.length - 1; k++) {
      const [r0, z0] = pts[k], [r1, z1] = pts[k + 1], dr = r1 - r0, dz = z1 - z0, l = Math.hypot(dr, dz) || 1, b = pos.length/3;
      for (let i = 0; i <= seg; i++) { const a = i/seg*TAU, c = Math.cos(a), s = Math.sin(a), nr = -dz/l, nz = dr/l;
        pos.push(c*r0, s*r0, z0, c*r1, s*r1, z1); nor.push(c*nr, s*nr, nz, c*nr, s*nr, nz); uv.push(i/seg*8, k*.31, i/seg*8, k*.31 + l); }
      for (let i = 0; i < seg; i++) { const q = b + i*2; idx.push(q, q + 1, q + 2, q + 1, q + 3, q + 2); }
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3));
    g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2)); g.setIndex(idx); return g;
  }
  const o = new THREE.Object3D();
  const at = (x, y, z, rx = 0, ry = 0, rz = 0, sx = 1, sy = sx, sz = sx) => { o.position.set(x, y, z); o.rotation.set(rx, ry, rz); o.scale.set(sx, sy, sz); o.updateMatrix(); return o.matrix.clone(); };
  const round = (r, a, z = 0, turn = 0) => at(Math.cos(a)*r, Math.sin(a)*r, z, 0, 0, a + turn);
  const copies = (geo, mat, list) => { const m = new THREE.InstancedMesh(geo, mat, list.length); list.forEach((x, i) => m.setMatrixAt(i, x)); m.frustumCulled = false; return m; };
  const ringOf = (n, f, off = 0) => Array.from({length: n}, (_, i) => f((i + off)/n*TAU, i));
  // a flat bar bent round the ring, bevelled
  function arcPlate(r0, r1, a0, a1, depth, bevel = .012) {
    const s = new THREE.Shape(); s.absarc(0, 0, r1, a0, a1, false); s.absarc(0, 0, r0, a1, a0, true); s.closePath();
    return new THREE.ExtrudeGeometry(s, {depth, bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 1, curveSegments: 28});
  }
  function boxed(pts, depth, bevel = .012) {
    const s = new THREE.Shape(); pts.forEach(([x, y], i) => i ? s.lineTo(x, y) : s.moveTo(x, y)); s.closePath();
    return new THREE.ExtrudeGeometry(s, {depth, bevelEnabled: true, bevelThickness: bevel, bevelSize: bevel, bevelSegments: 2});
  }
  const screwGeo = new THREE.CylinderGeometry(.036, .04, .03, 6); screwGeo.rotateX(Math.PI/2);

  const spin = new THREE.Group(); rig.add(spin);            // the whole machine, turning slowly
  // the layers, each with how far it travels when the reactor comes apart
  const layers = [];
  const layer = (dz, turn, open = 0) => { const g = new THREE.Group(); spin.add(g); layers.push({g, dz, turn, open}); return g; };

  // ── housing ──────────────────────────────────────────────────────────────
  const housing = layer(-1.05, .5);
  housing.add(new THREE.Mesh(turned([[1.28, -.20], [1.28, -.06], [1.76, -.06], [1.76, .10], [1.80, .14], [1.89, .14], [1.91, .115], [2.05, .115], [2.12, .04], [2.12, -.22], [2.04, -.30], [1.2, -.30]]), M.dark));
  housing.add(new THREE.Mesh(turned([[2.121, -.02], [2.15, -.035], [2.15, -.105], [2.121, -.12]]), M.steel));
  housing.add(copies(boxed([[-.05, -.012], [.05, -.012], [.05, .012], [-.05, .012]], .10, .004), M.dark, ringOf(90, a => round(2.095, a, -.25))));
  housing.add(copies(screwGeo, M.steel, ringOf(N_COILS, a => round(1.845, a, .152))));
  const outline = new THREE.Mesh(new THREE.TorusGeometry(2.135, .006*line, 6, small ? 120 : 200), glow(.8, 1.6)); outline.position.z = -.07; housing.add(outline);

  // the back: a turned cover with cooling vents, six bolts and its own lit
  // ring, so the machine is whole from every side. Drawn only when it shows.
  const rear = new THREE.Group(); rear.rotation.y = Math.PI; rear.position.z = -.30; housing.add(rear);
  rear.add(new THREE.Mesh(turned([[0, .10], [.40, .10], [.46, .06], [.58, .06], [.62, .10], [1.02, .10], [1.08, .04], [1.22, .04], [1.28, .08], [1.80, .08], [1.88, .02], [2.045, 0]]), M.dark));
  rear.add(new THREE.Mesh(turned([[.40, .105], [.415, .125], [.445, .125], [.46, .065]]), M.steel), new THREE.Mesh(turned([[1.80, .085], [1.815, .105], [1.85, .105], [1.88, .025]]), M.steel));
  rear.add(copies(boxed([[-.20, -.026], [.20, -.026], [.20, .026], [-.20, .026]], .012, .006), M.black, ringOf(24, a => round(1.54, a, .078))));
  rear.add(copies(boxed([[-.16, -.008], [.16, -.008], [.16, .008], [-.16, .008]], .004, .002), glow(1, 1.5), ringOf(24, a => round(1.54, a, .098))));
  rear.add(copies(screwGeo, M.steel, ringOf(6, a => round(.82, a, .115))), copies(screwGeo, M.brass, ringOf(12, a => round(1.15, a, .055))));
  rear.add(copies(arcPlate(.66, .74, 0, TAU/3 - .5, .02), M.brass, ringOf(3, a => at(0, 0, .10, 0, 0, a))));
  const rearGlow = new THREE.Mesh(new THREE.TorusGeometry(.52, .022, 8, 96), glow(1, 2.2)); rearGlow.position.z = .075;
  const rearRing = new THREE.Mesh(new THREE.TorusGeometry(1.15, .010*line, 6, 120), glow(1, 1.6)); rearRing.position.z = .06; rear.add(rearGlow, rearRing);

  // the voice slits, milled into the housing: sixty of them, lit by speech or
  // by the real spectrum while music plays (uB, uBandsOn)
  const vringU = Object.assign({uB: {value: new Array(16).fill(0)}, uBandsOn: {value: 0}}, U);
  const vring = new THREE.Mesh(new THREE.RingGeometry(1.915, 2.045, 160, 1), new THREE.ShaderMaterial(FX.additive(THREE, {uniforms: vringU, extensions: {derivatives: true},
    vertexShader: `varying vec2 vP; void main(){ vP = position.xy; gl_Position = projectionMatrix*modelViewMatrix*vec4(position, 1.); }`,
    fragmentShader: RING + `uniform float uBandsOn; uniform float uB[16]; varying vec2 vP;
      float h(float n){ return fract(sin(n*91.7)*43758.5453); }
      void main(){
        float r = length(vP), a = turn(vP), N = ${small ? 72 : 120}., i = floor(a*N), g = abs(fract(a*N) - .5);
        float u = abs(a*2. - 1.), f = floor(uTime*10.);
        float v = uLevel*mix(h(i + f), h(i + f + 1.), fract(uTime*10.))*(.55 + .45*sin(u*20. + uTime*6.));
        if (uBandsOn > .5) { float b = floor(u*15.99); v = 0.; for (int k = 0; k < 16; k++) if (float(k) == b) v = uB[k]; }
        float aa = fwidth(r)*1.2, w = fwidth(a*N)*.9;
        float slit = smoothstep(.27 + w, .27 - w, g)*smoothstep(1.925 - aa, 1.925 + aa, r)*smoothstep(2.035 + aa, 2.035 - aa, r);
        float fill = smoothstep(.02, -.02, (r - 1.925)/.11 - .08 - v*1.1);
        float chase = pow(fract(a + uPhase*.5), 10.)*(.3 + uEnergy);
        gl_FragColor = vec4((uColor*(.10 + .30*chase + fill*(.35 + 2.4*v)) + vec3(.5)*fill*v)*slit*uBoot*uGlow, 0.);
      }`})));
  vring.position.z = .119; housing.add(vring);

  // ── the acrylic ring, lit from inside ────────────────────────────────────
  const acrylic = layer(-.55, -.4);
  const ringPts = []; for (let i = 0; i <= 14; i++) { const a = Math.PI*(1 - i/14); ringPts.push([R_RING + Math.cos(a)*W_RING, -.05 + Math.pow(Math.sin(a), .7)*.19]); }
  const ringMat = new THREE.ShaderMaterial({uniforms: U,
    vertexShader: `varying vec3 vP, vN, vV; void main(){ vP = position; vec4 mv = modelViewMatrix*vec4(position, 1.); vN = normalMatrix*normal; vV = -mv.xyz; gl_Position = projectionMatrix*mv; }`,
    fragmentShader: RING + `varying vec3 vP, vN, vV;
      float h(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7)))*43758.5453); }
      float n2(vec2 p){ vec2 i = floor(p), f = fract(p); f = f*f*(3. - 2.*f);
        return mix(mix(h(i), h(i + vec2(1, 0)), f.x), mix(h(i + vec2(0, 1)), h(i + vec2(1, 1)), f.x), f.y); }
      void main(){
        float r = length(vP.xy), a = turn(vP.xy), q = (r - ${R_RING.toFixed(2)})/${W_RING.toFixed(2)};
        float I = ringAt(a);
        float seg = abs(fract(a*${N_COILS}. + .5) - .5);                    // 0 under a coil, .5 between two
        float open = smoothstep(.25, .40, seg);
        float fil = n2(vec2(a*90. - uTime*.9, q*2.6 + uTime*.35))*n2(vec2(a*46. + uTime*1.4, q*5.));   // light moving inside it
        float tube = exp(-q*q*5.5);                                          // the lamp down the middle
        vec3 col = uColor*(.28 + .75*tube + 1.9*fil)*I + vec3(1.)*tube*tube*tube*(.22 + 1.5*fil)*I*open;
        col *= .30 + .85*open;
        vec3 N = normalize(vN), V = normalize(vV);
        col += (uColor*.5 + .35)*pow(1. - abs(dot(N, V)), 3.)*(.25 + I);        // the edge of the plastic
        vec3 H = normalize(vec3(.35, .6, .75)); col += vec3(.55)*pow(max(dot(reflect(-V, N), H), 0.), 60.);
        gl_FragColor = vec4(col, 1.);
      }`});
  acrylic.add(new THREE.Mesh(turned(ringPts, 200), ringMat));
  // two brass pins hold it in every gap
  acrylic.add(copies(screwGeo, M.brass, ringOf(N_COILS, a => round(1.715, a, .06), .5)), copies(screwGeo, M.brass, ringOf(N_COILS, a => round(1.325, a, .06), .5)));

  // ── ten coils of wound copper ────────────────────────────────────────────
  const coils = layer(0, .28, .34);
  const loop = (hx, hz, rc, n = 5) => { const pts = [];
    [[hx - rc, hz - rc, 0], [-(hx - rc), hz - rc, 1], [-(hx - rc), -(hz - rc), 2], [hx - rc, -(hz - rc), 3]].forEach(([x, z, q]) => {
      for (let k = 0; k <= n; k++) { const a = (q + k/n)*Math.PI/2; pts.push(new THREE.Vector3(x + Math.cos(a)*rc, 0, z + Math.sin(a)*rc)); } });
    return new THREE.CatmullRomCurve3(pts, true, 'centripetal'); };
  const TURNS = small ? 7 : 10, PITCH = .365/TURNS;
  const wires = [], flanges = [];
  for (let i = 0; i < N_COILS; i++) { const a = i/N_COILS*TAU;
    for (let k = 0; k < TURNS; k++) wires.push(round(R_RING, a + (k - (TURNS - 1)/2)*PITCH, .02));
    for (const s of [-1, 1]) flanges.push(round(R_RING, a + s*(.1825 + .0117), .02)); }
  coils.add(copies(new THREE.TubeGeometry(loop(.262, .20, .085), small ? 28 : 34, .275/TURNS, small ? 8 : 6, true), M.copper, wires));
  const flange = (() => { const w = .262, h = .20, r = .085, s = new THREE.Shape(); s.moveTo(-w + r, -h); s.lineTo(w - r, -h); s.quadraticCurveTo(w, -h, w, -h + r); s.lineTo(w, h - r);
    s.quadraticCurveTo(w, h, w - r, h); s.lineTo(-w + r, h); s.quadraticCurveTo(-w, h, -w, h - r); s.lineTo(-w, -h + r); s.quadraticCurveTo(-w, -h, -w + r, -h);
    const g = new THREE.ExtrudeGeometry(s, {depth: .018, bevelEnabled: true, bevelThickness: .008, bevelSize: .034, bevelSegments: 2}); g.translate(0, 0, -.009); g.rotateX(Math.PI/2); return g; })();
  coils.add(copies(flange, M.black, flanges));

  // ── bezel and perforated plate ───────────────────────────────────────────
  const bezel = layer(.42, -.35);
  bezel.add(new THREE.Mesh(turned([[1.10, -.05], [1.10, .20], [1.13, .235], [1.205, .235], [1.215, .22], [1.245, .22], [1.27, .18], [1.27, -.05]]), M.steel));
  bezel.add(copies(new THREE.BoxGeometry(.045, .006, .01), M.black, ringOf(small ? 50 : 100, (a, i) => at(Math.cos(a)*1.168, Math.sin(a)*1.168, .234, 0, 0, a, i % 10 ? .75 : 1.5, (i % 10 ? 1 : 2.2)*line, 1))));
  const plate = new THREE.Mesh(new THREE.RingGeometry(.70, 1.11, 128, 1), metal('drum', {roughness: .45}, {key: 'mesh', head: '', body: `
      vec2 hp = vLp.xy*${small ? 10 : 15}.; vec2 hr = vec2(1., 1.7320508), hh = hr*.5;
      vec2 ha = mod(hp, hr) - hh, hb = mod(hp - hh, hr) - hh; vec2 hg = dot(ha, ha) < dot(hb, hb) ? ha : hb;
      vec2 deep = hg + normalize(vViewPosition).xy*.16;                          // you see a little way in
      float hole = smoothstep(.37, .33, length(hg)), lamp = smoothstep(.42, .0, length(deep));
      float ha1 = turn(vLp.xy), swirl = .5 + .5*sin(ha1*18.8495 + lR*9. - uTime*(1.2 + 3.*uEnergy));
      diffuseColor.rgb *= 1. - hole;
      totalEmissiveRadiance = mix(totalEmissiveRadiance, (uColor*1.25 + .10)*lamp*(.22 + (.55 + 1.3*uAmp)*swirl*swirl)*uBoot*uGlow, hole);`}));
  plate.position.z = -.02; bezel.add(plate);

  // ── rotors, turning against each other ───────────────────────────────────
  const rotA = layer(.85, 0), rotB = layer(1.2, 0), wheelA = new THREE.Group(), wheelB = new THREE.Group(); rotA.add(wheelA); rotB.add(wheelB);
  const third = TAU/3 - .30, fifth = TAU/5 - .34, turnedTo = (n, z) => ringOf(n, a => at(0, 0, z, 0, 0, a));
  wheelA.add(copies(arcPlate(.975, 1.055, 0, third, .035), M.steel, turnedTo(3, .055)));
  wheelA.add(copies(new THREE.TorusGeometry(.962, .006*line, 5, 60, third), glow(1, 2.2), turnedTo(3, .10)));
  wheelA.add(copies(boxed([[-.022, -.014], [.022, -.010], [.022, .010], [-.022, .014]], .03, .005), M.steel, ringOf(48, a => round(1.072, a, .058)).filter((_, i) => i % 16 < 13)));
  wheelB.add(copies(arcPlate(.80, .895, 0, fifth, .03), M.brass, turnedTo(5, .085)));
  wheelB.add(copies(new THREE.SphereGeometry(.020, 10, 8), glow(1, 3.2), ringOf(5, a => round(.848, a, .10), .86)));

  // ── the frame: three arms from the bezel to the lens ring ─────────────────
  const frame = layer(1.65, .6);
  const ring = new THREE.Mesh(turned([[.505, -.02], [.505, .22], [.535, .275], [.60, .285], [.655, .27], [.69, .22], [.69, .04]], 128), M.steel); frame.add(ring);
  const armGeo = boxed([[-.30, -.052], [-.24, -.075], [.24, -.040], [.30, -.040], [.30, .040], [.24, .040], [-.24, .075], [-.30, .052]], .055, .016);
  frame.add(copies(armGeo, M.steel, ringOf(3, a => at(Math.cos(a)*.90, Math.sin(a)*.90, .185, 0, 0, a + Math.PI), .25)));
  frame.add(copies(boxed([[-.17, -.008], [.17, -.008], [.17, .008], [-.17, .008]], .004, .002), glow(1, 2.6), ringOf(3, a => round(.89, a, .262), .25)));
  frame.add(copies(screwGeo, M.brass, ringOf(3, a => round(1.15, a, .268), .25)), copies(screwGeo, M.steel, ringOf(9, a => round(.63, a, .292), .25)));
  const ringGlow = new THREE.Mesh(new THREE.TorusGeometry(.508, .011, 8, 128), glow(1, 2.6)); ringGlow.position.z = .222; frame.add(ringGlow);

  // ── the well, the plasma and the glass ───────────────────────────────────
  const well = layer(2.05, 0);
  const boardMat = new THREE.ShaderMaterial({uniforms: U,
    vertexShader: `varying vec3 vP, vV; void main(){ vP = position; vec4 mv = modelViewMatrix*vec4(position, 1.); vV = (inverse(mat3(modelViewMatrix))*(-mv.xyz)); gl_Position = projectionMatrix*mv; }`,
    fragmentShader: RING + `varying vec3 vP, vV;
      float ln(float d, float w){ return exp(-d*d/(w*w)); }
      void main(){
        vec3 V = normalize(vV); vec2 sl = V.xy/max(V.z, .35); vec3 col = vec3(0.);
        for (int i = 0; i < 6; i++) {                               // six floors down, each a ring of light
          float fi = float(i), dz = fi*.075; vec2 p = vP.xy - sl*dz;
          float r = length(p), a = atan(p.y, p.x), dir = mod(fi, 2.) < .5 ? 1. : -1.;
          float R = .47 - fi*.052, k = 3. + fi;
          float dash = smoothstep(-.25, .15, sin(a*k + dir*(uTime*(.5 + .25*fi) + uPhase*5.)));
          col += uColor*ln(r - R, .011 + .002*fi)*(.35 + 1.7*dash)*exp(-fi*.16);
          col += uColor*ln(r - R, .045)*.10;
          float sp = sin(a*3. - r*16. + uTime*(1.6 + 2.*uEnergy) + fi*1.05);
          col += uColor*pow(.5 + .5*sp, 5.)*smoothstep(R, .1, r)*.16;
        }
        float r = length(vP.xy);
        col += uColor*exp(-r*r*16.)*(.5 + 1.2*uAmp);
        gl_FragColor = vec4(col*uBoot*uGlow, 1.);
      }`});
  const board = new THREE.Mesh(new THREE.CircleGeometry(.52, 72), boardMat); board.position.z = .03; well.add(board);
  const plasmaMat = FX.plasma(THREE), coronaMat = FX.corona(THREE), shaders = [plasmaMat, coronaMat];
  const core = new THREE.Mesh(new THREE.SphereGeometry(.24, 40, 28), plasmaMat); core.position.z = .12; spin.add(core);
  const heart = new THREE.Mesh(new THREE.SphereGeometry(.1, 20, 16), new THREE.MeshBasicMaterial({color: new THREE.Color(1, 1, 1).multiplyScalar(2.6)})); heart.position.z = .2; spin.add(heart);
  const flare = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), coronaMat); flare.position.z = .5; flare.renderOrder = 5; rig.add(flare);
  const glass = new THREE.Mesh((() => { const g = new THREE.SphereGeometry(.92, 48, 16, 0, TAU, 0, Math.asin(.505/.92)); g.rotateX(Math.PI/2); g.translate(0, 0, .235 - .92*Math.cos(Math.asin(.505/.92))); return g; })(),
    new THREE.MeshStandardMaterial(FX.additive(THREE, {color: 0x5a6570, metalness: 1, roughness: .06, envMapIntensity: .55})));
  glass.material.onBeforeCompile = sh => { sh.fragmentShader = sh.fragmentShader.replace('#include <tonemapping_fragment>',
    'gl_FragColor.rgb = .42*gl_FragColor.rgb/(.42 + max(gl_FragColor.r, max(gl_FragColor.g, gl_FragColor.b)));'); };     // a sheen, never a glare
  glass.renderOrder = 4; well.add(glass);

  // ── light in the air ─────────────────────────────────────────────────────
  const halo = sprite(5, .2, color); halo.position.z = -.9; rig.add(halo);
  const motes = FX.Particles(THREE, {count: 130, mode: 'inflow', r0: .3, r1: 2.5, size: 20}); shaders.push(motes.mat); rig.add(motes.points);
  // two rings that lie flat round the housing and swing up like a gyroscope
  // while Jarvis is thinking
  const gyros = [[2.27, [1, .25, 0], 1], [2.42, [.2, 1, 0], -.8]].map(([r, axis, w]) => {
    const g = new THREE.Group(), m = glow(.5, 1.7); rig.add(g);
    g.add(new THREE.Mesh(new THREE.TorusGeometry(r, .009*line, 6, 180), m));
    g.add(copies(new THREE.SphereGeometry(small ? .05 : .032, 10, 8), glow(1, 2.6), ringOf(3, a => round(r, a))));
    return {g, m, w, axis: new THREE.Vector3(...axis).normalize(), a: 0}; });

  // discharges from the lens ring out to a coil, and the wave a wake-up sends
  const quadVS = `varying vec2 vP; void main(){ vP = position.xy; gl_Position = projectionMatrix*modelViewMatrix*vec4(position, 1.); }`;
  const boltU = Object.assign({uA: {value: new THREE.Vector3()}, uK: {value: new THREE.Vector3()}, uS: {value: 0}}, U);
  const bolts = new THREE.Mesh(new THREE.RingGeometry(.66, 1.62, 96, 1), new THREE.ShaderMaterial(FX.additive(THREE, {uniforms: boltU, vertexShader: quadVS,
    fragmentShader: `uniform vec3 uA, uK, uColor; uniform float uS; varying vec2 vP;
      float h(float n){ return fract(sin(n*91.7)*43758.5453); }
      float n1(float x){ float i = floor(x), f = fract(x); return mix(h(i), h(i + 1.), f) - .5; }
      float bolt(float a, float r, float at, float k, float s){
        float d = mod(a - at + 3.14159265, 6.2831853) - 3.14159265, u = (r - .66)/.96, env = sin(3.14159*u);
        float path = (n1(r*13. + s)*.34 + n1(r*37. + s*3.)*.13)*env;
        d = abs(d - path)*r; return k*(exp(-d*d/.00010)*2.4 + exp(-d/.035)*.35)*smoothstep(0., .06, u)*smoothstep(1., .94, u); }
      void main(){ float r = length(vP), a = atan(vP.y, vP.x);
        float v = bolt(a, r, uA.x, uK.x, uS) + bolt(a, r, uA.y, uK.y, uS + 7.) + bolt(a, r, uA.z, uK.z, uS + 19.);
        gl_FragColor = vec4((mix(uColor, vec3(1.), .45))*v, 0.); }`})));
  bolts.position.z = .30; bolts.renderOrder = 6; spin.add(bolts);
  const waveU = {uColor: U.uColor, uW: {value: 1}};
  const wave = new THREE.Mesh(new THREE.PlaneGeometry(6.4, 6.4), new THREE.ShaderMaterial(FX.additive(THREE, {uniforms: waveU, depthTest: false, vertexShader: quadVS,
    fragmentShader: `uniform float uW; uniform vec3 uColor; varying vec2 vP;
      void main(){ float r = length(vP), e = 1. - pow(1. - uW, 2.2), R = .5 + 2.5*e, d = r - R;
        float v = exp(-d*d/.0012)*1.1 + (d < 0. ? exp(d*5.)*.22 : 0.); if (v < .004) discard;
        gl_FragColor = vec4(uColor*v*pow(1. - uW, 1.5), 0.); }`})));
  wave.renderOrder = 7; rig.add(wave);

  // the shield: a skin raises it by setting uShield and showing it
  const shieldU = {uTime: U.uTime, uColor: U.uColor, uShield: {value: 0}, uLevel: U.uLevel};
  const shield = new THREE.Mesh(new THREE.SphereGeometry(2.3, 48, 32), new THREE.ShaderMaterial(FX.additive(THREE, {uniforms: shieldU,
    vertexShader: `varying vec3 vN, vV, vP; void main(){ vP = normalize(position); vec4 mv = modelViewMatrix*vec4(position, 1.); vN = normalMatrix*normal; vV = -mv.xyz; gl_Position = projectionMatrix*mv; }`,
    fragmentShader: `uniform float uTime, uShield; uniform vec3 uColor; varying vec3 vN, vV, vP;
      void main(){ float f = pow(1. - abs(dot(normalize(vN), normalize(vV))), 4.);
        float b = smoothstep(.8, 1., sin(vP.y*9. - uTime*2.));
        gl_FragColor = vec4(uColor*f*(.5 + b)*uShield, 0.); }`})));
  shield.renderOrder = 5; if (opts.shield !== false) rig.add(shield);

  // ── coming together and apart ────────────────────────────────────────────
  // `apart` runs 0 to 1; each layer leaves and returns a little after the one
  // before it, turning as it goes.
  let bootT = 1, asm = null, lit0 = 1, held = 0;
  const boot = () => { bootT = 0; };
  const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
  const inOut = x => x < .5 ? 4*x*x*x : 1 - Math.pow(-2*x + 2, 3)/2;
  const settle = x => 1 + 2.4*Math.pow(x - 1, 3) + 1.4*Math.pow(x - 1, 2);         // lands with a small click
  const assemble = (dur = 3.6) => { asm = {t: 0, t0: null, dur}; };
  const asmPhase = () => asm ? asm.t/asm.dur : -1;
  function apartAt(i, n) {
    const lag = i/n*.10;
    if (asm) { const u = asm.t/asm.dur; return u < .5 ? inOut(clamp((u - lag)/.24)) : 1 - settle(clamp((u - .60 - (.10 - lag))/.28)); }
    if (held > 0) return inOut(clamp(held*1.25 - lag*2.5));
    if (bootT < 1) return .55*(1 - settle(clamp((bootT - (.10 - lag)*1.6)/.62)));
    return 0;
  }
  const pull = k => { held = k > .002 ? clamp(k) : 0; };
  const asmK = () => asm || held ? apartAt(layers.length/2, layers.length) : 0;
  let moved = true;
  function place(t) {
    const live = asm || bootT < 1 || held;
    if (!live && !moved) return;
    moved = !!live;
    layers.forEach((L, i) => { const k = apartAt(i, layers.length);
      L.g.position.z = L.dz*k; L.g.rotation.z = L.turn*k*2.2; L.g.scale.set(1 + L.open*k, 1 + L.open*k, 1); });
    const k = apartAt(layers.length, layers.length); core.position.z = .12 + 2.05*k; heart.position.z = .2 + 2.05*k; flare.position.z = .5 + 2.05*k;
  }

  let think = 0, nextBolt = 1, phase = 0;
  const unturn = new THREE.Quaternion(), facing = new THREE.Vector3();
  function update(t, dt, s) {
    const {color, energy, level, amp} = s;
    if (bootT < 1) bootT = Math.min(1, bootT + (s.real || dt)/2.2);
    if (asm) { if (asm.t0 === null) asm.t0 = t; asm.t = t - asm.t0; if (asm.t >= asm.dur) asm = null; }   // wall clock: same length on any GPU
    const b = bootT < 1 ? clamp((bootT - .30)/.6) : 1, bootE = b*b*(3 - 2*b);
    phase += (.07 + .42*energy*energy + .5*level)*dt;          // added up, so a change of pace never jumps
    U.uTime.value = t % 1000; U.uPhase.value = phase % 2; U.uEnergy.value = energy; U.uLevel.value = level; U.uAmp.value = amp; U.uBoot.value = bootE;
    // it breathes at rest, and catches like an old tube while it starts
    const strike = bootT < 1 && bootT > .3 && bootT < .6 ? (Math.sin(t*71) > -.3 ? 1 : .35) : 1;
    lit0 += ((s.glow ?? (s.dim ? .22 : 1)) - lit0)*(1 - Math.pow(.05, dt));
    U.uGlow.value = lit0*strike*(.94 + .06*Math.sin(t*1.7) + .25*level); U.uColor.value.copy(color);
    for (const [m, gain] of colored) m.color.copy(color).multiplyScalar(gain*U.uGlow.value);
    for (const m of shaders) { const u = m.uniforms; u.uTime.value = t % 1000; u.uColor.value.copy(color); u.uAmp.value = amp; }

    spin.rotation.z += (.035 + .10*energy)*dt;
    wheelA.rotation.z += (.22 + 1.1*energy + 1.6*level + (1 - bootE)*5)*dt;
    wheelB.rotation.z -= (.34 + 1.5*energy + 2.2*level + (1 - bootE)*7)*dt;

    // light in the air belongs to the view, not to the turning machine
    unturn.copy(rig.quaternion).invert(); halo.position.set(0, 0, -.9).applyQuaternion(unturn); flare.quaternion.copy(unturn);
    rear.visible = facing.set(0, 0, 1).applyQuaternion(rig.quaternion).z < .35;

    const shimmer = .05*Math.sin(t*13.1) + .03*Math.sin(t*7.3 + 1.7) + .025*Math.sin(t*23.7), on = Math.max(.001, bootE)*(.55 + .45*lit0);
    core.scale.setScalar(on*(.66 + .04*Math.sin(t*2.2) + .30*level + shimmer*amp)); heart.scale.setScalar(on*(.42 + .60*amp + shimmer*.5));
    coronaMat.uniforms.uScale.value = 1.25 + 1.35*amp + .08*Math.sin(t*1.7); coronaMat.uniforms.uGain.value = (.20 + .60*amp)*bootE*lit0;
    halo.material.color.copy(color); halo.scale.setScalar(5.0 + 1.6*amp); halo.material.opacity = (.10 + .22*amp)*bootE*lit0;
    motes.mat.uniforms.uOpacity.value = (.25 + .8*amp)*bootE*lit0; motes.points.visible = amp > .12;

    think += ((s.think ? 1 : 0) - think)*(1 - Math.pow(.06, dt));
    gyros.forEach(g => { g.a += g.w*(.25 + 2.3*think)*dt; const full = Math.round(g.a/Math.PI)*Math.PI;
      if (!s.think) g.a += (full - g.a)*(1 - Math.pow(.12, dt));                 // lie flat again, the short way
      g.g.setRotationFromAxisAngle(g.axis, g.a*Math.min(1, think*1.5)); g.g.scale.setScalar(.94 + .06*think);
      g.m.opacity = (.12 + .85*think)*bootE; g.g.visible = think > .01; });

    // discharges: rare at rest, a storm while it speaks or thinks
    const K = boltU.uK.value; K.multiplyScalar(Math.pow(.0006, dt));
    if (t > nextBolt && bootE > .9 && !asm && !s.dim) { nextBolt = t + .12 + Math.random()*(3.2 - 2.9*Math.min(1, amp + think*.6));
      const j = ['x', 'y', 'z'][Math.random()*3 | 0]; K[j] = .5 + .6*Math.min(1, amp + .2); boltU.uA.value[j] = (Math.random()*N_COILS | 0)/N_COILS*TAU; }
    if (nextBolt > t + 4) nextBolt = t + 1;
    boltU.uS.value = Math.floor(t*28)*1.7 % 97; bolts.visible = K.x + K.y + K.z > .02;
    waveU.uW.value = clamp(s.waveT); wave.visible = s.waveT < 1;

    shieldU.uShield.value = 0; shield.visible = false;
    place(t);
  }

  function setParts(parts) {
    for (const [part, hex] of Object.entries(parts || {})) if (PARTS[part]) { const c = partCol(part, hex); for (const m of PARTS[part]) m.color.copy(c); }
  }

  // handles for plugins (orb skins, the music visualiser): they may hide or
  // add things, never rebuild the reactor
  const parts = {bolts, spin, core, heart, flare, halo, blades: rotB, ring: frame, ringGlow, gyros, motes, wave, segMats: [], boardMat,
    plasmaMat, coronaMat, PARTS, vringU, shieldU, layers};
  return {update, setParts, boot, colored, sprite, glowTex, spin, DEFAULTS, shield, vring, parts, assemble, asmK, asmPhase, pull};
}

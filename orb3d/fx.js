// Shared GPU effects for the orb, the hub and the icon.
//
//   FX.Bloom        HDR scene -> soft-threshold -> mip-chain blur -> ACES
//                   composite. Alpha-aware, so the orb's transparent window
//                   gets real light spilling over the desktop.
//   FX.studioEnv    a procedural softbox room baked to a PMREM, so metal
//                   has something to reflect.
//   FX.hudMaterial  every instrument ring (ticks, dashes, chase segments,
//                   sweep, voice bars) as ONE fragment shader on ONE quad.
//   FX.plasma / FX.corona / FX.flow / FX.Particles
//                   animated in shaders from a time uniform -- no per-frame
//                   JavaScript loops, so detail costs GPU only.
const FX = (() => {
  const TAU = Math.PI * 2;
  const quadVS = `varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;

  // Glow materials add light but never alpha: the composite derives the
  // orb window's alpha from brightness, so a black pixel stays see-through.
  const ADD = {transparent: true, depthWrite: false, blending: 5 /* CustomBlending */,
    blendEquation: 100 /* Add */, blendSrc: 201 /* One */, blendDst: 201,
    blendSrcAlpha: 200 /* Zero */, blendDstAlpha: 201};
  const additive = (THREE, o) => Object.assign({}, ADD, {blending: THREE.CustomBlending,
    blendEquation: THREE.AddEquation, blendSrc: THREE.OneFactor, blendDst: THREE.OneFactor,
    blendSrcAlpha: THREE.ZeroFactor, blendDstAlpha: THREE.OneFactor, premultipliedAlpha: true}, o);

  const lin = (THREE, hex) => new THREE.Color(hex).convertSRGBToLinear();

  // ── bloom ────────────────────────────────────────────────────────────────
  function Bloom(THREE, renderer, opts = {}) {
    const alpha = !!opts.alpha, LEVELS = opts.levels || 5;
    const gl2 = renderer.capabilities.isWebGL2;
    const floatOK = gl2 ? renderer.extensions.has('EXT_color_buffer_float') || renderer.extensions.has('EXT_color_buffer_half_float')
                        : renderer.extensions.has('OES_texture_half_float');
    const type = floatOK ? THREE.HalfFloatType : THREE.UnsignedByteType;
    const rtOpts = {type, format: THREE.RGBAFormat, minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, stencilBuffer: false};
    let sceneRT;
    if (gl2 && THREE.WebGLMultisampleRenderTarget && opts.msaa !== false) {
      sceneRT = new THREE.WebGLMultisampleRenderTarget(2, 2, Object.assign({depthBuffer: true}, rtOpts));
      sceneRT.samples = opts.samples || 2;
    } else sceneRT = new THREE.WebGLRenderTarget(2, 2, Object.assign({depthBuffer: true}, rtOpts));
    const down = [], up = [];
    for (let i = 0; i < LEVELS; i++) down.push(new THREE.WebGLRenderTarget(2, 2, Object.assign({depthBuffer: false}, rtOpts)));
    for (let i = 0; i < LEVELS - 1; i++) up.push(new THREE.WebGLRenderTarget(2, 2, Object.assign({depthBuffer: false}, rtOpts)));

    const cam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2)); quad.frustumCulled = false;
    const qs = new THREE.Scene(); qs.add(quad);
    const M = (fs, uniforms) => new THREE.ShaderMaterial({uniforms, vertexShader: quadVS, fragmentShader: fs, depthTest: false, depthWrite: false});

    const prefilter = M(`uniform sampler2D tex; uniform vec2 texel; uniform float threshold, knee; varying vec2 vUv;
      void main(){
        vec3 c = texture2D(tex, vUv + texel*vec2(-1.,-1.)).rgb + texture2D(tex, vUv + texel*vec2(1.,-1.)).rgb
               + texture2D(tex, vUv + texel*vec2(-1.,1.)).rgb + texture2D(tex, vUv + texel*vec2(1.,1.)).rgb;
        c *= 0.25; c = min(c, vec3(24.));
        float br = max(c.r, max(c.g, c.b));
        float soft = clamp(br - threshold + knee, 0., 2.*knee); soft = soft*soft/(4.*knee + 1e-4);
        gl_FragColor = vec4(c * max(soft, br - threshold) / max(br, 1e-4), 1.);
      }`, {tex: {value: null}, texel: {value: new THREE.Vector2()}, threshold: {value: opts.threshold ?? 0.85}, knee: {value: 0.45}});
    const downM = M(`uniform sampler2D tex; uniform vec2 texel; varying vec2 vUv;
      void main(){
        vec3 c = texture2D(tex, vUv).rgb * 0.5;
        c += (texture2D(tex, vUv + texel*vec2(-1.,-1.)).rgb + texture2D(tex, vUv + texel*vec2(1.,-1.)).rgb
            + texture2D(tex, vUv + texel*vec2(-1.,1.)).rgb + texture2D(tex, vUv + texel*vec2(1.,1.)).rgb) * 0.125;
        gl_FragColor = vec4(c, 1.);
      }`, {tex: {value: null}, texel: {value: new THREE.Vector2()}});
    const upM = M(`uniform sampler2D low, high; uniform vec2 texel; uniform float spread; varying vec2 vUv;
      void main(){
        vec2 t = texel * spread;
        vec3 s = texture2D(low, vUv).rgb * 4.;
        s += (texture2D(low, vUv + vec2(t.x,0.)).rgb + texture2D(low, vUv - vec2(t.x,0.)).rgb
            + texture2D(low, vUv + vec2(0.,t.y)).rgb + texture2D(low, vUv - vec2(0.,t.y)).rgb) * 2.;
        s += texture2D(low, vUv + t).rgb + texture2D(low, vUv - t).rgb
           + texture2D(low, vUv + vec2(t.x,-t.y)).rgb + texture2D(low, vUv + vec2(-t.x,t.y)).rgb;
        gl_FragColor = vec4(texture2D(high, vUv).rgb + s / 16., 1.);
      }`, {low: {value: null}, high: {value: null}, texel: {value: new THREE.Vector2()}, spread: {value: 1.0}});
    // streak: an anamorphic lens flare -- the bright cores smeared sideways,
    // read from a quarter-res mip so it is 12 cheap taps, not another pass.
    // rays: light shafts -- the quarter-res bright pass smeared toward the
    //       core (rayCenter), so light pours out between struts and blades.
    //       12 taps of a small texture; no extra pass.
    // ca:   lens fringing toward the frame edge (opaque views only).
    // grain: a breath of film grain (opaque views only).
    const comp = M(`uniform sampler2D scene, bloom, streakTex; uniform float strength, exposure, alphaMode, time, streak;
      uniform float rays, ca, grain; uniform vec2 rayCenter;
      uniform vec2 streakTexel; varying vec2 vUv;
      vec3 aces(vec3 x){ return clamp((x*(2.51*x + .03)) / (x*(2.43*x + .59) + .14), 0., 1.); }
      vec3 srgb(vec3 c){ return mix(c*12.92, 1.055*pow(c, vec3(1./2.4)) - .055, step(.0031308, c)); }
      float hash(vec2 p){ return fract(sin(dot(p, vec2(12.9898, 78.233)) + time) * 43758.5453); }
      void main(){
        vec4 s = texture2D(scene, vUv);
        if (ca > 0. && alphaMode < .5) {
          vec2 off = (vUv - .5) * dot(vUv - .5, vUv - .5) * ca;
          s.r = texture2D(scene, vUv + off).r; s.b = texture2D(scene, vUv - off).b;
        }
        vec3 b = texture2D(bloom, vUv).rgb;
        vec3 ry = vec3(0.);
        if (rays > 0.) {
          vec2 dir = (vUv - rayCenter) * (.55 / 12.);
          vec2 uv = vUv; float w = 1.;
          for (int i = 0; i < 12; i++) { uv -= dir; ry += texture2D(streakTex, uv).rgb * w; w *= .87; }
          float fall = smoothstep(.75, .05, length((vUv - rayCenter) * vec2(1., .9)));
          ry *= rays * .085 * fall;
        }
        vec3 st = vec3(0.);
        if (streak > 0.) {
          for (int i = 1; i <= 6; i++) { float fi = float(i), w = exp(-fi*.42);
            vec2 o = vec2(fi*fi*streakTexel.x*1.6, 0.);
            st += (texture2D(streakTex, vUv + o).rgb + texture2D(streakTex, vUv - o).rgb) * w; }
          st *= vec3(.62, .85, 1.25) * streak * .32;
        }
        vec3 col = srgb(aces((s.rgb + b*strength + st + ry) * exposure));
        col += (hash(vUv*913.) - .5) / 255.;                     // dither: no banding in the glow
        if (grain > 0. && alphaMode < .5) col += (hash(vUv*571. + 3.1) - .5) * grain * (.6 + .4*(1. - dot(col, vec3(.33))));
        float a = 1.;
        if (alphaMode > .5) {
          a = clamp(max(s.a, max(col.r, max(col.g, col.b)) * 1.15), 0., 1.);
          // a transparent window has hard square edges; light must fade before them
          float e = smoothstep(1.0, .80, length(vUv*2. - 1.));
          col *= e; a *= e;
        }
        gl_FragColor = vec4(col, a);
      }`, {scene: {value: null}, bloom: {value: null}, strength: {value: opts.strength ?? 0.9}, exposure: {value: opts.exposure ?? 1.0},
           alphaMode: {value: alpha ? 1 : 0}, time: {value: 0}, streak: {value: opts.streak || 0},
           rays: {value: opts.rays || 0}, ca: {value: opts.ca || 0}, grain: {value: opts.grain || 0},
           rayCenter: {value: new THREE.Vector2(.5, .5)},
           streakTex: {value: null}, streakTexel: {value: new THREE.Vector2()}});

    let W = 2, H = 2;
    const size = new THREE.Vector2();
    function setSize() {
      renderer.getDrawingBufferSize(size); W = Math.max(2, size.x | 0); H = Math.max(2, size.y | 0);
      sceneRT.setSize(W, H);
      let w = W >> 1, h = H >> 1;
      for (let i = 0; i < LEVELS; i++) { down[i].setSize(Math.max(1, w), Math.max(1, h)); if (i < LEVELS - 1) up[i].setSize(Math.max(1, w), Math.max(1, h)); w >>= 1; h >>= 1; }
    }
    function pass(mat, target) { quad.material = mat; renderer.setRenderTarget(target); renderer.render(qs, cam); }
    function render(scene, camera) {
      const tm = renderer.toneMapping, enc = renderer.outputEncoding;
      renderer.toneMapping = THREE.NoToneMapping; renderer.outputEncoding = THREE.LinearEncoding;
      renderer.setRenderTarget(sceneRT); renderer.clear(); renderer.render(scene, camera);
      prefilter.uniforms.tex.value = sceneRT.texture; prefilter.uniforms.texel.value.set(1 / W, 1 / H); pass(prefilter, down[0]);
      for (let i = 1; i < LEVELS; i++) {
        downM.uniforms.tex.value = down[i - 1].texture;
        downM.uniforms.texel.value.set(1 / down[i - 1].width, 1 / down[i - 1].height); pass(downM, down[i]);
      }
      let low = down[LEVELS - 1];
      for (let i = LEVELS - 2; i >= 0; i--) {
        upM.uniforms.low.value = low.texture; upM.uniforms.high.value = down[i].texture;
        upM.uniforms.texel.value.set(1 / low.width, 1 / low.height); pass(upM, up[i]); low = up[i];
      }
      comp.uniforms.scene.value = sceneRT.texture; comp.uniforms.bloom.value = low.texture;
      const sk = down[Math.min(1, LEVELS - 1)]; comp.uniforms.streakTex.value = sk.texture;
      comp.uniforms.streakTexel.value.set(1 / sk.width, 1 / sk.height);
      comp.uniforms.time.value = (performance.now() % 1000) / 1000;
      pass(comp, null);
      renderer.toneMapping = tm; renderer.outputEncoding = enc;
    }
    setSize();
    return {render, setSize, uniforms: comp.uniforms, threshold: prefilter.uniforms.threshold};
  }

  // ── studio environment ─────────────────────────────────────────────────
  // A dark room with softboxes: a broad key overhead, a cool strip left, a
  // warm kicker right, a rim behind. Baked once; metal reads as metal.
  function studioEnv(THREE, renderer, tint = 0x00d4ff) {
    const s = new THREE.Scene();
    s.add(new THREE.Mesh(new THREE.SphereGeometry(30, 32, 16), new THREE.ShaderMaterial({
      side: THREE.BackSide, uniforms: {tint: {value: lin(THREE, tint)}},
      vertexShader: `varying vec3 vD; void main(){ vD = normalize(position); gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
      fragmentShader: `uniform vec3 tint; varying vec3 vD; void main(){
        float y = vD.y; vec3 c = mix(vec3(.004,.006,.009), vec3(.03,.035,.045), smoothstep(-.2, .9, y));
        c += tint * .025 * exp(-abs(y)*6.);                     // a coloured horizon line
        gl_FragColor = linearToOutputTexel(vec4(c, 1.)); }`})));
    const box = (w, h, pos, col, k) => {
      const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({color: new THREE.Color(col).multiplyScalar(k), side: THREE.DoubleSide}));
      m.position.set(...pos); m.lookAt(0, 0, 0); s.add(m);
    };
    box(14, 4, [0, 12, 8], 0xffffff, 5.0);
    box(2.5, 16, [-13, 1, 4], 0x9fc8ff, 3.2);
    box(2, 12, [13, 0, -2], 0xffd2a8, 2.4);
    box(18, 1.4, [0, -3, -14], 0xffffff, 2.0);
    box(3, 3, [5, -8, 9], lin(THREE, tint).getHex(), 2.5);
    const pm = new THREE.PMREMGenerator(renderer);
    const tex = pm.fromScene(s, 0.03).texture; pm.dispose();
    return tex;
  }

  // ── instrument rings ──────────────────────────────────────────────────
  // uVar picks a layout so two stacked planes never look identical.
  const hudFS = `
    uniform float uTime, uEnergy, uLevel, uAlpha, uBoot, uVar, uInner, uClean, uMode, uProg;
    uniform vec3 uColor, uHot;
    varying vec2 vUv;
    #define TAU 6.28318530718
    float band(float r, float r0, float hw, float aa){ return 1. - smoothstep(hw - aa, hw + aa, abs(r - r0)); }
    float tick(float a, float n, float w, float aaA){ float f = a / TAU * n; float d = abs(fract(f + .5) - .5); float aw = aaA * n / TAU; return 1. - smoothstep(w - aw, w + aw, d); }
    float arc(float a, float s, float len, float aaA){ float x = mod(a - s, TAU); return smoothstep(0., aaA*2., x) * (1. - smoothstep(len - aaA*2., len, x)); }
    float h1(float n){ return fract(sin(n*127.1) * 43758.5453); }
    void main(){
      vec2 p = vUv * 2. - 1.;
      float r = length(p);
      if (r > 1. || r < uInner) discard;
      float a = atan(p.y, p.x) + 3.14159265;
      float aa = fwidth(r) * .9 + 1e-5, aaA = aa / max(r, 1e-3);
      float t = uTime, e = uEnergy, V = uVar;
      float reveal = arc(a, 0., uBoot * TAU + .001, .02) * smoothstep(0., .25, uBoot);
      // map the free band [uInner, 1] to [0, 1] so layouts scale with the plane
      float q = (r - uInner) / (1. - uInner);
      float qa = aa / (1. - uInner);
      if (uClean > .5) {
        // The clean instrument: ONE hairline ring that says what JARVIS is doing and
        // nothing else. Idle: faint. Listening: an arc, centred on the top, as long as
        // the voice is loud. Thinking: a comet running round. Speaking: the whole ring
        // brightens with the voice. A task with progress: the ring fills clockwise.
        float ang = mod(1.5707963 - atan(p.y, p.x), TAU);
        float ring = band(q, .5, .0065 + .004*step(.5, uMode), qa);
        float d = min(ang, TAU - ang), len = (.03 + .97*uLevel) * TAU * .5;
        float lis = smoothstep(len + aaA*2., len - aaA*2., d);
        float hd = mod(t * 3.14159265 - ang, TAU);
        float comet = exp(-hd * 2.6);
        float lit = uMode < .5 ? .16 : uMode < 1.5 ? .16 + 1.2*lis : uMode < 2.5 ? .16 + 1.4*comet : .5 + 1.2*uLevel;
        if (uProg >= 0.) lit = .16 + 1.2*smoothstep(uProg*TAU + aaA*2., uProg*TAU - aaA*2., ang);
        gl_FragColor = vec4(uColor * ring * lit * uAlpha * reveal, 0.);
        return;
      }
      float v = 0., hot = 0.;
      // 1. inner hairline
      v += band(q, .02, .004, qa) * .55;
      // 2. twelve major ticks, slow drift
      float rot1 = t * (.03 + .22*e) * (V > .5 ? -1. : 1.);
      v += band(q, .17, .065, qa) * tick(a + rot1, 12., .012, aaA) * 1.1;
      // 4. chase segments (a data readout)
      float nS = V > .5 ? 36. : 60.;
      float idx = floor(a / TAU * nS);
      float ch = fract(idx / nS - t * (.12 + .45*e));
      float lit = .12 + .95 * pow(1. - ch, 7.) + .35 * uLevel * h1(idx + floor(t*12.));
      v += band(q, .44, .035, qa) * tick(a, nS, .36, aaA) * lit;
      // 5. bracket arcs
      float rb = t * (.18 + .5*e);
      float br = arc(a, rb, .55, aaA) + arc(a, rb + TAU/3., .55, aaA) + arc(a, rb + 2.*TAU/3., .55, aaA);
      v += band(q, .58, .014, qa) * br * 1.2;
      hot += band(q, .64, .009, qa) * arc(a, -t*(.4 + 1.2*e), 1.0, aaA) * 1.2;   // the orange scanner
      // 6. radar sweep wedge
      float sw = mod(a - t * (.5 + 1.3*e), TAU);
      v += exp(-sw * 3.2) * smoothstep(.05, .1, q) * (1. - smoothstep(.62, .7, q)) * (.22 + .25*e);
      // 7. voice bars
      float nb = 120.;
      float bi = floor(a / TAU * nb);
      float lvl = uLevel * (.35 + .65 * h1(bi + floor(t * 20.))) + .04 + .03 * sin(t*2. + bi*.3);
      v += tick(a, nb, .22, aaA) * step(.74, q) * (1. - smoothstep(.74 + lvl*.22 - qa, .74 + lvl*.22 + qa, q)) * .95 * smoothstep(.02, .12, uLevel);
      vec3 col = uColor * v + uHot * hot;
      gl_FragColor = vec4(col * uAlpha * reveal, 0.);
    }`;
  function hudMaterial(THREE, o = {}) {
    return new THREE.ShaderMaterial(additive(THREE, {
      uniforms: {uTime: {value: 0}, uEnergy: {value: .4}, uLevel: {value: 0}, uAlpha: {value: o.alpha ?? 1}, uBoot: {value: 1}, uClean: {value: 0}, uMode: {value: 0}, uProg: {value: -1},
        uVar: {value: o.variant || 0}, uInner: {value: o.inner ?? .55}, uColor: {value: new THREE.Color(0x00d4ff)}, uHot: {value: lin(THREE, 0xff6b00)}},
      vertexShader: `varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.); }`,
      fragmentShader: hudFS, extensions: {derivatives: true}, side: THREE.DoubleSide}));
  }

  // ── noise shared by the plasma shaders ───────────────────────────────────
  const NOISE = `
    float hash3(vec3 p){ p = fract(p*.3183099 + .1); p *= 17.; return fract(p.x*p.y*p.z*(p.x+p.y+p.z)); }
    float vnoise(vec3 x){ vec3 i = floor(x), f = fract(x); f = f*f*(3. - 2.*f);
      return mix(mix(mix(hash3(i), hash3(i+vec3(1,0,0)), f.x), mix(hash3(i+vec3(0,1,0)), hash3(i+vec3(1,1,0)), f.x), f.y),
                 mix(mix(hash3(i+vec3(0,0,1)), hash3(i+vec3(1,0,1)), f.x), mix(hash3(i+vec3(0,1,1)), hash3(i+vec3(1,1,1)), f.x), f.y), f.z); }
    float fbm(vec3 p){ float v = 0., a = .5; for (int i = 0; i < 4; i++){ v += a*vnoise(p); p *= 2.03; a *= .5; } return v; }`;

  // The core: a ball of churning plasma, white where it faces you.
  function plasma(THREE) {
    return new THREE.ShaderMaterial({
      uniforms: {uTime: {value: 0}, uAmp: {value: 0}, uColor: {value: new THREE.Color(0x00d4ff)}},
      vertexShader: `varying vec3 vN, vV, vP; void main(){ vP = position; vec4 mv = modelViewMatrix*vec4(position,1.); vV = -mv.xyz; vN = normalMatrix*normal; gl_Position = projectionMatrix*mv; }`,
      fragmentShader: NOISE + `
        uniform float uTime, uAmp; uniform vec3 uColor; varying vec3 vN, vV, vP;
        void main(){
          vec3 N = normalize(vN), V = normalize(vV);
          float facing = abs(dot(N, V));
          float n = fbm(vP*5.5 + vec3(0., 0., uTime*.8));
          float m = fbm(vP*11. - vec3(uTime*1.3, uTime*.6, 0.));
          float fil = pow(1. - abs(n - m), 6.);                    // bright filaments where the fields meet
          vec3 col = uColor * (.7 + 2.6*fil + 1.2*pow(1. - facing, 2.)) + vec3(1.) * pow(facing, 6.) * (1.2 + 2.5*uAmp);
          gl_FragColor = vec4(col * (1. + .8*uAmp), 1.);
        }`});
  }

  // A camera-facing flare: soft glow plus slowly turning rays.
  function corona(THREE) {
    return new THREE.ShaderMaterial(additive(THREE, {
      uniforms: {uTime: {value: 0}, uAmp: {value: 0}, uScale: {value: 2.4}, uColor: {value: new THREE.Color(0x00d4ff)}, uGain: {value: 1}},
      vertexShader: `uniform float uScale; varying vec2 vUv; void main(){ vUv = uv; vec4 mv = modelViewMatrix*vec4(0.,0.,0.,1.); mv.xy += position.xy*uScale; gl_Position = projectionMatrix*mv; }`,
      fragmentShader: `uniform float uTime, uAmp, uGain; uniform vec3 uColor; varying vec2 vUv;
        void main(){
          vec2 p = vUv*2. - 1.; float r = length(p); float a = atan(p.y, p.x);
          float ray = .5 + .5*sin(a*14. + sin(a*5. + uTime*1.3)*2. + uTime*.7);
          ray *= .55 + .45*sin(a*23. - uTime*1.1 + sin(a*3. - uTime)*1.5);
          float rays = pow(ray, 3.) * exp(-r*(6. - 3.*uAmp)) * smoothstep(0., .1, r);
          float glow = exp(-r*r*20.)*1.3 + exp(-r*5.)*.3;
          vec3 col = uColor*(glow + rays*(.7 + 1.2*uAmp)) + vec3(1.)*exp(-r*r*90.)*1.5;
          gl_FragColor = vec4(col * uGain * smoothstep(1., .7, r), 0.);
        }`}));
  }

  // Current running along a tube: bright packets riding the UV.
  function flow(THREE, shared, phase = 0, o = {}) {
    return new THREE.ShaderMaterial(additive(THREE, {
      uniforms: {uTime: shared.uTime, uEnergy: shared.uEnergy, uColor: shared.uColor, uPhase: {value: phase},
        uRep: {value: o.rep ?? 3}, uBase: {value: o.base ?? .18}, uGain: {value: o.gain ?? 3}},
      vertexShader: `varying vec2 vUv; varying vec3 vN, vV; void main(){ vUv = uv; vec4 mv = modelViewMatrix*vec4(position,1.); vV = -mv.xyz; vN = normalMatrix*normal; gl_Position = projectionMatrix*mv; }`,
      fragmentShader: `uniform float uTime, uEnergy, uPhase, uRep, uBase, uGain; uniform vec3 uColor; varying vec2 vUv; varying vec3 vN, vV;
        void main(){
          float f = fract(vUv.x*uRep - uTime*(.6 + 1.8*uEnergy) + uPhase);
          float pk = pow(f, 14.) * 1.4 + pow(f, 3.) * .25;
          float edge = .55 + .45*abs(dot(normalize(vN), normalize(vV)));
          gl_FragColor = vec4(uColor * (uBase + pk*uGain) * edge, 0.);
        }`}));
  }

  // ── particles, positions computed in the vertex shader ──────────────────
  // mode 'inflow': motes spiralling into the core. 'field': a slow drift of
  // dust through a disc, for the hub's depth.
  function Particles(THREE, o = {}) {
    const n = o.count || 400, seed = new Float32Array(n), pos = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) seed[i] = Math.random();
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('seed', new THREE.BufferAttribute(seed, 1));
    g.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 100);
    const inflow = (o.mode || 'inflow') === 'inflow';
    const mat = new THREE.ShaderMaterial(additive(THREE, {
      uniforms: {uTime: {value: 0}, uAmp: {value: 0}, uSize: {value: o.size || 30}, uPix: {value: 1}, uColor: {value: new THREE.Color(0x00d4ff)},
        uR0: {value: o.r0 ?? .35}, uR1: {value: o.r1 ?? 2.8}, uOpacity: {value: o.opacity ?? 1}},
      vertexShader: `attribute float seed; uniform float uTime, uAmp, uSize, uPix, uR0, uR1; varying float vA;
        void main(){
          float s = seed;
          ${inflow ? `
          float sp = .05 + fract(s*13.1)*.09;
          float ph = fract(s*7.7 + uTime*sp*(1. + 2.5*uAmp));
          float r = mix(uR1, uR0, pow(ph, .8));
          float ang = s*6.2831*17. + ph*(2.5 + fract(s*3.3)*3.5);
          vec3 p = vec3(cos(ang)*r, sin(ang)*r, (fract(s*5.3) - .5)*1.4*(1. - ph));
          vA = smoothstep(0., .18, ph) * (1. - smoothstep(.86, 1., ph));` : `
          float ang = s*6.2831*29. + uTime*(.02 + fract(s*3.7)*.05)*(fract(s*9.1) > .5 ? 1. : -1.);
          float r = mix(uR0, uR1, sqrt(fract(s*11.3)));
          vec3 p = vec3(cos(ang)*r, sin(ang)*r, (fract(s*5.3) - .5)*6. + sin(uTime*.3 + s*40.)*.4);
          vA = .35 + .65*pow(.5 + .5*sin(uTime*(1. + fract(s*4.1)*2.) + s*80.), 3.);`}
          vec4 mv = modelViewMatrix*vec4(p, 1.);
          gl_PointSize = uSize*uPix*(.45 + fract(s*9.1))*(1. + uAmp*.8) / -mv.z;
          gl_Position = projectionMatrix*mv;
        }`,
      fragmentShader: `uniform vec3 uColor; uniform float uOpacity; varying float vA;
        void main(){ float d = length(gl_PointCoord - .5); float g = smoothstep(.5, 0., d); g *= g;
          gl_FragColor = vec4((uColor*1.6 + vec3(.6)*g*g)*g*vA*uOpacity, 0.); }`}));
    const points = new THREE.Points(g, mat); points.frustumCulled = false;
    return {points, mat};
  }

  return {Bloom, studioEnv, hudMaterial, plasma, corona, flow, Particles, additive, lin, TAU};
})();

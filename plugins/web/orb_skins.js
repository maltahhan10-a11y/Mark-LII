// Orb skins: alternate looks for the reactor on the orb and the hub.
// A skin only hides parts of the Mark I and adds its own; it never rebuilds
// the reactor, so the state colours, voice level and boot all still drive it.
// Python: JP.call("orb_skin", "set", "<name>").
JP.register("orb_skin", (() => {
  "use strict";
  let cur = "mark1", built = null, hidden = [];
  const glowMat = (THREE, op) => new THREE.MeshBasicMaterial(FX.additive(THREE, {color: 0xffffff, opacity: op}));

  function hide(ctx, objs) { for (const o of objs) if (o && o.visible) { o.visible = false; hidden.push(o); } }
  function hardware(ctx, keepCore) {
    const P = ctx.R.parts;
    hide(ctx, P.spin.children.filter(o => !(keepCore && (o === P.core || o === P.heart))));
    hide(ctx, P.gyros.map(g => g.g));
  }

  // ── Plasma star: the core grows into a sun, ringed by tilted currents ─────
  function plasma(ctx) {
    const {THREE, R} = ctx, P = R.parts, g = new THREE.Group();
    hardware(ctx, true);
    const rings = [[1.55, .9, .2, 1], [1.8, -.5, 1.1, -.7], [2.05, 1.6, -.4, .45]].map(([r, rx, ry, w]) => {
      const m = glowMat(THREE, .9), o = new THREE.Mesh(new THREE.TorusGeometry(r, .016, 6, 180), m);
      o.rotation.set(rx, ry, 0); g.add(o); return {o, m, w};
    });
    const sparks = FX.Particles(THREE, {count: 180, mode: 'inflow', r0: 1.1, r1: 2.4, size: 30}); g.add(sparks.points);
    ctx.rig.add(g);
    return {g, update(t, dt, s) {
      P.core.scale.multiplyScalar(4.4); P.heart.scale.multiplyScalar(3.2);
      P.coronaMat.uniforms.uScale.value *= 1.9; P.coronaMat.uniforms.uGain.value *= 1.5;
      P.shieldU.uShield.value = Math.max(P.shieldU.uShield.value, .35); R.shield.visible = true;
      for (const r of rings) { r.o.rotation.z += r.w * (.4 + 1.2 * s.amp) * dt; r.m.color.copy(s.color).multiplyScalar(2.2 + 2 * s.amp); }
      sparks.mat.uniforms.uTime.value = t; sparks.mat.uniforms.uOpacity.value = .5 + .8 * s.amp;
      if (sparks.mat.uniforms.uColor) sparks.mat.uniforms.uColor.value.copy(s.color);
    }};
  }

  // ── Nebula: a spiral galaxy turning round a white-hot heart ───────────────
  function nebula(ctx) {
    const {THREE, R, renderer} = ctx, P = R.parts, g = new THREE.Group(), N = 3600;
    hardware(ctx, true);
    const geo = new THREE.BufferGeometry(), pos = new Float32Array(N * 3), aR = new Float32Array(N), aA = new Float32Array(N), aS = new Float32Array(N);
    for (let i = 0; i < N; i++) {
      const arm = i % 3, r = .2 + Math.pow(Math.random(), 1.6) * 2.3;
      aR[i] = r; aA[i] = arm * 2.094 + r * 1.7 + (Math.random() - .5) * (.5 + .35 * r);
      pos[i * 3 + 2] = (Math.random() - .5) * .22 * Math.exp(-r * .6); aS[i] = .6 + Math.random() * 1.8;
    }
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geo.setAttribute("aR", new THREE.BufferAttribute(aR, 1)); geo.setAttribute("aA", new THREE.BufferAttribute(aA, 1));
    geo.setAttribute("aS", new THREE.BufferAttribute(aS, 1));
    const u = {uTime: {value: 0}, uAmp: {value: 0}, uPix: {value: renderer.getPixelRatio()}, uColor: {value: new THREE.Color()}};
    const mat = new THREE.ShaderMaterial(FX.additive(THREE, {uniforms: u,
      vertexShader: `attribute float aR, aA, aS; uniform float uTime, uAmp, uPix; varying float vR;
        void main(){ float a = aA + uTime*(.32/(aR + .25))*(1. + uAmp); vR = aR;
          vec4 mv = modelViewMatrix*vec4(cos(a)*aR, sin(a)*aR, position.z, 1.);
          gl_PointSize = aS*uPix*(1. + .8*uAmp)*(9./-mv.z); gl_Position = projectionMatrix*mv; }`,
      fragmentShader: `uniform vec3 uColor; uniform float uAmp; varying float vR;
        void main(){ vec2 c = gl_PointCoord - .5; float d = dot(c, c); if (d > .25) discard;
          vec3 col = mix(vec3(1.6, 1.5, 1.4), mix(uColor*1.6, vec3(.75, .4, 1.4), smoothstep(.9, 2.4, vR)), smoothstep(0., .75, vR));
          gl_FragColor = vec4(col*exp(-d*16.)*(.5 + .9*uAmp), 0.); }`}));
    const pts = new THREE.Points(geo, mat); g.add(pts); g.rotation.x = -.35;
    ctx.rig.add(g);
    return {g, update(t, dt, s) {
      u.uTime.value = t; u.uAmp.value = s.amp; u.uColor.value.copy(s.color);
      P.core.scale.multiplyScalar(1.4); g.rotation.z += .02 * dt;
    }, dispose() { geo.dispose(); mat.dispose(); }};
  }

  // ── Ferrofluid: a black liquid-metal drop that spikes with the voice ──────
  function ferro(ctx) {
    const {THREE, R} = ctx, P = R.parts, g = new THREE.Group();
    hardware(ctx, false);
    const u = {uTime: {value: 0}, uAmp: {value: 0}};
    const mat = new THREE.MeshStandardMaterial({color: 0x040404, metalness: 1, roughness: .13, envMapIntensity: 1.8});
    mat.onBeforeCompile = sh => {
      Object.assign(sh.uniforms, u);
      sh.vertexShader = `uniform float uTime, uAmp;
        float ferro(vec3 n){
          vec3 q = n*5.6 + vec3(0., uTime*.12, uTime*.05);
          float spike = pow(max(0., 1. - length(fract(q) - .5)*2.25), 3.);
          float wob = sin(n.x*4. + uTime*1.3)*sin(n.y*5. - uTime*1.1)*sin(n.z*3. + uTime*.9);
          return spike*(.05 + .7*uAmp) + wob*.045*(1. + uAmp); }
        ` + sh.vertexShader
        .replace("#include <beginnormal_vertex>", `vec3 dir0 = normalize(position); float d0 = ferro(dir0);
          vec3 tA = normalize(cross(dir0, abs(dir0.y) < .99 ? vec3(0., 1., 0.) : vec3(1., 0., 0.))), tB = cross(dir0, tA);
          vec3 pA = normalize(dir0 + tA*.01), pB = normalize(dir0 + tB*.01);
          vec3 P0 = dir0*(1. + d0), PA = pA*(1. + ferro(pA)), PB = pB*(1. + ferro(pB));
          vec3 objectNormal = normalize(cross(PA - P0, PB - P0)); if (dot(objectNormal, dir0) < 0.) objectNormal = -objectNormal;`)
        .replace("#include <begin_vertex>", "vec3 transformed = dir0*(1. + d0)*length(position);");
    };
    const blob = new THREE.Mesh(new THREE.IcosahedronGeometry(1.05, 40), mat); g.add(blob);
    const rimU = {uColor: {value: new THREE.Color()}, uAmp: {value: 0}};
    const rim = new THREE.Mesh(new THREE.SphereGeometry(1.32, 48, 32), new THREE.ShaderMaterial(FX.additive(THREE, {uniforms: rimU,
      vertexShader: `varying vec3 vN, vV; void main(){ vec4 mv = modelViewMatrix*vec4(position, 1.); vN = normalize(normalMatrix*normal); vV = normalize(-mv.xyz); gl_Position = projectionMatrix*mv; }`,
      fragmentShader: `uniform vec3 uColor; uniform float uAmp; varying vec3 vN, vV;
        void main(){ float f = pow(1. - abs(dot(normalize(vN), normalize(vV))), 3.); gl_FragColor = vec4(uColor*f*(.8 + 1.6*uAmp), 0.); }`})));
    g.add(rim); ctx.rig.add(g);
    return {g, update(t, dt, s) {
      u.uTime.value = t; u.uAmp.value += (Math.min(1, s.level * 1.6 + .1 * s.energy) - u.uAmp.value) * Math.min(1, dt * 10);
      rimU.uColor.value.copy(s.color); rimU.uAmp.value = s.amp; blob.rotation.y += (.15 + .6 * s.amp) * dt;
    }, dispose() { blob.geometry.dispose(); mat.dispose(); }};
  }

  // ── Mark III: the triangular core in place of the iris ────────────────────
  function mk3(ctx) {
    const {THREE, R} = ctx, P = R.parts, g = new THREE.Group();
    hide(ctx, [P.blades, P.ring, P.ringGlow]);
    const tri = (r) => { const s = new THREE.Shape(); for (let i = 0; i < 3; i++) { const a = -Math.PI / 2 + i * 2.094;
      s[i ? "lineTo" : "moveTo"](Math.cos(a) * r, Math.sin(a) * r); } s.closePath(); return s; };
    const shape = tri(.98); shape.holes.push(tri(.7));
    const frame = new THREE.Mesh(new THREE.ExtrudeGeometry(shape, {depth: .07, bevelEnabled: true, bevelThickness: .02, bevelSize: .02, bevelSegments: 2}),
      new THREE.MeshStandardMaterial({color: 0x8a96a3, metalness: 1, roughness: .25, emissive: 0xffffff, emissiveIntensity: .4}));
    frame.rotation.z = Math.PI; frame.position.z = .36; g.add(frame);
    const edgeM = new THREE.LineBasicMaterial(FX.additive(THREE, {color: 0xffffff, opacity: 1}));
    const edge = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.ShapeGeometry(tri(.84))), edgeM);
    edge.rotation.z = Math.PI; edge.position.z = .45; g.add(edge);
    const fillM = glowMat(THREE, .35), fill = new THREE.Mesh(new THREE.ShapeGeometry(tri(.66)), fillM);
    fill.rotation.z = Math.PI; fill.position.z = .4; g.add(fill);
    ctx.rig.add(g);
    return {g, update(t, dt, s) {
      frame.material.emissive.copy(s.color); frame.material.emissiveIntensity = .35 + .9 * s.amp;
      edgeM.color.copy(s.color).multiplyScalar(3 + 3 * s.amp); fillM.color.copy(s.color).multiplyScalar(.8 + 1.6 * s.amp);
      for (const m of P.segMats) m.emissiveIntensity *= 1.25;
      P.heart.scale.multiplyScalar(.55); P.coronaMat.uniforms.uGain.value *= .35;   // let the triangle read
    }};
  }

  const SKINS = {plasma, nebula, ferro, mk3};
  function teardown() {
    if (built) { built.g.parent && built.g.parent.remove(built.g); built.dispose && built.dispose(); built = null; }
    for (const o of hidden) o.visible = true;
    hidden = [];
  }
  function apply(ctx, name) { teardown(); cur = SKINS[name] ? name : "mark1"; if (SKINS[cur]) built = SKINS[cur](ctx); }
  return {
    enable(ctx) { apply(ctx, cur); },
    disable() { teardown(); },
    set(ctx, name) { apply(ctx, String(name || "mark1")); },
    frame(ctx, t, dt, s) { if (built && built.update) built.update(t, dt, s); return false; },
  };
})());

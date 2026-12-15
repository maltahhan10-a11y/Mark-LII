// The Mark I arc reactor, shared by the orb, the hub and the icon.
//
// Built like the prop: a frosted-acrylic drum lit from inside; ten coils of
// real wound copper wire (every turn is geometry, instanced) between
// bevelled brass cheeks; lathe-turned steel bezels; a machined face plate
// with hex bolts and LEDs; three tapered struts round an iris of curved
// blades; a churning plasma core; a lit circuit board behind it; conduits
// carrying packets of current in to a bus ring.
//
//   const R = buildReactor(THREE, rig, {color});
//   R.update(t, dt, {color, energy, level, amp, waveT})   // every frame
//   R.boot()                                              // power-up sweep
//
// Metal is PBR and needs scene.environment (FX.studioEnv). Glow is HDR and
// wants FX.Bloom, but reads without it. Everything repeated is instanced,
// everything animated in bulk is a shader: ~70 draw calls, little CPU.
function buildReactor(THREE, rig, opts = {}) {
  const color = opts.color || new THREE.Color(0x00d4ff);
  const colored = [];                                       // [mat, gain]: follow the state colour
  const glow = (op = 1, gain = 1.6) => { const m = new THREE.MeshBasicMaterial(FX.additive(THREE, {color: color.clone(), opacity: op})); colored.push([m, gain]); return m; };
  const shared = {uTime: {value: 0}, uEnergy: {value: .4}, uColor: {value: color.clone()}};
  const shaders = [];                                      // materials with uTime/uColor uniforms

  // ── textures (greyscale: the part colour carries the hue) ────────────────
  const canvasTex = (w, h, draw, srgb = true) => {
    const c = document.createElement('canvas'); c.width = w; c.height = h; draw(c.getContext('2d'), w, h);
    const t = new THREE.CanvasTexture(c); t.anisotropy = 8; if (srgb) t.encoding = THREE.sRGBEncoding; return t;
  };
  const glowTex = canvasTex(256, 256, (g, s) => {
    const r = g.createRadialGradient(s/2, s/2, 0, s/2, s/2, s/2);
    r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(.2, 'rgba(255,255,255,.6)');
    r.addColorStop(.55, 'rgba(255,255,255,.12)'); r.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = r; g.fillRect(0, 0, s, s); }, false);
  const sprite = (scale, opacity, col) => {
    const m = new THREE.SpriteMaterial({map: glowTex, color: col, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false, opacity});
    const s = new THREE.Sprite(m); s.scale.set(scale, scale, 1); return s;
  };
  const brushedRough = canvasTex(512, 128, (g, w, h) => {      // turning marks as roughness
    g.fillStyle = '#7a7a7a'; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 3000; i++) { const y = Math.random()*h, l = 20 + Math.random()*120, v = 90 + Math.random()*110 | 0;
      g.strokeStyle = `rgba(${v},${v},${v},.55)`; g.lineWidth = Math.random() < .15 ? 1.5 : .6;
      g.beginPath(); g.moveTo(Math.random()*w, y); g.lineTo(Math.random()*w + l, y); g.stroke(); } }, false);
  brushedRough.wrapS = brushedRough.wrapT = THREE.RepeatWrapping; brushedRough.repeat.set(3, 1);
  const plateBump = canvasTex(1024, 1024, (g, s) => {           // lathe rings, score marks, engraving
    g.fillStyle = '#808080'; g.fillRect(0, 0, s, s);
    for (let r = 8; r < s/2; r += 2.5) { const v = 100 + Math.random()*70 | 0; g.strokeStyle = `rgba(${v},${v},${v},.6)`; g.lineWidth = 1;
      g.beginPath(); g.arc(s/2, s/2, r, 0, Math.PI*2); g.stroke(); }
    g.strokeStyle = '#303030'; g.lineWidth = 5;
    for (const f of [.38, .47]) { g.beginPath(); g.arc(s/2, s/2, s*f, 0, Math.PI*2); g.stroke(); }
    for (let i = 0; i < 60; i++) { const a = i/60*Math.PI*2, r0 = s*(i % 5 ? .40 : .385), r1 = s*.455;
      g.lineWidth = i % 5 ? 2 : 4; g.beginPath(); g.moveTo(s/2 + Math.cos(a)*r0, s/2 + Math.sin(a)*r0); g.lineTo(s/2 + Math.cos(a)*r1, s/2 + Math.sin(a)*r1); g.stroke(); } }, false);
  const frost = canvasTex(256, 256, (g, w, h) => {              // inside the acrylic: filaments + depth
    const lg = g.createLinearGradient(0, 0, 0, h); lg.addColorStop(0, '#303030'); lg.addColorStop(.5, '#ffffff'); lg.addColorStop(1, '#303030');
    g.fillStyle = lg; g.fillRect(0, 0, w, h);
    for (let i = 0; i < 26; i++) { const x = Math.random()*w; g.strokeStyle = `rgba(255,255,255,${.15 + Math.random()*.4})`; g.lineWidth = .5 + Math.random()*1.5;
      g.beginPath(); g.moveTo(x, 0); g.bezierCurveTo(x + 20, h*.3, x - 20, h*.7, x + (Math.random() - .5)*30, h); g.stroke(); }
    for (let i = 0; i < 900; i++) { const v = Math.random()*255 | 0; g.fillStyle = `rgba(${v},${v},${v},.08)`; g.fillRect(Math.random()*w, Math.random()*h, 2, 2); } });
  const circuit = canvasTex(512, 512, (g, s) => {               // the board behind the core
    g.fillStyle = '#000'; g.fillRect(0, 0, s, s); g.strokeStyle = '#fff'; g.fillStyle = '#fff'; g.lineCap = 'round';
    const c = s/2;
    for (let i = 0; i < 48; i++) {
      let a = i/48*Math.PI*2, r = s*(.12 + Math.random()*.05); g.lineWidth = 1 + Math.random()*2.2; g.globalAlpha = .35 + Math.random()*.65;
      g.beginPath(); g.moveTo(c + Math.cos(a)*r, c + Math.sin(a)*r);
      for (let k = 0; k < 3; k++) { r += s*(.05 + Math.random()*.08); g.lineTo(c + Math.cos(a)*r, c + Math.sin(a)*r);
        a += (Math.random() - .5)*.25; g.lineTo(c + Math.cos(a)*r, c + Math.sin(a)*r); }
      g.stroke(); g.beginPath(); g.arc(c + Math.cos(a)*r, c + Math.sin(a)*r, 3, 0, Math.PI*2); g.fill();
    }
    g.globalAlpha = 1; for (const f of [.11, .47]) { g.lineWidth = 2; g.beginPath(); g.arc(c, c, s*f, 0, Math.PI*2); g.stroke(); } }, false);

  // ── materials: every part registered so the user can recolour it ─────────
  const PARTS = {copper: [], brass: [], steel: [], drum: []};
  const DEFAULTS = {copper: 0xc46a30, brass: 0x4a3614, steel: 0x1c2229, drum: 0x3a4a55};
  const partCol = {}; for (const k in DEFAULTS) partCol[k] = FX.lin(THREE, DEFAULTS[k]);
  const reg = (part, m) => (PARTS[part].push(m), m);
  const metal = (part, o = {}) => reg(part, new THREE.MeshStandardMaterial(Object.assign({color: partCol[part].clone(), metalness: 1, roughness: .32, envMapIntensity: 1.25}, o)));
  const copper = () => metal('copper', {roughness: .28});
  const brass  = () => metal('brass', {roughness: .24, roughnessMap: brushedRough});
  const steel  = () => metal('steel', {roughness: .36, roughnessMap: brushedRough, metalness: .95});
  const dark   = () => new THREE.MeshStandardMaterial({color: 0x07090c, metalness: .6, roughness: .55, envMapIntensity: .6});

  const spin = new THREE.Group(); rig.add(spin);            // the wheel: turns on its own axis
  const DEPTH = .95, R_DRUM = 1.52, R_COIL = 1.80, FRONT = DEPTH/2;
  const o = new THREE.Object3D();
  const place = (x, y, z, rx = 0, ry = 0, rz = 0, s = 1) => { o.position.set(x, y, z); o.rotation.set(rx, ry, rz); o.scale.setScalar(s); o.updateMatrix(); return o.matrix; };
  const lathe = (pts, seg = 128) => { const g = new THREE.LatheGeometry(pts.map(([r, y]) => new THREE.Vector2(r, y)), seg); g.rotateX(Math.PI/2); return g; };

  // ── the drum: ten acrylic segments, each lit on its own ──────────────────
  const segMats = [];
  for (let i = 0; i < 10; i++) {
    const m = reg('drum', new THREE.MeshStandardMaterial({color: partCol.drum.clone(), metalness: 0, roughness: .3, emissive: color.clone(),
      emissiveMap: frost, emissiveIntensity: 1.2, transparent: true, opacity: .95, envMapIntensity: 1.4}));
    segMats.push(m);
    const g = new THREE.CylinderGeometry(R_DRUM, R_DRUM, DEPTH*.92, 12, 1, false, i/10*Math.PI*2 + .05, Math.PI*2/10 - .1);
    const seg = new THREE.Mesh(g, m); seg.rotation.x = Math.PI/2; spin.add(seg);
  }
  const wall = new THREE.Mesh(new THREE.CylinderGeometry(1.32, 1.32, DEPTH*.98, 64, 1, true), dark());
  wall.material.side = THREE.BackSide; wall.rotation.x = Math.PI/2; spin.add(wall);

  // ── turned bezels front and back, and the machined face plate ───────────
  const bezelGeo = lathe([[1.33, 0], [1.33, .035], [1.37, .06], [1.47, .06], [1.50, .045], [1.555, .045], [1.585, .02], [1.585, 0]]);
  const housingParts = [];                                    // the front bezel: what the sleeping diagram labels HOUSING
  for (const zf of [1, -1]) {
    const b = new THREE.Mesh(bezelGeo, steel()); b.position.z = zf*FRONT*.96; if (zf < 0) b.rotation.y = Math.PI; spin.add(b); housingParts.push(b);
    const plate = new THREE.Mesh(new THREE.RingGeometry(.95, 1.35, 128, 1), steel());
    plate.material.bumpMap = plateBump; plate.material.bumpScale = .012; plate.material.side = THREE.DoubleSide;
    plate.position.z = zf*FRONT*1.01; if (zf < 0) plate.rotation.y = Math.PI; spin.add(plate);
    const lip = new THREE.Mesh(new THREE.TorusGeometry(1.355, .022, 12, 160), brass()); lip.position.z = zf*FRONT*1.03; spin.add(lip);
  }
  // hex bolts with dark counterbores, alternating with LEDs, on both faces
  const bores = new THREE.InstancedMesh(new THREE.CylinderGeometry(.058, .058, .02, 20), dark(), 24);
  const bolts = new THREE.InstancedMesh(new THREE.CylinderGeometry(.04, .04, .045, 6), steel(), 24);
  const ledGeo = new THREE.SphereGeometry(.02, 8, 6);
  const ledsF = new THREE.InstancedMesh(ledGeo, glow(1, 3.5), 12), ledsB = new THREE.InstancedMesh(ledGeo, glow(1, 2.5), 12);
  { let k = 0, l = 0;
    for (const zf of [1, -1]) for (let i = 0; i < 12; i++) {
      const a = i/12*Math.PI*2, z = zf*FRONT*1.02;
      bores.setMatrixAt(k, place(Math.cos(a)*1.15, Math.sin(a)*1.15, z, Math.PI/2));
      bolts.setMatrixAt(k++, place(Math.cos(a)*1.15, Math.sin(a)*1.15, z + zf*.012, Math.PI/2, a));
      const b = (i + .5)/12*Math.PI*2;
      (zf > 0 ? ledsF : ledsB).setMatrixAt(l++ % 12, place(Math.cos(b)*1.15, Math.sin(b)*1.15, z + zf*.01));
    } }
  spin.add(bores, bolts, ledsF, ledsB);
  // engraved light lines on the plate
  for (const r of [1.0, 1.31]) { const e = new THREE.Mesh(new THREE.TorusGeometry(r, .005, 4, 160), glow(.6, 2.2)); e.position.z = FRONT*1.025; spin.add(e); }

  // ── the centre ring, turned, and its three tapered struts ──────────────
  const ringGeo = lathe([[.46, -.06], [.46, .10], [.50, .15], [.64, .15], [.70, .11], [.74, .11], [.76, .08], [.76, -.06]], 96);
  const ring = new THREE.Mesh(ringGeo, steel()); ring.position.z = .30; spin.add(ring);
  const ringLip = new THREE.Mesh(new THREE.TorusGeometry(.745, .02, 10, 96), brass()); ringLip.position.z = .42; spin.add(ringLip);
  const ringGlow = new THREE.Mesh(new THREE.TorusGeometry(.47, .008, 6, 96), glow(1, 3)); ringGlow.position.z = .46; spin.add(ringGlow);
  const strutShape = new THREE.Shape(); strutShape.moveTo(-.075, -.3); strutShape.lineTo(.075, -.3); strutShape.lineTo(.045, .3); strutShape.lineTo(-.045, .3); strutShape.closePath();
  const strutGeo = new THREE.ExtrudeGeometry(strutShape, {depth: .09, bevelEnabled: true, bevelThickness: .015, bevelSize: .012, bevelSegments: 2}); strutGeo.translate(0, 0, -.045);
  const strutEdges = [];
  for (let i = 0; i < 3; i++) { const a = i/3*Math.PI*2 + Math.PI/2;
    const s = new THREE.Mesh(strutGeo, steel()); s.position.set(Math.cos(a)*1.02, Math.sin(a)*1.02, .38); s.rotation.z = a - Math.PI/2; spin.add(s);
    const e = new THREE.Mesh(new THREE.BoxGeometry(.012, .56, .012), glow(1, 2.8)); e.position.set(Math.cos(a)*1.02, Math.sin(a)*1.02, .455); e.rotation.z = a - Math.PI/2; spin.add(e); strutEdges.push(e); }

  // ── the core: plasma ball, white heart, corona, and the board behind ─────
  const plasmaMat = FX.plasma(THREE); shaders.push(plasmaMat);
  const core = new THREE.Mesh(new THREE.SphereGeometry(.24, 48, 32), plasmaMat); core.position.z = .12; spin.add(core);
  const heart = new THREE.Mesh(new THREE.SphereGeometry(.1, 20, 16), new THREE.MeshBasicMaterial({color: new THREE.Color(1, 1, 1).multiplyScalar(3.5)})); heart.position.z = .2; spin.add(heart);
  const coronaMat = FX.corona(THREE); shaders.push(coronaMat);
  const flare = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), coronaMat); flare.position.z = .5; flare.renderOrder = 5; rig.add(flare);
  const board = new THREE.Mesh(new THREE.CircleGeometry(1.3, 96), new THREE.MeshStandardMaterial({color: 0x050709, metalness: .5, roughness: .45,
    emissive: color.clone(), emissiveMap: circuit, emissiveIntensity: .8}));
  board.position.z = -FRONT*.62; spin.add(board); const boardMat = board.material;
  const coreLight = new THREE.PointLight(color, 3, 7, 1.6); coreLight.position.set(0, 0, .7); rig.add(coreLight);
  const backLight = new THREE.PointLight(color, 1.4, 7, 1.6); backLight.position.set(0, 0, -1.3); rig.add(backLight);
  const halo = sprite(6.4, .25, color); halo.position.z = -.9; rig.add(halo);

  // ── aperture: curved blades that counter-rotate and iris with the voice ──
  const bladeShape = new THREE.Shape(); bladeShape.moveTo(0, -.03); bladeShape.quadraticCurveTo(.2, .07, .38, .018);
  bladeShape.lineTo(.38, -.012); bladeShape.quadraticCurveTo(.2, .015, 0, -.07); bladeShape.closePath();
  const bladeGeo = new THREE.ExtrudeGeometry(bladeShape, {depth: .012, bevelEnabled: true, bevelThickness: .004, bevelSize: .004, bevelSegments: 1});
  bladeGeo.translate(-.19, .02, 0);
  const N_BLADES = 12;
  const bladeMat = steel(); bladeMat.roughness = .18;
  const bladeMesh = new THREE.InstancedMesh(bladeGeo, bladeMat, N_BLADES); bladeMesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  const blades = new THREE.Group(); blades.position.z = .28; blades.add(bladeMesh); spin.add(blades);

  // ── ten coils of wound wire between bevelled brass cheeks ───────────────
  // Each turn is a rounded-rectangle tube wrapped round the ring's cross
  // section; turns step along the arc, two layers deep. 260 turns, one
  // draw call -- the ridges catch the light the way a texture never did.
  const loopPts = (hx, hz, rc, n = 6) => {
    const pts = [], cs = [[hx - rc, hz - rc, 0], [-(hx - rc), hz - rc, Math.PI/2], [-(hx - rc), -(hz - rc), Math.PI], [hx - rc, -(hz - rc), Math.PI*1.5]];
    for (const [cx, cz, a0] of cs) for (let k = 0; k <= n; k++) { const a = a0 + k/n*Math.PI/2; pts.push(new THREE.Vector3(cx + Math.cos(a)*rc, 0, cz + Math.sin(a)*rc)); }
    return new THREE.CatmullRomCurve3(pts, true, 'centripetal');
  };
  const TURNS = 13, PITCH = .031;
  const wireIn = new THREE.TubeGeometry(loopPts(.17, DEPTH*.40, .07), 36, .021, 5, true);
  const wireOut = new THREE.TubeGeometry(loopPts(.205, DEPTH*.43, .085), 36, .021, 5, true);
  const windIn = new THREE.InstancedMesh(wireIn, copper(), TURNS*10), windOut = new THREE.InstancedMesh(wireOut, copper(), (TURNS - 1)*10);
  const cheekShape = (() => { const w = .23, h = DEPTH*.47, r = .06, s = new THREE.Shape();
    s.moveTo(-w + r, -h); s.lineTo(w - r, -h); s.quadraticCurveTo(w, -h, w, -h + r); s.lineTo(w, h - r); s.quadraticCurveTo(w, h, w - r, h);
    s.lineTo(-w + r, h); s.quadraticCurveTo(-w, h, -w, h - r); s.lineTo(-w, -h + r); s.quadraticCurveTo(-w, -h, -w + r, -h); return s; })();
  const cheekGeo = new THREE.ExtrudeGeometry(cheekShape, {depth: .035, bevelEnabled: true, bevelThickness: .012, bevelSize: .012, bevelSegments: 3});
  cheekGeo.translate(0, 0, -.0175); cheekGeo.rotateX(Math.PI/2);
  const cheeks = new THREE.InstancedMesh(cheekGeo, brass(), 20);
  const coreBars = new THREE.InstancedMesh(new THREE.BoxGeometry(.3, .01, DEPTH*.76), dark(), 10);
  const straps = new THREE.InstancedMesh(new THREE.BoxGeometry(.035, 1, .09), brass(), 10);
  const cheekBolts = new THREE.InstancedMesh(new THREE.CylinderGeometry(.03, .03, .03, 6), steel(), 80);
  { let wi = 0, wo = 0, ch = 0, cb = 0;
    const span = (TURNS - 1)*PITCH;
    for (let i = 0; i < 10; i++) {
      const a = i/10*Math.PI*2;
      for (let k = 0; k < TURNS; k++) { const b = a + (k - (TURNS - 1)/2)*PITCH; windIn.setMatrixAt(wi++, place(Math.cos(b)*R_COIL, Math.sin(b)*R_COIL, 0, 0, 0, b)); }
      for (let k = 0; k < TURNS - 1; k++) { const b = a + (k + .5 - (TURNS - 1)/2)*PITCH; windOut.setMatrixAt(wo++, place(Math.cos(b)*R_COIL, Math.sin(b)*R_COIL, 0, 0, 0, b)); }
      coreBars.setMatrixAt(i, (o.position.set(Math.cos(a)*R_COIL, Math.sin(a)*R_COIL, 0), o.rotation.set(0, 0, a), o.scale.set(1, span*R_COIL*100, 1), o.updateMatrix(), o.matrix));
      straps.setMatrixAt(i, (o.position.set(Math.cos(a)*(R_COIL + .245), Math.sin(a)*(R_COIL + .245), 0), o.rotation.set(0, 0, a), o.scale.set(1, span*R_COIL*.55, 1), o.updateMatrix(), o.matrix));
      for (const side of [-1, 1]) {
        const b = a + side*(span/2 + PITCH*.9), cx = Math.cos(b)*R_COIL, cy = Math.sin(b)*R_COIL;
        cheeks.setMatrixAt(ch++, place(cx, cy, 0, 0, 0, b));
        for (const [dx, dz] of [[-.15, DEPTH*.36], [.15, DEPTH*.36], [-.15, -DEPTH*.36], [.15, -DEPTH*.36]]) {
          const px = cx + Math.cos(b)*dx, py = cy + Math.sin(b)*dx;
          const n = new THREE.Vector3(-Math.sin(b), Math.cos(b), 0).multiplyScalar(side*.03);
          o.position.set(px + n.x, py + n.y, dz); o.rotation.set(0, 0, b); o.scale.setScalar(1); o.updateMatrix();
          cheekBolts.setMatrixAt(cb++, o.matrix);
        }
      }
    } }
  spin.add(windIn, windOut, cheeks, coreBars, straps, cheekBolts);

  // ── between the coils: fins, glowing seams, rivets ─────────────────────
  const fins = new THREE.InstancedMesh(new THREE.BoxGeometry(.2, .018, DEPTH*.7), steel(), 50);
  const seams = new THREE.InstancedMesh(new THREE.BoxGeometry(.028, .028, DEPTH*.9), glow(.95, 3), 10);
  const rivets = new THREE.InstancedMesh(new THREE.SphereGeometry(.026, 10, 8), brass(), 80);
  { let k = 0;
    for (let i = 0; i < 10; i++) { const a = (i + .5)/10*Math.PI*2;
      seams.setMatrixAt(i, place(Math.cos(a)*R_DRUM, Math.sin(a)*R_DRUM, 0, 0, 0, a));
      for (let j = 0; j < 5; j++) { const b = a + (j - 2)*.04; fins.setMatrixAt(k++, place(Math.cos(b)*(R_DRUM + .12), Math.sin(b)*(R_DRUM + .12), 0, 0, 0, b)); } }
    k = 0; for (const zf of [1, -1]) for (let i = 0; i < 40; i++) { const a = i/40*Math.PI*2; rivets.setMatrixAt(k++, place(Math.cos(a)*(R_DRUM + .01), Math.sin(a)*(R_DRUM + .01), zf*DEPTH*.4)); } }
  spin.add(fins, seams, rivets);

  // ── conduits: sheathed tubes from each coil in to the bus ring, with
  //    packets of current riding them (a shader, no per-frame JS) ─────────
  const conduitMat = dark(); conduitMat.metalness = .8; conduitMat.roughness = .3;
  for (let i = 0; i < 10; i++) {
    const a = i/10*Math.PI*2;
    const curve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(Math.cos(a)*(R_COIL - .12), Math.sin(a)*(R_COIL - .12), -DEPTH*.32),
      new THREE.Vector3(Math.cos(a + .22)*1.34, Math.sin(a + .22)*1.34, -DEPTH*.5),
      new THREE.Vector3(Math.cos(a + .4)*.98, Math.sin(a + .4)*.98, -DEPTH*.44),
      new THREE.Vector3(Math.cos(a + .52)*.76, Math.sin(a + .52)*.76, -DEPTH*.24)]);
    spin.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 24, .034, 8, false), conduitMat));
    const m = FX.flow(THREE, shared, i*.1, {rep: 2, base: .25, gain: 3.5}); shaders.push(m);
    spin.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 48, .018, 6, false), m));
  }
  const busMat = FX.flow(THREE, shared, 0, {rep: 6, base: .35, gain: 2.5}); shaders.push(busMat);
  const busRing = new THREE.Mesh(new THREE.TorusGeometry(.76, .022, 8, 96), busMat); busRing.position.z = -DEPTH*.24; spin.add(busRing);
  // capacitor cans with dark caps
  const cans = new THREE.InstancedMesh(new THREE.CylinderGeometry(.075, .075, .2, 20), brass(), 5);
  const caps = new THREE.InstancedMesh(new THREE.CylinderGeometry(.068, .068, .012, 20), glow(1, 2.2), 5);
  for (let i = 0; i < 5; i++) { const a = i/5*Math.PI*2 + .3;
    cans.setMatrixAt(i, place(Math.cos(a)*1.14, Math.sin(a)*1.14, -DEPTH*.62, Math.PI/2));
    caps.setMatrixAt(i, place(Math.cos(a)*1.14, Math.sin(a)*1.14, -DEPTH*.73, Math.PI/2)); }
  spin.add(cans, caps);

  // ── around it: instrument ring, gyros, inflowing motes, arcs, shockwave ──
  const hudMat = FX.hudMaterial(THREE, {inner: .74, alpha: .9}); shaders.push(hudMat);
  const HS = opts.hudSize || 6.2; const hud = new THREE.Mesh(new THREE.PlaneGeometry(HS, HS), hudMat); hud.position.z = -DEPTH*.7; if (opts.hud !== false) (opts.hudParent || rig).add(hud);
  const gyros = [];
  for (const [r, tilt, w] of [[2.6, .95, .3]]) {
    const g = new THREE.Group(); g.rotation.x = tilt; rig.add(g);
    const ring = new THREE.Mesh(new THREE.TorusGeometry(r, .008, 6, 192), glow(.5, 1.8)); g.add(ring);
    const bead = sprite(.34, 1, color); colored.push([bead.material, 1.4]); g.add(bead);
    gyros.push({g, ring, bead, r, w, a: Math.random()*6});
  }
  const motes = FX.Particles(THREE, {count: 240, mode: 'inflow', r0: .3, r1: 2.7, size: 26}); shaders.push(motes.mat); rig.add(motes.points);
  const arcs = [];
  for (let j = 0; j < 3; j++) {
    const g = new THREE.BufferGeometry(), p = new Float32Array(16*3); g.setAttribute('position', new THREE.BufferAttribute(p, 3));
    const m = new THREE.LineBasicMaterial(FX.additive(THREE, {color: color.clone(), opacity: 1})); colored.push([m, 4]);
    const l = new THREE.Line(g, m); l.visible = false; spin.add(l); arcs.push({l, p, until: 0, next: .5 + j*.4});
  }
  const wave = new THREE.Mesh(new THREE.TorusGeometry(1, .03, 8, 128), glow(0, 3)); wave.position.z = .5; rig.add(wave);

  // ── the shield: a hex force-field shell that wakes with the voice ─────────
  // Fresnel-lit, so the middle stays clear and only the rim and the cells
  // catch light; a wave of lit cells rolls across it, and while JARVIS talks
  // ripples spread from the front. One sphere, one shader.
  const RS = opts.shieldRadius || 2.25;
  const shieldU = {uTime: shared.uTime, uColor: shared.uColor, uShield: {value: .15}, uLevel: {value: 0}};
  const shieldMat = new THREE.ShaderMaterial(FX.additive(THREE, {uniforms: shieldU, side: THREE.FrontSide,
    vertexShader: `varying vec3 vN, vV, vP; varying vec2 vUv; void main(){ vUv = uv; vP = normalize(position);
      vec4 mv = modelViewMatrix*vec4(position, 1.); vN = normalize(normalMatrix*normal); vV = normalize(-mv.xyz);
      gl_Position = projectionMatrix*mv; }`,
    fragmentShader: `uniform float uTime, uShield, uLevel; uniform vec3 uColor; varying vec3 vN, vV, vP; varying vec2 vUv;
      float h(vec2 p){ return fract(sin(dot(p, vec2(127.1, 311.7)))*43758.5453); }
      void main(){
        float fres = pow(1. - abs(dot(normalize(vN), normalize(vV))), 2.6);
        vec2 q = vUv*vec2(42., 21.); q.x += mod(floor(q.y), 2.)*.5;           // offset rows: a hex-ish lattice
        vec2 cell = floor(q), f = fract(q) - .5;
        float edge = smoothstep(.36, .5, max(abs(f.x)*1.15 + abs(f.y)*.55, abs(f.y)));
        float wave = smoothstep(.75, 1., sin(dot(vP, normalize(vec3(.6, .8, .2)))*7. - uTime*1.6));
        float flick = step(.93, h(cell + floor(uTime*3.)));                    // a few cells blink
        float rip = 0.;
        if (uLevel > .01) { float d = acos(clamp(vP.z, -1., 1.)); float x = fract(d*.9 - uTime*1.2) - .5;
          rip = exp(-x*x/.0016) * uLevel; }                                 // thin rings rolling out from the front
        float cells = edge*(.25 + .75*wave) + flick*.35 + rip*1.6;     // ripples carry the voice, not a haze
        float rim = pow(fres, 3.2);
        float a = (rim*.3 + cells*(.03 + fres*.8)) * uShield;
        gl_FragColor = vec4(uColor*a*1.5, 0.);
      }`}));
  const shield = new THREE.Mesh(new THREE.SphereGeometry(RS, 72, 48), shieldMat);
  shield.renderOrder = 5; if (opts.shield !== false) rig.add(shield);
  let shieldV = .15;

  // ── voice spectrum: bars round the coils that dance with speech ──────────
  const vringU = {uTime: shared.uTime, uColor: shared.uColor, uLevel: {value: 0}, uB: {value: new Array(16).fill(0)}, uBandsOn: {value: 0}};
  const vringMat = new THREE.ShaderMaterial(FX.additive(THREE, {uniforms: vringU, side: THREE.DoubleSide,
    vertexShader: `varying vec2 vP; void main(){ vP = position.xy; gl_Position = projectionMatrix*modelViewMatrix*vec4(position, 1.); }`,
    fragmentShader: `uniform float uTime, uLevel, uBandsOn; uniform float uB[16]; uniform vec3 uColor; varying vec2 vP;
      float h(float n){ return fract(sin(n*91.7)*43758.5453); }
      void main(){
        float r = length(vP), a = atan(vP.y, vP.x), u = abs(a)/3.14159265;   // mirrored: symmetric bars
        float N = 64., i = floor(u*N), g = fract(u*N);
        float n = mix(h(i + floor(uTime*9.)), h(i + floor(uTime*9.) + 1.), fract(uTime*9.));
        float hgt = .03 + uLevel*(.25 + .75*n)*(.6 + .4*sin(i*.7 + uTime*3.));
        if (uBandsOn > .5) {                                       // music: the real spectrum, low at the top
          float bi = floor(i*16./N), b = 0.;
          for (int k = 0; k < 16; k++) if (float(k) == bi) b = uB[k];
          hgt = .03 + b*.95; }
        float t = (r - 1.98)/.42;
        float bar = step(g, .62)*step(0., t)*step(t, hgt);
        float tip = smoothstep(.06, 0., abs(t - hgt))*step(g, .62);
        gl_FragColor = vec4(uColor*(bar*(.5 + 1.6*t) + tip*2.4)*(.35 + .65*min(1., uLevel*3.)), 0.);
      }`}));
  const vring = new THREE.Mesh(new THREE.RingGeometry(1.98, 2.42, 192, 1), vringMat);
  vring.position.z = FRONT + .14; vring.renderOrder = 6;        // in front of the coils, a holographic EQ
  if (opts.voiceRing !== false) rig.add(vring);

  let bootT = 1;
  const boot = () => { bootT = 0; };

  // ── assembly: the reactor comes apart into its layers, turns, and snaps
  //    back together. Every part moves by a DELTA on top of whatever else
  //    animates it (the blades keep spinning, the core keeps breathing), so
  //    nothing jumps when it ends. Layers: front plate and bezels fly toward
  //    you, the board and conduits fall back, the coil ring opens outward.
  let asm = null, layers = null;
  const easeOut = x => 1 - Math.pow(1 - x, 3);
  const backOut = x => { const c = 1.9; return 1 + (c + 1) * Math.pow(x - 1, 3) + c * Math.pow(x - 1, 2); };
  function buildLayers() {
    layers = spin.children.map((o, i) => {
      const z = o.position.z, r = Math.hypot(o.position.x, o.position.y);
      const dz = z > .2 ? 1.15 + z * 2 : z < -.15 ? -1.05 + z * 2 : (o.isInstancedMesh ? (i % 2 ? .38 : -.38) : 0);
      const open = o.isInstancedMesh ? .46 : (Math.abs(z) <= .2 ? .2 : .08);
      let size = 0;
      if (o.geometry) { o.geometry.computeBoundingSphere(); size = o.geometry.boundingSphere ? o.geometry.boundingSphere.radius * Math.max(o.scale.x, o.scale.y) + r : r; }
      return {o, dz, open, turn: (i % 2 ? 1 : -1) * (.45 + (i % 4) * .18), dir: r > .02 ? [o.position.x / r, o.position.y / r] : null,
              base: o.scale.clone(), pz: 0, pr: 0, px: 0, py: 0, size, band: 0};
    });
    const order = layers.map(L => L.size).sort((a, b) => b - a);          // outermost first
    for (const L of layers) L.band = Math.min(BANDS - 1, Math.floor(order.indexOf(L.size) * BANDS / order.length));
  }
  const assemble = (dur = 3.6) => { if (!layers) buildLayers(); asm = {t: 0, t0: null, dur}; };
  const asmK = () => {
    if (!asm) return 0;
    const u = asm.t / asm.dur;
    return u < .26 ? easeOut(u / .26) : u < .64 ? 1 : Math.max(0, 1 - backOut((u - .64) / .36));
  };
  // ── sleep: the same layers, held apart as a labelled diagram ────────────
  // Going under takes 1.6 s (power3 in-out, the outer parts first, 0.06 s apart);
  // waking takes 0.6 s (power2 out, everything at once). calm = Reduce Motion:
  // the lights dim and nothing moves.
  const SLEEP_IN = 1.6, SLEEP_OUT = .6, STAGGER = .06, BANDS = 8, SLEEP_SPREAD = .6;   // a diagram, not an explosion: 60% of the assembly's throw
  const power3io = x => x < .5 ? 4*x*x*x : 1 - Math.pow(-2*x + 2, 3)/2, power2out = x => 1 - (1 - x)*(1 - x);
  let slp = {on: false, t: 0, k: 0, from: 0, calm: false, spin: 0};
  const sleep = (on, calm = false) => {
    if (!layers) buildLayers();
    slp.calm = !!calm;
    if (!!on === slp.on) return;
    slp.on = !!on; slp.t = 0; slp.from = slp.k;
  };
  const sleepK = () => slp.k;                              // 0 awake .. 1 fully apart (eased, no stagger)
  function stepSleep(dt) {
    const dur = slp.on ? SLEEP_IN : SLEEP_OUT, target = slp.on ? 1 : 0;
    if (slp.k === target && slp.t >= dur) return;
    slp.t = Math.min(dur + STAGGER*BANDS, slp.t + dt);
    const u = Math.min(1, slp.t / dur), e = slp.on ? power3io(u) : power2out(u);
    slp.k = slp.from + (target - slp.from) * e;
    if (slp.t >= dur) slp.k = target;
  }
  // one layer's share of the sleep move: the staggered, eased progress for its band
  const layerSleep = L => {
    if (slp.calm) return 0;
    if (!slp.on) return slp.k * SLEEP_SPREAD;               // waking: together
    const u = Math.max(0, Math.min(1, (slp.t - L.band*STAGGER) / (SLEEP_IN - STAGGER*BANDS)));
    return (slp.from + (1 - slp.from) * power3io(u)) * SLEEP_SPREAD;
  };
  function applyAssembly(dt, t) {
    stepSleep(dt);
    if (!asm && slp.k === 0 && !slp.on) return;
    let ak = 0, hold = false;
    if (asm) {
      if (asm.t0 === null) asm.t0 = t;
      asm.t = t - asm.t0;                                  // wall clock: same length on any GPU
      const done = asm.t >= asm.dur; ak = done ? 0 : asmK(); hold = asm.t / asm.dur > .2 && asm.t / asm.dur < .7;
    }
    const still = slp.k > .98 && !slp.calm;               // fully apart: it turns slowly, nothing wobbles
    for (const L of layers) {
      const k = Math.max(ak, layerSleep(L));
      const o = L.o, wob = (hold || still) ? .12 * Math.sin(t * 1.6 + L.turn * 3) * (still ? .35 : 1) : 0;
      const z = L.dz * k, rz = (L.turn + wob) * k, x = L.dir ? L.dir[0] * L.open * k * 1.6 : 0, y = L.dir ? L.dir[1] * L.open * k * 1.6 : 0;
      o.position.z += z - L.pz; o.position.x += x - L.px; o.position.y += y - L.py; o.rotation.z += rz - L.pr;
      L.pz = z; L.px = x; L.py = y; L.pr = rz;
      if (o.isInstancedMesh && o !== bladeMesh) o.scale.set(L.base.x * (1 + L.open * k), L.base.y * (1 + L.open * k), L.base.z);
    }
    if (asm && asm.t >= asm.dur) asm = null;
  }

  // ── the clean look: four things and one status ring ──────────────────────
  // housing, coil array, core, and the hairline ring that carries the state.
  // Nothing turns, sweeps, blinks or flies round on its own; motion means
  // something just happened. clean=false is the full instrument.
  let clean = false;
  const setClean = on => {
    clean = !!on; hudMat.uniforms.uClean.value = clean ? 1 : 0;
    for (const g of gyros) g.g.visible = !clean;
    motes.points.visible = !clean;
    for (const A of arcs) if (clean) A.l.visible = false;
  };
  // the sleeping diagram's labels: a name, the part, and a point on it
  const anchors = () => [
    {name: 'CORE', obj: core, local: [0, 0, 0]},
    {name: 'COIL ARRAY', obj: windOut, local: [R_COIL + .3, 0, 0]},
    {name: 'HOUSING', obj: housingParts[0], local: [1.5, 0, .05]},
    {name: 'BACK PLATE', obj: board, local: [.7, .7, 0]},
    {name: 'FASTENERS', obj: bolts, local: [1.15, 0, FRONT*1.05]},
  ];

  function update(t, dt, s) {
    const {color, energy, level, amp} = s;
    const active = !!s.active;                           // speaking or thinking: the only times a clean reactor moves by itself
    hudMat.uniforms.uMode.value = s.modeI || 0; hudMat.uniforms.uProg.value = s.prog == null ? -1 : s.prog;
    for (const [m, gain] of colored) m.color.copy(color).multiplyScalar(gain);
    shared.uTime.value = t; shared.uEnergy.value = energy; shared.uColor.value.copy(color);
    for (const m of shaders) { const u = m.uniforms;
      if (u.uTime) u.uTime.value = t; if (u.uColor && u.uColor !== shared.uColor) u.uColor.value.copy(color);
      if (u.uAmp) u.uAmp.value = amp; if (u.uEnergy && u.uEnergy !== shared.uEnergy) u.uEnergy.value = energy; if (u.uLevel) u.uLevel.value = level; }
    if (bootT < 1) bootT = Math.min(1, bootT + dt*.55);
    const bootE = bootT*bootT*(3 - 2*bootT);
    hudMat.uniforms.uBoot.value = bootE;

    const dim = 1 - .7*slp.k;                            // asleep: the lights drop to 30%
    coreLight.color.copy(color); coreLight.intensity = (2.4 + 4*amp)*(.3 + .7*bootE)*dim;
    backLight.color.copy(color); backLight.intensity = (1 + 2*amp)*dim;
    spin.rotation.z += ((clean ? .0175 : .1 + .5*energy) + (1 - bootE)*3)*dt*(slp.k > .5 ? .35 : 1);

    // core: breathe, shimmer, flare with the voice
    const shimmer = .06*Math.sin(t*13.1) + .04*Math.sin(t*7.3 + 1.7) + .03*Math.sin(t*23.7);
    const pulse = 1 + (clean ? .03 : .05)*Math.sin(t*2.2) + .3*level + shimmer*amp + .08*Math.sin(t*Math.PI/2)*slp.k;   // asleep: one breath every 4 s
    core.scale.setScalar(pulse); heart.scale.setScalar(.9 + .5*amp + shimmer);
    coronaMat.uniforms.uScale.value = 1.7 + 1.6*amp + .12*Math.sin(t*1.7);
    coronaMat.uniforms.uGain.value = (.45 + .8*amp)*bootE*dim;
    halo.material.color.copy(color); halo.scale.setScalar(5.6 + 2.6*amp); halo.material.opacity = (.12 + .3*amp)*bootE*dim;

    // drum: a bright chase runs round the segments; during boot they light in turn
    const chase = clean ? t*2.2 : t*(1 + 3*energy), chaseOn = clean && !active ? 0 : 1;
    segMats.forEach((m, i) => { const ph = Math.cos(chase - i*Math.PI*2/10);
      const on = bootT < 1 ? THREE.MathUtils.clamp(bootT*10*1.2 - i, 0, 1) : 1;
      m.emissive.copy(color); m.emissiveIntensity = on*(.9 + chaseOn*1.4*Math.pow(Math.max(0, ph), 3) + 1.2*level + .4*amp)*(.35 + .65*dim); });
    boardMat.emissive.copy(color); boardMat.emissiveIntensity = (.45 + .6*Math.pow(.5 + .5*Math.sin(t*1.3), 2) + 1.1*amp)*bootE;
    ledsF.material.opacity = clean ? .7 : .45 + .55*Math.abs(Math.sin(t*2.5));
    ledsB.material.opacity = clean ? .7 : .45 + .55*Math.abs(Math.cos(t*1.9));

    // aperture: counter-rotates and irises with the voice
    blades.rotation.z -= (clean ? (active ? .25 : 0) : .25 + .7*energy)*dt;
    const open = .47 + (clean && !active ? 0 : .08*Math.sin(t*1.6)) + .14*level + (1 - bootE)*.2;
    for (let i = 0; i < N_BLADES; i++) { const a = i/N_BLADES*Math.PI*2;
      bladeMesh.setMatrixAt(i, place(Math.cos(a)*open, Math.sin(a)*open, (i % 2)*.014, 0, 0, a + Math.PI/2 + .6)); }
    bladeMesh.instanceMatrix.needsUpdate = true;

    gyros.forEach(g => { g.a += g.w*(.8 + 1.5*energy)*dt; g.g.rotation.z += g.w*.25*dt;
      g.bead.position.set(Math.cos(g.a)*g.r, Math.sin(g.a)*g.r, 0); g.bead.scale.setScalar(.26 + .25*amp);
      g.ring.material.opacity = (.3 + .35*amp)*bootE; });
    motes.mat.uniforms.uOpacity.value = (.55 + .6*amp)*bootE;

    // arcs: short-lived jagged discharges between neighbouring coils
    for (const A of arcs) {
      if (t > A.next && !clean) {
        A.until = t + .06 + .07*Math.random(); A.next = t + .2 + Math.random()*(1.6 - 1.3*amp);
        const i = Math.floor(Math.random()*10), a0 = i/10*Math.PI*2 + .2, a1 = (i + 1)/10*Math.PI*2 - .2, z = (Math.random() - .5)*DEPTH*.8;
        for (let k = 0; k < 16; k++) { const f = k/15, a = a0 + (a1 - a0)*f, jit = (k > 0 && k < 15) ? 1 : 0;
          const r = R_COIL + .26 + .22*Math.sin(f*Math.PI) + (Math.random() - .5)*.14*jit;
          A.p[k*3] = Math.cos(a)*r; A.p[k*3 + 1] = Math.sin(a)*r; A.p[k*3 + 2] = z + (Math.random() - .5)*.12*jit; }
        A.l.geometry.attributes.position.needsUpdate = true;
      }
      A.l.visible = !clean && t < A.until;
    }
    if (s.waveT < 1) { wave.scale.setScalar(.9 + 2.8*s.waveT); wave.material.opacity = (1 - s.waveT)*.9; } else wave.material.opacity = 0;

    // shield: a faint rim at rest, flaring on wake, rippling with the voice
    const want = .14 + .48*Math.min(1, level*1.6) + (s.waveT < 1 ? .55*(1 - s.waveT) : 0);
    shieldV += (want - shieldV)*(1 - Math.pow(.02, dt));
    shieldU.uShield.value = shieldV*bootE; shieldU.uLevel.value = level;
    if (!clean) { shield.rotation.y += .05*dt; shield.rotation.x = .2*Math.sin(t*.13); }
    vringU.uLevel.value = level*bootE;
    vring.visible = level > .004 || bootT < 1;
    applyAssembly(dt, t);
  }

  function setParts(parts) {
    for (const [part, hex] of Object.entries(parts || {})) {
      if (!PARTS[part]) continue;
      const c = FX.lin(THREE, hex || DEFAULTS[part]);
      for (const m of PARTS[part]) m.color.copy(c);
    }
  }

  // handles for plugins (orb skins, the music visualiser): they may hide or
  // add things, never rebuild the reactor
  const parts = {spin, core, heart, flare, halo, blades, ring, ringGlow, gyros, motes, wave, hudMesh: hud, segMats, boardMat,
    coreLight, backLight, plasmaMat, coronaMat, PARTS, vringU, shieldU};
  return {update, setParts, boot, colored, sprite, glowTex, coreLight, spin, hud: hudMat, DEFAULTS, shield, vring, parts,
    assemble, asmK: () => Math.max(asmK(), slp.calm ? 0 : slp.k), asmPhase: () => asm ? asm.t / asm.dur : -1, booting: () => bootT < 1,
    setClean, isClean: () => clean, sleep, sleepK: () => slp.calm ? 0 : slp.k, sleeping: () => slp.on || slp.k > .001, sleepSettled: () => slp.on && slp.k > .98 && !slp.calm, anchors};
}

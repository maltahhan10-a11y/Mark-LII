// The Helix Core itself: twelve layers on one axis, each moving on its own. helix() makes it, update() moves it.
import * as THREE from 'three';
import {planetAngle, ringAngle} from './gears.js';
import {metals, studio} from './metal.js';
import {letter, lights} from './light.js';
import {ARMS, arm, build, CELL, ORBIT, platePlace, TEETH} from './parts.js';
import {iris} from './iris.js';
import {CELL_R, CELLS, LAYERS} from './layers.js';
import {born} from './states.js';

const TAU = Math.PI * 2, ARCS = 6, JOINTS = 15, KEY = [-3, 4, 5], FILL = [4.5, .5, 3];

export function helix(renderer, scene, {full, font}) {
  const keyWay = new THREE.Vector3(...KEY).normalize(), fillWay = new THREE.Vector3(...FILL).normalize();
  const mat = metals(), part = build(mat, full), lit = lights(full, keyWay), L = {}, root = new THREE.Group(), float = new THREE.Group(), still = o => { o.matrixAutoUpdate = false; o.updateMatrix(); return o; };
  mat.uniforms.uLev.value = lit.u.uLev.value;
  scene.environment = studio(renderer); scene.environmentIntensity = 1.35;
  const sun = (c, k, x, y, z) => { const l = new THREE.DirectionalLight(c, k); l.position.set(x, y, z); scene.add(l); return l; };
  const key = sun('#ffe9d2', 2.3, ...KEY); sun('#5fd6ff', .7, 4, -1, -3); sun('#8f7bff', .4, 1, 5, -1); scene.add(new THREE.AmbientLight('#9fb4cc', .10));
  // One soft shadow, from the key light: each layer darkens the one behind it.
  const shade = key.shadow, sc = shade.camera; shade.mapSize.set(1024, 1024);      // the spec says 2048: that is 40 MB more for a softer edge nobody sees
  sc.left = sc.bottom = -1.35; sc.right = sc.top = 1.35; sc.near = 4; sc.far = 10; shade.bias = -.0016; shade.normalBias = .010; shade.radius = 1.6; sc.updateProjectionMatrix();

  for (const [name, z] of LAYERS) { const g = L[name] = new THREE.Group(); g.position.z = z; (name === 'cradle' ? root : float).add(g); if (part[name]?.still) g.add(still(part[name].still)); }
  root.add(float); scene.add(root); letter(lit.mat, font, full);
  const mesh = (geo, m, order = 0) => { const o = new THREE.Mesh(lit.geo[geo], lit.mat[m]); o.renderOrder = order; return o; };
  for (const o of [part.turbine.still, part.turbine.blades, part.stator.still, part.stator.vanes, part.cradle.still]) o.castShadow = false;      // nothing behind them is worth a shadow

  if (part.cradle.board) L.cradle.add(still(part.cradle.board));
  // the rotor, with the streaks that stand in for blades too fast to see
  const rotor = new THREE.Group(); rotor.add(part.turbine.still, still(part.turbine.blades)); L.turbine.add(rotor);
  const blur = mesh('blur', 'blur', 2); blur.position.z = .03; still(blur); L.turbine.add(blur); L.stator.add(still(part.stator.vanes));
  // the gears: the ring is fixed, turned once so its teeth fall into the planets' gaps
  const planets = part.gears.planet; part.gears.still.rotation.z = ringAngle(TEETH.sun, TEETH.planet, TEETH.ring, 0); part.gears.still.updateMatrix(); L.gears.add(part.gears.sun, planets, part.gears.carrier);
  L.balance.add(part.balance.wheel, part.balance.spring);
  // the light in the middle, level with the lens, and the collar of twenty-four blocks round it
  const heart = new THREE.Group(), core = mesh('core', 'core'), shell = mesh('shell', 'shell', 3), flare = mesh('flare', 'flare', 8), lattice = new THREE.LineSegments(lit.geo.lattice, lit.mat.lattice);
  lattice.renderOrder = 3; flare.frustumCulled = false; heart.add(core, shell, lattice, flare); L.core.add(heart, ...part.core.rings);
  const collar = new THREE.InstancedMesh(lit.geo.collar, lit.mat.collar, 24), spot = new THREE.Matrix4(); for (let i = 0; i < 24; i++) collar.setMatrixAt(i, spot.makeRotationZ(Math.PI / 2 - (i + .5) / 24 * TAU));
  collar.position.z = .12; collar.frustumCulled = false; L.core.add(still(collar));
  const rings = mesh('lens', 'lens', 4); rings.frustumCulled = false; L.lens.add(still(rings));
  // the cells: the wound metal and the glass share one set of places
  const plasma = mesh('plasma', 'plasma'), dust = new THREE.Points(lit.geo.dust, lit.mat.dust), cage = new THREE.Group(), glass = new THREE.InstancedMesh(lit.geo.cell, lit.mat.cell, CELLS), wound = part.cells.cage;
  glass.instanceMatrix = wound.instanceMatrix; glass.frustumCulled = false; dust.renderOrder = 5; dust.frustumCulled = false; [plasma, dust, wound, glass].forEach(still); cage.add(part.cells.still, wound, glass); L.cells.add(plasma, dust, cage);
  const shutter = iris(mat); L.iris.add(still(shutter.mesh));
  const engraved = mesh('engraved', 'engraved', 1); engraved.position.z = .0462; engraved.scale.set(1.12, 1.12, 1); const {plates, arms} = part.bezel; L.bezel.add(still(engraved), still(plates), still(arms));
  // the hologram: the outer ring with its lettering, the quick inner arcs, the voice bars. The small orb has no room for letters, so its rings sit closer.
  const outer = new THREE.Group(), inner = new THREE.Group(), bars = new THREE.Mesh(lit.geo.bars, lit.mat.bars), R = full ? {thin: [1.046, 1.268], arcs: 1.230, inner: 1.004, w: 1, bars: 1.312} : {thin: [1.262], arcs: 1.232, inner: 1.185, w: 1.5, bars: 1.285};
  bars.renderOrder = 6; bars.frustumCulled = false; lit.mat.bars.uniforms.uFrom.value = R.bars;
  const arcs = (list, m) => { const o = new THREE.Mesh(joined(list.map(([r, w, a, b]) => new THREE.RingGeometry(r, r + w, Math.max(8, Math.round(128 * (b - a))), 1, a * TAU, (b - a) * TAU))), m); o.renderOrder = 6; return still(o); };
  const thin = lit.mat.hud, bold = lit.mat.hud.clone(); bold.uniforms = {...lit.mat.hud.uniforms, uK: {value: 1.15}}; thin.uniforms.uK.value = .55;
  if (full) outer.add(still(mesh('print', 'print', 6)));
  outer.add(arcs(R.thin.map(r => [r, .003 * R.w, 0, 1]), thin), arcs([[.08, .33], [.46, .57], [.62, .645], [.70, .87], [.93, 1]].map(([a, b]) => [R.arcs, .009 * R.w, a, b]), bold));
  inner.add(arcs([[.02, .19], [.27, .40], [.52, .74], [.83, .93]].map(([a, b]) => [R.inner, .010 * R.w, a, b]), bold)); L.hud.add(outer, inner, bars); if (full) L.hud.scale.setScalar(1.15);
  // lightning: six ribbons in one buffer that is made once and written over
  const bolt = new THREE.BufferGeometry(), bp = new Float32Array(ARCS * JOINTS * 6), side = new Float32Array(ARCS * JOINTS * 2), bi = [];
  for (let k = 0; k < ARCS * JOINTS; k++) { side[k * 2] = -1; side[k * 2 + 1] = 1; if (k % JOINTS < JOINTS - 1) bi.push(k * 2, k * 2 + 1, k * 2 + 2, k * 2 + 1, k * 2 + 3, k * 2 + 2); }
  bolt.setAttribute('position', new THREE.BufferAttribute(bp, 3).setUsage(THREE.DynamicDrawUsage)); bolt.setAttribute('side', new THREE.BufferAttribute(side, 1)); bolt.setIndex(bi);
  const lightning = still(new THREE.Mesh(bolt, lit.mat.arc)); lightning.frustumCulled = false; lightning.renderOrder = 7; lightning.visible = false; float.add(lightning);
  let struck = 0;
  const eye = new THREE.Vector3(), p = new THREE.Vector3(), q = new THREE.Vector3(), dir = new THREE.Vector3(), out = new THREE.Vector3();
  function strike(n) {                                                // from the plasma ring in to the core, over the top of everything between
    for (let k = 0; k < n; k++) {
      const a = Math.random() * TAU, b = a + (Math.random() - .5) * .9, z0 = L.cells.position.z + .10, z1 = L.lens.position.z;
      for (let j = 0; j < JOINTS; j++) {
        const t = j / (JOINTS - 1), r = .62 + (.09 - .62) * t, w = a + (b - a) * t, kink = j && j < JOINTS - 1 ? .036 : 0;
        q.set(Math.cos(w) * r + (Math.random() - .5) * kink, Math.sin(w) * r + (Math.random() - .5) * kink, z0 + (z1 - z0) * t + .09 * Math.sin(t * Math.PI) + (Math.random() - .5) * kink);
        dir.subVectors(q, j ? p : eye).normalize(); out.subVectors(eye, q).cross(dir).normalize().multiplyScalar(.0065 * (1 - .45 * t));
        const o = (k * JOINTS + j) * 6;
        bp[o] = q.x - out.x; bp[o + 1] = q.y - out.y; bp[o + 2] = q.z - out.z; bp[o + 3] = q.x + out.x; bp[o + 4] = q.y + out.y; bp[o + 5] = q.z + out.z;
        p.copy(q);
      }
    }
    bolt.setDrawRange(0, n * (JOINTS - 1) * 6); bolt.attributes.position.needsUpdate = true;
  }

  const spin = new THREE.Object3D(), u = lit.u, m = mat.uniforms, lamps = m.uLamp.value, back = new THREE.Matrix4(), turnBack = new THREE.Matrix3(); let tilted = -1, hinged = -1;
  function update(s, camera) {
    const open = s.open.x, t = s.t, c = s.phase * .25, b = s.born < 2.5 ? born(s.born) : null, small = 1 - Math.min(1, open * 1.4), talk = s.talk;
    for (const [name, z, away] of LAYERS) L[name].position.z = z + away * s.far[name].x + s.pulled[name].x * .2;
    // he floats and tilts as one solid body, never quite straight on
    const sway = s.calm ? 0 : s.sway * small;
    float.position.set(0, (s.calm ? 0 : .012 * Math.sin(t * TAU * .4)) * (1 - .3 * s.amber) + (s.pet ? Math.sin(t * 1.6) * .03 : 0), -s.rise.x * .5); float.scale.setScalar(1 + s.flare * .012 + s.amp * talk * .006);
    float.rotation.set(s.pose[1].x * small + sway * (.075 * Math.sin(.23 * t + 1.1) + .02 * Math.sin(.71 * t)) + s.look[1] * .105 * small, s.pose[0].x * small + sway * (.11 * Math.sin(.31 * t) + .03 * Math.sin(.83 * t)) + s.look[0] * .105 * small, sway * .015 * Math.sin(.19 * t));
    L.cradle.rotation.set(float.rotation.x, float.rotation.y, 0); L.cradle.position.set(Math.sin(float.rotation.y) * L.cradle.position.z * small, -Math.sin(float.rotation.x) * L.cradle.position.z * small, L.cradle.position.z);      // the cradle turns with him but does not bob
    rotor.rotation.z = s.phase * .9 * (s.hover ? 1.1 : 1); L.stator.rotation.z = -s.stator * .12;
    part.gears.carrier.rotation.z = c; part.gears.sun.rotation.z = 3 * c;
    for (let i = 0; i < 6; i++) { const a = i / 6 * TAU + c; spin.position.set(ORBIT * Math.cos(a), ORBIT * Math.sin(a), 0); spin.rotation.z = planetAngle(TEETH.sun, TEETH.planet, a, 3 * c); spin.updateMatrix(); planets.setMatrixAt(i, spin.matrix); }
    planets.instanceMatrix.needsUpdate = true;
    const swing = Math.sin(s.beat) * (1 - .54 * s.amber); part.balance.wheel.rotation.z = 1.3 * swing; part.balance.spring.rotation.z = .5 * swing; part.balance.spring.scale.setScalar(1 + .025 * swing);
    const [g1, g2, g3] = part.core.rings, wide = s.far.core.x * .35; g1.rotation.set(.34 * Math.sin(s.phase * .53) + wide, .30 * Math.cos(s.phase * .41), s.phase * .12); g2.rotation.set(.55 * Math.cos(s.phase * .47), .50 * Math.sin(s.phase * .61) + wide, 0); g3.rotation.set(.8 * Math.sin(s.phase * .71 + 1) - wide, .7 * Math.cos(s.phase * .57), 0);
    const breath = 1 + .05 * Math.sin(t * 2.2), size = (1 + s.amp * .18) * breath * (b ? .2 + .8 * b.core : 1);
    core.scale.setScalar(size); shell.scale.setScalar(size); lattice.scale.setScalar(size); flare.scale.setScalar(1.05 * size * Math.min(1.15, .45 + .6 * s.gain) * Math.min(1, Math.max(.001, s.iris.x * 1.7))); lattice.rotation.set(s.phase * .31, s.phase * .47, s.phase * .2);
    cage.rotation.z = s.cage * .08;
    const mid = s.far.cells.x, lean = .1 * Math.sin(Math.PI * Math.min(1, Math.max(0, mid))); if (Math.abs(lean - tilted) > 1e-4) { tilted = lean; for (let i = 0; i < CELLS; i++) wound.setMatrixAt(i, CELL.at(i, lean)); wound.instanceMatrix.needsUpdate = true; }
    // the armour breathes: each plate stands out a little, in a wave while he thinks, with his voice while he talks
    L.bezel.position.x = s.shake > 0 ? .011 * Math.sin(t * 95) * s.shake : 0;
    for (let i = 0; i < 12; i++) { const k = s.arm.x * (.55 + .45 * Math.sin(t * (1.1 + 2.6 * s.violet) - i * TAU / 12 * 2)); plates.setMatrixAt(i, platePlace(i, .030 * k, .020 * k, spot)); } plates.instanceMatrix.needsUpdate = true;
    const up = s.clamp.x * .95; if (Math.abs(up - hinged) > 1e-4) { hinged = up; ARMS.forEach((a, i) => arms.setMatrixAt(i, arm(up)(a))); arms.instanceMatrix.needsUpdate = true; }
    outer.rotation.z = -t * .05 * (s.calm ? .4 : 1) + s.far.hud.x * Math.PI / 2; inner.rotation.z = s.phase * .18; shutter.set(Math.min(1.05, Math.max(0, s.iris.x)));

    // the light
    const k = s.power, breathe = 1 + .15 * Math.sin(t * 1.5), steady = s.gain + s.kick * s.kick * .3 + s.flare * .4, blink = s.amber > .8 ? .55 + .45 * Math.sign(Math.sin(t * TAU * 1.2)) : 1;
    u.uC.value.copy(s.colour); u.uT.value = s.phase; u.uPower.value = k; u.uGain.value = steady * (b ? b.collar : 1); u.uSpeed.value = s.speed; u.uHud.value = s.hud * (b ? b.hud : 1); u.uBars.value = Math.min(1, s.bars * 2.4 + talk * .6); u.uTalk.value = talk;
    u.uAmp.value = s.mode === 'speaking' ? Math.max(.10, s.amp) : s.bars * .35 + s.amp * .65; u.uLev.value.set(s.cells); u.uPlasma.value = b ? b.plasma : 1; u.uSpread.value = s.far.lens.x;
    u.uLens.value.set(...(b ? [0, 1, 2, 3].map(b.lens) : [1, 1, 1, 1])).multiplyScalar(s.amber > .5 ? .8 + .2 * Math.sin(t * 37) * Math.sin(t * 13) : 1);
    m.uGlow.value.copy(s.colour).multiplyScalar(.55 + .5 * k); m.uChase.value = s.phase * 4 * (1 - s.amber); m.uTalk.value = talk; m.uDraw.value = b ? b.ring : 1; m.uCage.value = cage.rotation.z;
    lamps.set((s.amber > .8 ? 1.2 * blink : (1.1 + .35 * Math.sin(t * 1.5) + talk * s.amp * .9 - float.position.y * 14) * (1 + open * .8)), 1.9 * breathe * steady * (b ? b.hull : 1), 2.1 * breathe * steady * (b ? b.hull : 1), 2.3 * (b ? (Math.sin(t * 30) > 0 ? 1 : b.hud) : 1));
    // where the glowing rings are now, so the metal round them is lit from the right place
    const at = n => L[n].position.z; m.uZ.value.set(at('core') + .12, at('core') + .135, at('cells'), at('cradle') + .03); m.uFall.value.set(.75 * k, .62 * u.uGain.value, .95 * steady, .42 * lamps.x * (1 - .6 * small)); m.uShut.value = small; m.uWave.value.set(s.wave.r, s.wave.k * 1.5, 320);
    root.updateMatrixWorld(); back.copy(float.matrixWorld).invert(); m.uFloat.value.copy(back); m.uEye.value.copy(camera.position).applyMatrix4(back); turnBack.setFromMatrix4(back); m.uKey.value.copy(keyWay).applyMatrix3(turnBack).normalize(); m.uFill.value.copy(fillWay).applyMatrix3(turnBack).normalize(); eye.copy(m.uEye.value);
    bars.visible = s.bars > .02 || talk > .02; blur.visible = s.speed > 2; dust.visible = !s.calm; lightning.visible = s.arcs > 0 && !b;
    if (s.arcs) { if (t - struck > 1 / 12 || t < struck) { struck = t; strike(s.arcs); } lit.mat.arc.uniforms.uArc.value = (s.arcs > 2 ? 1 : .45) * (.75 + .25 * Math.sin(t * 71)); }
    shade.intensity = small;
  }
  return {root, float, layers: L, part, lit, mat, key, update, parts: {dust, bars, lightning, blur, rotor, planets, shutter, core, plates, arms, cage, glass, collar}};
}

function joined(list) {
  const p = [], i = []; let n = 0;
  for (const g of list) { p.push(...g.attributes.position.array); for (const k of g.index.array) i.push(k + n); n += g.attributes.position.count; }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3)); g.setIndex(i); return g;
}

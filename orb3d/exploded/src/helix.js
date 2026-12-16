// The Helix Core itself: ten layers on one axis, each moving on its own. build() makes it, update() moves it.
import * as THREE from 'three';
import {planetAngle, ringAngle} from './gears.js';
import {metals, studio} from './metal.js';
import {letter, lights} from './light.js';
import {build, ORBIT, TEETH} from './parts.js';
import {iris} from './iris.js';
import {travel} from './states.js';

const TAU = Math.PI * 2;
// name, depth when whole, how far it travels, what the label says
export const LAYERS = [
  ['base', -.22, -1.75, '01', 'Heat-sink base plate', 'Graphite plate, 72 fins, 36 vent slots, panel grooves'],
  ['turbine', -.14, -1.38, '02', 'Turbine rotor', '40 heat-tinted blades, 24 bolts, light dashes on the tips'],
  ['stator', -.09, -1.08, '03', 'Stator vane ring', '28 vanes leaning the other way, nearly still'],
  ['gears', -.04, -.72, '04', 'Planetary gear stage', 'Sun 24T, six 12T planets in gold settings, blued screws'],
  ['balance', .01, -.36, '05', 'Balance regulator', 'Brass wheel, blued timing screws, blue hairspring'],
  ['core', .02, .08, '06', 'Singularity core', 'White-hot core, spinning lattice, star flare, 3 gimbals'],
  ['coil', .07, .55, '07', 'Plasma ring and coil cage', 'Plasma ring wrapped by 18 canted helix coils'],
  ['iris', .215, 1.02, '08', 'Iris shutter', '9 blades: opens on wake, closes on error'],
  ['bezel', .255, 1.42, '09', 'Crown bezel', 'Knurled titanium, polished chamfers, engraved serial ring'],
  ['hud', .33, 1.85, '10', 'Holographic HUD', 'Turning telemetry and a voice meter'],
];
const ARCS = 6, JOINTS = 15;

export function helix(renderer, scene, {full, font}) {
  const mat = metals(), part = build(mat), lit = lights(full), L = {}, root = new THREE.Group(), still = o => { o.matrixAutoUpdate = false; o.updateMatrix(); return o; };
  scene.environment = studio(renderer); scene.environmentIntensity = 1.5;
  const sun = (c, k, x, y, z) => { const l = new THREE.DirectionalLight(c, k); l.position.set(x, y, z); scene.add(l); };
  sun('#ffe2c0', 2.0, -3, 4, 5); sun('#5fd6ff', .6, 4, -1, -3); sun('#8f7bff', .35, 1, 5, -1); scene.add(new THREE.AmbientLight('#9fb4cc', .12));
  for (const [name, z] of LAYERS) { const g = L[name] = new THREE.Group(); g.position.z = z; root.add(g); if (part[name]?.still) g.add(still(part[name].still)); }
  scene.add(root);
  letter(lit.mat, font, full);
  const M = (geo, m, order = 0) => { const o = new THREE.Mesh(lit.geo[geo], lit.mat[m]); o.renderOrder = order; return o; };

  // 02 rotor, with the streaks that stand in for blades too fast to see
  const rotor = new THREE.Group(); rotor.add(L.turbine.children[0], still(part.turbine.blades)); L.turbine.add(rotor);
  const blur = M('blur', 'blur', 2); blur.position.z = .03; still(blur); L.turbine.add(blur);
  // 04 gears: the ring is fixed, turned once so its teeth fall into the planets' gaps
  const planets = new THREE.InstancedMesh(part.gears.planet.geometry, mat.copies, 6); planets.frustumCulled = false;
  L.gears.children[0].rotation.z = ringAngle(TEETH.sun, TEETH.planet, TEETH.ring, 0); L.gears.children[0].updateMatrix();
  L.gears.add(part.gears.sun, planets, part.gears.carrier);
  // 05
  L.balance.add(part.balance.wheel, part.balance.spring);
  // 06 the light in the middle
  const core = M('core', 'core'), shell = M('shell', 'shell', 3), flare = M('flare', 'flare', 8), lattice = new THREE.LineSegments(lit.geo.lattice, lit.mat.lattice);
  lattice.renderOrder = 3; flare.frustumCulled = false; L.core.add(core, shell, lattice, flare, ...part.core.rings);
  // 07
  const plasma = M('plasma', 'plasma'), mist = M('mist', 'mist', 4), dust = new THREE.Points(lit.geo.dust, lit.mat.dust);
  dust.renderOrder = 5; dust.frustumCulled = false; [plasma, mist, dust].forEach(still); L.coil.add(plasma, mist, dust, part.coil.cage);
  // 08
  const shutter = iris(mat); L.iris.add(still(shutter.mesh));
  // 09
  const engraved = M('engraved', 'engraved', 1); engraved.position.z = .0462; L.bezel.add(still(engraved));
  // 10 the hologram: the outer ring with its lettering, the quick inner arcs, the voice bars
  const outer = new THREE.Group(), inner = new THREE.Group(), bars = new THREE.Mesh(lit.geo.bars, lit.mat.bars), print = M('print', 'print', 6);
  bars.renderOrder = 6; bars.frustumCulled = false;
  const arcs = (list, m) => { const o = new THREE.Mesh(joined(list.map(([r, w, a, b]) => new THREE.RingGeometry(r, r + w, Math.max(8, Math.round(128 * (b - a))), 1, a * TAU, (b - a) * TAU))), m); o.renderOrder = 6; return still(o); };
  const thin = lit.mat.hud, bold = lit.mat.hud.clone(); bold.uniforms = {...lit.mat.hud.uniforms, uK: {value: 1.25}}; thin.uniforms.uK.value = .55;
  outer.add(still(print), arcs([[1.046, full ? .003 : .006, 0, 1], [1.268, full ? .003 : .006, 0, 1]], thin), arcs([[1.230, .009, .08, .33], [1.230, .009, .46, .57], [1.230, .009, .62, .645], [1.230, .009, .70, .87], [1.230, .009, .93, 1.0]], bold));
  inner.add(arcs([[1.004, .010, .02, .19], [1.004, .010, .27, .40], [1.004, .010, .52, .74], [1.004, .010, .83, .93]], bold));
  L.hud.add(outer, inner, bars);
  // lightning: six ribbons in one buffer that is made once and written over
  const bolt = new THREE.BufferGeometry(), bp = new Float32Array(ARCS * JOINTS * 6), side = new Float32Array(ARCS * JOINTS * 2), bi = [];
  for (let k = 0; k < ARCS * JOINTS; k++) { side[k * 2] = -1; side[k * 2 + 1] = 1; if (k % JOINTS < JOINTS - 1) bi.push(k * 2, k * 2 + 1, k * 2 + 2, k * 2 + 1, k * 2 + 3, k * 2 + 2); }
  bolt.setAttribute('position', new THREE.BufferAttribute(bp, 3).setUsage(THREE.DynamicDrawUsage)); bolt.setAttribute('side', new THREE.BufferAttribute(side, 1)); bolt.setIndex(bi);
  const lightning = still(new THREE.Mesh(bolt, lit.mat.arc)); lightning.frustumCulled = false; lightning.renderOrder = 7; lightning.visible = false; root.add(lightning);
  let struck = 0;
  const eye = new THREE.Vector3(), p = new THREE.Vector3(), q = new THREE.Vector3(), dir = new THREE.Vector3(), out = new THREE.Vector3();
  function strike(n, camera) {
    root.worldToLocal(eye.copy(camera.position));
    for (let k = 0; k < n; k++) {
      const a = Math.random() * TAU, b = a + (Math.random() - .5) * .9, z0 = L.coil.position.z, z1 = L.core.position.z + .05;
      for (let j = 0; j < JOINTS; j++) {
        const t = j / (JOINTS - 1), r = .46 + (.10 - .46) * t, w = a + (b - a) * t, kink = j && j < JOINTS - 1 ? .030 : 0;
        q.set(Math.cos(w) * r + (Math.random() - .5) * kink, Math.sin(w) * r + (Math.random() - .5) * kink, z0 + (z1 - z0) * t + .06 * Math.sin(t * Math.PI) + (Math.random() - .5) * kink);
        dir.subVectors(q, j ? p : eye).normalize(); out.subVectors(eye, q).cross(dir).normalize().multiplyScalar(.0065 * (1 - .45 * t));
        const o = (k * JOINTS + j) * 6;
        bp[o] = q.x - out.x; bp[o + 1] = q.y - out.y; bp[o + 2] = q.z - out.z; bp[o + 3] = q.x + out.x; bp[o + 4] = q.y + out.y; bp[o + 5] = q.z + out.z;
        p.copy(q);
      }
    }
    bolt.setDrawRange(0, n * (JOINTS - 1) * 6); bolt.attributes.position.needsUpdate = true;
  }

  const spin = new THREE.Object3D(), u = lit.u;
  function update(s, camera) {
    const open = s.open.x, t = s.t, c = s.phase * .25;
    for (const [name, z, away] of LAYERS) L[name].position.z = z + away * travel(open, away);
    rotor.rotation.z = s.phase * .9; L.stator.rotation.z = -s.stator * .12;
    part.gears.carrier.rotation.z = c; part.gears.sun.rotation.z = 3 * c;
    for (let i = 0; i < 6; i++) { const a = i / 6 * TAU + c; spin.position.set(ORBIT * Math.cos(a), ORBIT * Math.sin(a), 0); spin.rotation.z = planetAngle(TEETH.sun, TEETH.planet, a, 3 * c); spin.updateMatrix(); planets.setMatrixAt(i, spin.matrix); }
    planets.instanceMatrix.needsUpdate = true;
    const swing = Math.sin(s.beat); part.balance.wheel.rotation.z = 1.3 * swing; part.balance.spring.rotation.z = .5 * swing; part.balance.spring.scale.setScalar(1 + .025 * swing);
    const [g1, g2, g3] = part.core.rings; g1.rotation.set(.34 * Math.sin(s.phase * .53), .30 * Math.cos(s.phase * .41), s.phase * .12); g2.rotation.set(.55 * Math.cos(s.phase * .47), .50 * Math.sin(s.phase * .61), 0); g3.rotation.set(.8 * Math.sin(s.phase * .71 + 1), .7 * Math.cos(s.phase * .57), 0);
    const breath = 1 + .05 * Math.sin(t * 2.2), size = (1 + s.amp * .18) * breath;
    core.scale.setScalar(size); shell.scale.setScalar(size); lattice.scale.setScalar(size); flare.scale.setScalar(1.15 * size * Math.min(1.15, .45 + .6 * s.gain));
    lattice.rotation.set(s.phase * .31, s.phase * .47, s.phase * .2);
    part.coil.cage.rotation.z = s.cage * .08;
    L.bezel.position.x = s.shake > 0 ? .011 * Math.sin(t * 95) * s.shake : 0;
    outer.rotation.z = -t * .05 * (s.calm ? .4 : 1); inner.rotation.z = s.phase * .18;
    shutter.set(Math.min(1.05, Math.max(0, s.iris.x)));
    // the light
    const k = s.power;
    u.uC.value.copy(s.colour); u.uT.value = s.phase; u.uPower.value = k; u.uSpeed.value = s.speed; u.uHud.value = s.hud; u.uBars.value = Math.min(1, s.bars * 2.4 + (s.mode === 'speaking' ? .6 : 0));
    u.uAmp.value = s.mode === 'speaking' ? Math.max(.10, s.amp) : s.bars * .35 + s.amp * .65;
    mat.uniforms.uGlow.value.copy(s.colour).multiplyScalar(.55 + .5 * k); mat.uniforms.uChase.value = s.phase * 4;
    bars.visible = s.bars > .02 || s.mode === 'speaking'; blur.visible = s.speed > 2; dust.visible = s.sway !== null && !s.calm;
    lightning.visible = s.arcs > 0;
    if (s.arcs) { if (t - struck > 1 / 12 || t < struck) { struck = t; strike(s.arcs, camera); } lit.mat.arc.uniforms.uArc.value = (s.arcs > 2 ? 1 : .45) * (.75 + .25 * Math.sin(t * 71)); }
    root.rotation.y = s.look[0] * .25 + (s.calm ? 0 : Math.sin(t * .23) * .035) * (1 - open); root.rotation.x = s.look[1] * .2 + (s.calm ? 0 : Math.cos(t * .19) * .028) * (1 - open);
    root.position.y = s.pet ? Math.sin(t * 1.6) * .04 : 0; root.scale.setScalar(1 + s.flare * .012);
  }
  return {root, layers: L, part, lit, update, parts: {dust, bars, lightning, blur, rotor, planets, shutter, core}};
}

function joined(list) {
  const p = [], i = []; let n = 0;
  for (const g of list) { p.push(...g.attributes.position.array); for (const k of g.index.array) i.push(k + n); n += g.attributes.position.count; }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3)); g.setIndex(i); return g;
}

// The machine: a core in a glass shell, a coil ring, two planetary gear trains, bearing and
// bolt rings, housing plates and a holographic sleeve, all on one axis, so it opens like a watch.
import {useLayoutEffect, useMemo, useRef} from 'react';
import {useFrame, useThree} from '@react-three/fiber';
import * as THREE from 'three';
import {RoomEnvironment} from 'three/examples/jsm/environments/RoomEnvironment.js';
import {gear, plate, planetAngle, ringAngle, ringGear} from './gears.js';
import {live, step} from './state.js';

const TAU = Math.PI * 2;
// name, where it sits when assembled, how far it travels, and how fast it drifts round on its own
export const LAYERS = [
  ['core', 0, 0, 0], ['coil', 0, .42, .05], ['trainA', -.06, -.95, 0], ['bearing', .02, 1.0, -.10], ['trainB', -.16, -1.75, 0],
  ['bolts', .10, 1.65, .04], ['plateF', .18, 2.35, -.03], ['plateR', -.26, -2.5, .03], ['text', .02, 3.05, .12], ['holo', 0, 0, -.05],
];
LAYERS.forEach(([n]) => { live.layers[n] = 0; });

// (pow(0, x) is left undefined by the GPU language, and here it came back as "not a number", which the
// bloom then spread over everything: hence the small floor under every pow in this file.)
// Light along the edges of every part, added to the ordinary metal so it still reflects.
function rim(mat, strength) {
  mat.userData.rim = {value: new THREE.Color()};
  mat.onBeforeCompile = s => {
    s.uniforms.uRim = mat.userData.rim;
    s.fragmentShader = s.fragmentShader.replace('#include <common>', '#include <common>\nuniform vec3 uRim;')
      .replace('#include <emissivemap_fragment>', `#include <emissivemap_fragment>
        totalEmissiveRadiance += uRim * pow(max(1. - saturate(dot(normalize(vViewPosition), normal)), 1e-3), 3.2) * ${strength.toFixed(2)};`)
      // Nothing broken or absurdly bright may reach the bloom, whatever the angle.
      .replace('#include <opaque_fragment>', '#include <opaque_fragment>\ngl_FragColor.rgb = dot(gl_FragColor.rgb, vec3(1.)) < 1e4 ? clamp(gl_FragColor.rgb, 0., 6.) : vec3(0.);');
  };
  return mat;
}

// Brushed round the part, as a lathe leaves it. The direction is worked out from the position, which is
// exact across even the long triangles of a flat ring, where texture coordinates are not.
function turned(mat) {
  const before = mat.onBeforeCompile;
  mat.onBeforeCompile = s => {
    before(s);
    s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vRound;').replace('#include <begin_vertex>', '#include <begin_vertex>\nvRound = normalMatrix * vec3(-position.y, position.x, 0.);');
    s.fragmentShader = s.fragmentShader.replace('uniform vec3 uRim;', 'uniform vec3 uRim; varying vec3 vRound;')
      .replace('#include <normal_fragment_maps>', '#include <normal_fragment_maps>\n{ vec3 T = normalize(vRound - normal * dot(vRound, normal)); tbn = mat3(T, cross(normal, T), normal); }');
  };
  return mat;
}

function useParts() {
  return useMemo(() => {
    const std = (color, rough, metal, r = .5) => rim(new THREE.MeshStandardMaterial({color, roughness: rough, metalness: metal}), r);
    const m = {
      steel: std('#8d99a6', .34, .95), dark: std('#2a3038', .46, .9, .7), brass: std('#b98a45', .32, .95), copper: std('#b8683a', .3, .95, .35),
      // The hero parts only: streaks from the lathe, a heat tint at the edges.
      turned: turned(rim(new THREE.MeshPhysicalMaterial({color: '#333b44', roughness: .40, metalness: 1, anisotropy: .75, iridescence: .16, iridescenceIOR: 1.4, iridescenceThicknessMinimum: 180, iridescenceThicknessMaximum: 320}), .6)),
      light: new THREE.MeshBasicMaterial({toneMapped: false}), soft: new THREE.MeshBasicMaterial({toneMapped: false}), spark: new THREE.MeshBasicMaterial({toneMapped: false}),
      shell: new THREE.ShaderMaterial({transparent: true, depthWrite: false, uniforms: {c: {value: new THREE.Color()}},
        vertexShader: 'varying vec3 n,w;void main(){vec4 p=modelViewMatrix*vec4(position,1.);n=normalMatrix*normal;w=-p.xyz;gl_Position=projectionMatrix*p;}',
        fragmentShader: 'uniform vec3 c;varying vec3 n,w;void main(){vec3 N=normalize(n),V=normalize(w);float f=1.-clamp(dot(N,V),0.,1.);float h=smoothstep(.955,.995,dot(N,normalize(vec3(.35,.5,.8))));gl_FragColor=vec4(c*f*f*.9+h*.7,f*f*.5+h*.5);}'}),
      holo: new THREE.ShaderMaterial({transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending,
        uniforms: {c: {value: new THREE.Color()}, t: {value: 0}, a: {value: 1}, f: {value: 0}},
        vertexShader: 'varying vec3 n,v;varying vec2 u;void main(){u=uv;vec4 p=modelViewMatrix*vec4(position,1.);n=normalize(normalMatrix*normal);v=normalize(-p.xyz);gl_Position=projectionMatrix*p;}',
        // edge glow .45, scan lines 8 to a band, signal speed .45
        fragmentShader: 'uniform vec3 c;uniform float t,a,f;varying vec3 n,v;varying vec2 u;void main(){float e=pow(clamp(1.-abs(dot(n,v)),1e-3,1.),2.);float l=.5+.5*sin((u.y*8.-t*.45)*6.2831*4.);float s=smoothstep(.96,1.,sin((u.y-t*.45*.35)*6.2831));float k=(e*.45+l*l*.05+s*.18)*(1.-f*.4);gl_FragColor=vec4(c*k*a,k*a);}'}),
    };
    const g = {
      core: new THREE.IcosahedronGeometry(.36, 5), shell: new THREE.SphereGeometry(.5, 40, 28),
      coil: new THREE.TorusGeometry(.72, .105, 10, 8, TAU / 10 * .74), wind: new THREE.TorusGeometry(.118, .012, 5, 14), glow: new THREE.TorusGeometry(.72, .05, 8, 8, TAU / 10 * .84),
      sunA: gear(40, .05, .12, {hole: .86}), planetA: gear(16, .05, .13, {hole: .28}), ringA: ringGear(72, .05, .10, .07),
      sunB: gear(56, .04, .10, {hole: .62, windows: 7}), planetB: gear(20, .04, .11, {hole: .3}), ringB: ringGear(96, .04, .10, .08),
      spark: new THREE.OctahedronGeometry(.012), ball: new THREE.SphereGeometry(.052, 12, 8), race: plate(1.52, 1.43, .05), race2: plate(1.29, 1.2, .05),
      bolt: new THREE.CylinderGeometry(.052, .052, .07, 6), screw: new THREE.CylinderGeometry(.026, .03, .09, 8), carrier: plate(2.12, 1.86, .035, .008),
      plateF: plate(2.3, 1.62, .06, .014, 12), plateR: plate(2.34, .78, .05, .012, 24), tick: new THREE.BoxGeometry(.012, .07, .012), pin: new THREE.CylinderGeometry(.07, .07, .2, 12),
      text: new THREE.CylinderGeometry(2.02, 2.02, .2, 96, 1, true), holo: new THREE.CylinderGeometry(2.46, 2.46, 1.0, 72, 1, true),
    };
    g.pin.rotateX(Math.PI / 2); g.bolt.rotateX(Math.PI / 2); g.screw.rotateX(Math.PI / 2); g.text.rotateX(Math.PI / 2); g.holo.rotateX(Math.PI / 2);
    return {m, g};
  }, []);
}

// Many copies, one draw. place(i) -> [x, y, z, turn, scale?]
function Many({geo, mat, n, place, refTo}) {
  const own = useRef(), ref = refTo || own;
  useLayoutEffect(() => {
    const o = new THREE.Object3D();
    for (let i = 0; i < n; i++) { const [x, y, z, a = 0, s = 1] = place(i); o.position.set(x, y, z); o.rotation.set(0, 0, a); o.scale.setScalar(s); o.updateMatrix(); ref.current.setMatrixAt(i, o.matrix); }
    ref.current.instanceMatrix.needsUpdate = true; ref.current.computeBoundingSphere();
  }, []);
  return <instancedMesh ref={ref} args={[geo, mat, n]} frustumCulled={false} />;
}
const round = (n, r, z = 0, off = 0) => i => { const a = (i + off) / n * TAU; return [Math.cos(a) * r, Math.sin(a) * r, z, a]; };

// Letters round a band, drawn once into a small texture.
function bandTexture() {
  const c = document.createElement('canvas'); c.width = 2048; c.height = 48;
  const x = c.getContext('2d'); x.font = '30px "Share Tech Mono", monospace'; x.fillStyle = '#fff'; x.textBaseline = 'middle';
  const line = 'JARVIS   CORE 52   FLUX NOMINAL   GEAR TRAIN 40:16:72   56:20:96   COIL ARRAY 10   BEARING 36   ';
  let at = 0; while (at < 2048) { x.fillText(line, at, 25); at += x.measureText(line).width; }
  const t = new THREE.CanvasTexture(c); t.wrapS = THREE.RepeatWrapping; t.anisotropy = 4; return t;
}

export function Core() {
  const {m, g} = useParts(), root = useRef(), L = useRef({}), {gl, scene, camera} = useThree();
  const sunA = useRef(), ringA = useRef(), planA = useRef(), sunB = useRef(), ringB = useRef(), planB = useRef(), bolts = useRef(), core = useRef(), sparks = useRef();
  const tmp = useMemo(() => ({o: new THREE.Object3D(), c: new THREE.Color()}), []);
  const text = useMemo(() => new THREE.MeshBasicMaterial({map: null, transparent: true, depthWrite: false, side: THREE.DoubleSide, toneMapped: false, blending: THREE.AdditiveBlending}), []);
  useLayoutEffect(() => {
    const pm = new THREE.PMREMGenerator(gl), env = pm.fromScene(new RoomEnvironment(), .06, .1, 100, {size: 64}).texture;
    scene.environment = env; scene.environmentIntensity = .6; pm.dispose();
    document.fonts.load('30px "Share Tech Mono"').finally(() => { text.map = bandTexture(); text.needsUpdate = true; });
    return () => env.dispose();
  }, []);
  const sparkAt = useMemo(() => Array.from({length: 60}, () => { const a = Math.random() * TAU, r = .9 + Math.random() * 1.8; return [Math.cos(a) * r, Math.sin(a) * r, (Math.random() - .5) * 4, 0, .5 + Math.random()]; }), []);

  useFrame((_, delta) => {
    const dt = Math.min(.05, delta); step(dt);
    const s = live, c = s.colour, t = s.t, calm = s.calm;
    for (const [name, at, out, drift] of LAYERS) {
      const o = L.current[name]; if (!o) continue;
      o.position.z = at + out * s.layers[name];
      if (drift) o.rotation.z += drift * dt * (calm ? .2 : 1 + s.mid * 2);
    }
    // the gears: one angle drives both trains, every other is worked out from the tooth counts
    const a = s.turn * .5, b = -s.turn * .36, o = tmp.o;
    sunA.current.rotation.z = a; ringA.current.rotation.z = ringAngle(40, 16, 72, a);
    for (let i = 0; i < 8; i++) { const q = i / 8 * TAU; o.position.set(Math.cos(q) * 1.4, Math.sin(q) * 1.4, 0); o.rotation.set(0, 0, planetAngle(40, 16, q, a)); o.scale.setScalar(1); o.updateMatrix(); planA.current.setMatrixAt(i, o.matrix); }
    planA.current.instanceMatrix.needsUpdate = true;
    sunB.current.rotation.z = b; ringB.current.rotation.z = ringAngle(56, 20, 96, b);
    for (let i = 0; i < 8; i++) { const q = i / 8 * TAU; o.position.set(Math.cos(q) * 1.52, Math.sin(q) * 1.52, 0); o.rotation.set(0, 0, planetAngle(56, 20, q, b)); o.updateMatrix(); planB.current.setMatrixAt(i, o.matrix); }
    planB.current.instanceMatrix.needsUpdate = true;
    bolts.current.rotation.z = .035 * Math.sin(t * 34) * s.wobble;            // bolts shiver for a moment after the rings stop
    // light
    const breath = 1 + .05 * Math.sin(t * 1.5), flick = 1 + s.high * .5 * Math.sin(t * 47);
    const power = s.glow * breath * flick + s.bass * 2.6 + s.flare * 3;
    core.current.scale.setScalar((1 + s.bass * .22 + s.flare * .12) * breath);
    m.light.color.copy(c).multiplyScalar(1.0 + power * .9).lerp(tmp.c.setScalar(1.8 + power * .7), .12);
    m.soft.color.copy(c).multiplyScalar(.5 + power * .75 + s.mid * 1.8);
    m.shell.uniforms.c.value.copy(c).multiplyScalar(.6 + power * .4);
    m.holo.uniforms.c.value.copy(c); m.holo.uniforms.t.value = t; m.holo.uniforms.f.value = s.high;
    m.holo.uniforms.a.value = (.55 + .5 * s.layers.holo) * Math.min(1, s.glow);
    for (const k of ['steel', 'dark', 'brass', 'copper', 'turned']) m[k].userData.rim.value.copy(c).multiplyScalar(.35 + power * .3);
    text.color.copy(c).multiplyScalar(.8 + s.glow * .7);
    m.spark.color.copy(c).multiplyScalar(1.6); sparks.current.rotation.z = t * .05; sparks.current.visible = s.rich && !calm;
    // seen from the side while it is apart, nearly face on when it is whole
    const k = s.layers.trainA, r = root.current.rotation, sway = calm ? 0 : 1;
    r.y = (.16 + .78 * k) + Math.sin(t * .23) * .07 * sway + s.look[0] * .25;
    r.x = (-.12 - .22 * k) + Math.cos(t * .19) * .05 * sway + s.look[1] * .2;
    root.current.scale.setScalar(1 - .30 * k + s.flare * .03);
    root.current.position.y = s.pet ? Math.sin(t * 1.6) * .09 : 0;
  });

  const layer = name => ({ref: o => { if (o) L.current[name] = o; }});
  return <group ref={root}>
    <group {...layer('core')}><mesh ref={core} geometry={g.core} material={m.light} /><mesh geometry={g.shell} material={m.shell} /></group>
    <group {...layer('coil')}>
      <Many geo={g.coil} mat={m.copper} n={10} place={i => [0, 0, 0, i / 10 * TAU]} />
      <Many geo={g.glow} mat={m.soft} n={10} place={i => [0, 0, 0, i / 10 * TAU + TAU / 20 * 1.55]} />
      <Windings geo={g.wind} mat={m.brass} />
    </group>
    <group {...layer('trainA')}>
      <mesh ref={sunA} geometry={g.sunA} material={m.brass} /><mesh ref={ringA} geometry={g.ringA} material={m.steel} />
      <instancedMesh ref={planA} args={[g.planetA, m.steel, 8]} frustumCulled={false} /><Many geo={g.pin} mat={m.soft} n={8} place={round(8, 1.4)} />
    </group>
    <group {...layer('bearing')}><mesh geometry={g.race} material={m.turned} /><mesh geometry={g.race2} material={m.turned} /><Many geo={g.ball} mat={m.steel} n={36} place={round(36, 1.36)} /></group>
    <group {...layer('trainB')}>
      <mesh ref={sunB} geometry={g.sunB} material={m.dark} /><mesh ref={ringB} geometry={g.ringB} material={m.brass} />
      <instancedMesh ref={planB} args={[g.planetB, m.steel, 8]} frustumCulled={false} /><Many geo={g.pin} mat={m.dark} n={8} place={round(8, 1.52)} />
    </group>
    <group {...layer('bolts')}><mesh geometry={g.carrier} material={m.dark} /><group ref={bolts}><Many geo={g.bolt} mat={m.steel} n={24} place={round(24, 1.99, .04)} /><Many geo={g.screw} mat={m.brass} n={48} place={round(48, 1.9, .03, .5)} /></group></group>
    <group {...layer('plateF')}><mesh geometry={g.plateF} material={m.turned} /><Many geo={g.tick} mat={m.soft} n={72} place={i => { const [x, y, , a] = round(72, i % 6 ? 1.70 : 1.72)(i); return [x, y, .045, a - Math.PI / 2, i % 6 ? .7 : 1.4]; }} /></group>
    <group {...layer('plateR')}><mesh geometry={g.plateR} material={m.dark} /><Many geo={g.screw} mat={m.steel} n={24} place={round(24, 2.12, .03)} /></group>
    <group {...layer('text')}><mesh geometry={g.text} material={text} /></group>
    <group {...layer('holo')}><mesh geometry={g.holo} material={m.holo} /></group>
    <group ref={sparks}><Many geo={g.spark} mat={m.spark} n={60} place={i => sparkAt[i]} /></group>
  </group>;
}

// The time left on a running timer, as an arc shrinking clockwise from the top.
export function TimerRing() {
  const ref = useRef(), mat = useMemo(() => new THREE.ShaderMaterial({transparent: true, depthWrite: false, depthTest: false, toneMapped: false,
    uniforms: {c: {value: new THREE.Color()}, f: {value: 1}}, vertexShader: 'varying vec2 p;void main(){p=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
    fragmentShader: 'uniform vec3 c;uniform float f;varying vec2 p;void main(){float u=fract(atan(p.x,p.y)/6.28318+1.);gl_FragColor=vec4(c,u<f?1.:.12);}'}), []);
  useFrame(() => {
    const t = live.timer; ref.current.visible = !!t; if (!t) return;
    const done = t.paused != null ? t.paused : (Date.now() - t.start) / Math.max(1, t.end - t.start), left = t.paused != null ? 1e9 : t.end - Date.now();
    mat.uniforms.f.value = Math.max(0, 1 - done);
    mat.uniforms.c.value.copy(left < 10500 ? tmpWarm : live.colour).multiplyScalar(1.6 + (left < 10500 ? Math.sin(live.t * 12) * .5 : 0));
  });
  return <mesh ref={ref} visible={false} renderOrder={9} material={mat}><ringGeometry args={[2.52, 2.56, 128]} /></mesh>;
}
const tmpWarm = new THREE.Color('#ffab3d');

function Windings({geo, mat}) {                              // seven turns of wire on each of the ten coils
  const ref = useRef();
  useLayoutEffect(() => {
    const o = new THREE.Object3D(); o.rotation.order = 'ZXY';
    for (let i = 0; i < 70; i++) { const a = (Math.floor(i / 7) + (.09 + (i % 7) / 7 * .66)) / 10 * TAU;
      o.position.set(Math.cos(a) * .72, Math.sin(a) * .72, 0); o.rotation.set(Math.PI / 2, 0, a); o.updateMatrix(); ref.current.setMatrixAt(i, o.matrix); }
    ref.current.instanceMatrix.needsUpdate = true;
  }, []);
  return <instancedMesh ref={ref} args={[geo, mat, 70]} frustumCulled={false} />;
}

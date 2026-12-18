// The shutter: nine curved blades in a track. The blades are one flat disc; its shader works out which
// blade lies on top at each point, so the opening is exact at any size and costs one draw.
import * as THREE from 'three';
import {IRIS} from './parts.js';

export function iris(mat) {
  const uniforms = {uOpen: {value: .63}, uTurn: {value: 0}};
  const m = mat.patch(new THREE.MeshStandardMaterial({vertexColors: true, alphaToCoverage: true, side: THREE.DoubleSide}), {
    key: 'iris', uniforms,
    head: `uniform float uOpen, uTurn; uniform mat3 normalMatrix;
      const float BEND = 1.7;
      float leaf(vec2 p, float i) { float a = i / 9. * 6.2831853 + uTurn; return length(p - vec2(cos(a), sin(a)) * (uOpen - BEND)) - BEND; }`,
    colour: `float last = leaf(vAt, 8.), own = -1., over = 0., which = 0., most = -9.;
      for (int i = 0; i < 9; i++) { float d = leaf(vAt, float(i)); most = max(most, d); if (d > 0. && last <= 0.) { own = d; over = -last; which = float(i); } last = d; }
      float soft = max(fwidth(most), 1e-5); diffuseColor.a = clamp(most / soft + .5, 0., 1.); if (diffuseColor.a < .02) discard;
      diffuseColor.rgb *= .55 + .45 * smoothstep(0., .07, over);`,
    // each blade leans a little away from its own edge, and its edge is ground to a thin bright bevel
    normal: `{ float a = which / 9. * 6.2831853 + uTurn, lip = 1. - smoothstep(.004, .011, own); vec3 tilt = normalMatrix * vec3(cos(a), sin(a), 0.);
      normal = normalize(normal - tilt * (.07 + lip * .55) * faceDirection); roughnessFactor = mix(roughnessFactor, .34, lip); }`,
  });
  const g = new THREE.CircleGeometry(.728, 72), n = g.attributes.position.count, c = new THREE.Color('#2b3138'), col = new Float32Array(n * 3), surf = new Float32Array(n * 4);
  for (let i = 0; i < n; i++) { col.set([c.r, c.g, c.b], i * 3); surf.set([.62, .85, .05, 0], i * 4); }
  g.setAttribute('color', new THREE.BufferAttribute(col, 3)); g.setAttribute('surf', new THREE.BufferAttribute(surf, 4));
  const mesh = new THREE.Mesh(g, m); mesh.scale.setScalar(IRIS);      // only as big as the core it covers
  return {mesh, set(open) { uniforms.uOpen.value = .705 * open ** .7; uniforms.uTurn.value = (1 - open) * 1.15; }, uniforms};
}

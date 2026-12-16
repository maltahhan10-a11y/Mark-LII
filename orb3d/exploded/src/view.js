// Where the camera stands: face on while the reactor is whole, and swung round to the side when it is
// apart. Both distances are worked out from the parts themselves, so the whole of it fits any window.
import * as THREE from 'three';
import {LAYERS} from './helix.js';

const SWING = 50 * Math.PI / 180, TILT = 17 * Math.PI / 180, FOV = 30, RADII = {base: .95, turbine: .92, stator: .94, gears: .65, balance: .57, core: .35, coil: .62, iris: .78, bezel: 1.0, hud: 1.30};

export class View {
  constructor() { this.camera = new THREE.PerspectiveCamera(FOV, 1, 1, 40); this.near = 6; this.far = 9; this.mid = new THREE.Vector3(); this.p = new THREE.Vector3(); }
  stand(yaw, tilt, d, at) {
    const c = this.camera; c.position.set(Math.sin(yaw) * Math.cos(tilt), Math.sin(tilt), Math.cos(yaw) * Math.cos(tilt)).multiplyScalar(d).add(at);
    c.lookAt(at); c.updateMatrixWorld(); c.matrixWorldInverse.copy(c.matrixWorld).invert();
  }
  // `reach` is the radius that has to fit face on and `room` how much of the height it may use; when apart,
  // `above` and `below` are the pixels kept clear for the labels
  fit(w, h, reach, room, above, below) {
    const c = this.camera, t = Math.tan(FOV / 2 * Math.PI / 180); c.aspect = w / h; c.updateProjectionMatrix();
    this.near = reach / (t * Math.min(room, w / h)) + .33;
    const free = Math.max(.4, 1 - (above + below) / h), lift = (below - above) / h;
    let d = 9; const at = new THREE.Vector3(), right = new THREE.Vector3(), up = new THREE.Vector3();
    for (let n = 0; n < 12; n++) {                                   // look, see how far the outline is from fitting, step, look again
      this.stand(SWING, TILT, d, at);
      let x0 = 9, x1 = -9, y0 = 9, y1 = -9;
      for (const [name, z, away] of LAYERS) for (let i = 0; i < 24; i++) {
        const a = i / 24 * Math.PI * 2; this.p.set(Math.cos(a) * RADII[name], Math.sin(a) * RADII[name], z + away).project(c);
        x0 = Math.min(x0, this.p.x); x1 = Math.max(x1, this.p.x); y0 = Math.min(y0, this.p.y); y1 = Math.max(y1, this.p.y);
      }
      right.setFromMatrixColumn(c.matrixWorld, 0); up.setFromMatrixColumn(c.matrixWorld, 1);
      at.addScaledVector(right, (x0 + x1) / 2 * d * t * c.aspect).addScaledVector(up, ((y0 + y1) / 2 - lift) * d * t);
      d *= Math.max((x1 - x0) / 2 / .95, (y1 - y0) / 2 / free);
    }
    this.far = d; this.mid.copy(at);
  }
  // k: 0 whole, 1 apart
  set(k) { const s = k * k * (3 - 2 * k); this.side = s; this.stand(SWING * s, TILT * s, this.near + (this.far - this.near) * s, this.at.copy(this.mid).multiplyScalar(s)); }
  at = new THREE.Vector3();
  // where a point is on the screen, 0 to 1 from the bottom left
  spot(v) { this.p.copy(v).project(this.camera); return [this.p.x * .5 + .5, this.p.y * .5 + .5]; }
}

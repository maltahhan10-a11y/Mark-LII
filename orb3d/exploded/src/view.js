// Where the camera stands: in front while the reactor is whole, and swung round to the side when it is apart.
// Both distances are worked out from the parts themselves, so the whole of it fits any window.
import * as THREE from 'three';
import {LAYERS} from './layers.js';

export const FOV = 34, HALF = Math.tan(FOV / 2 * Math.PI / 180);      // a wide lens: near parts look bigger than far ones, and the stack reads as deep
const DEG = Math.PI / 180, SWING = 47 * DEG, TILT = 18 * DEG, LIMIT = 60 * DEG;
export const RADII = {cradle: 1.10, base: .95, turbine: .92, stator: .94, gears: .65, balance: .57, core: .43, lens: .30, cells: .83, iris: .32, bezel: 1.12, hud: 1.50};

export class View {
  constructor() { this.camera = new THREE.PerspectiveCamera(FOV, 1, .5, 40); this.near = 6; this.far = 9; this.mid = new THREE.Vector3(); this.p = new THREE.Vector3(); this.at = new THREE.Vector3(); this.side = 0; this.lift = 0; this.drag = [0, 0]; this.dragged = [0, 0]; }
  stand(yaw, tilt, d, at) {
    const c = this.camera; c.position.set(Math.sin(yaw) * Math.cos(tilt), Math.sin(tilt), Math.cos(yaw) * Math.cos(tilt)).multiplyScalar(d).add(at);
    c.lookAt(at); c.updateMatrixWorld(); c.matrixWorldInverse.copy(c.matrixWorld).invert();
  }
  // `reach` is the radius that has to fit in front and `room` how much of the height it may use; when apart,
  // `above` and `below` are the pixels kept clear for the labels
  fit(w, h, reach, room, above, below) {
    const c = this.camera; c.aspect = w / h; c.updateProjectionMatrix();
    this.near = reach / (HALF * Math.min(room, w / h * room)) + .42;
    const free = Math.max(.4, 1 - (above + below) / h), lift = (below - above) / h;
    let d = 9; const at = new THREE.Vector3(), right = new THREE.Vector3(), up = new THREE.Vector3();
    for (let n = 0; n < 14; n++) {                                   // look, see how far the outline is from fitting, step, look again
      this.stand(SWING, TILT, d, at);
      let x0 = 9, x1 = -9, y0 = 9, y1 = -9;
      for (const [name, z, away] of LAYERS) for (let i = 0; i < 24; i++) {
        const a = i / 24 * Math.PI * 2; this.p.set(Math.cos(a) * RADII[name], Math.sin(a) * RADII[name], z + away).project(c);
        x0 = Math.min(x0, this.p.x); x1 = Math.max(x1, this.p.x); y0 = Math.min(y0, this.p.y); y1 = Math.max(y1, this.p.y);
      }
      right.setFromMatrixColumn(c.matrixWorld, 0); up.setFromMatrixColumn(c.matrixWorld, 1);
      at.addScaledVector(right, (x0 + x1) / 2 * d * HALF * c.aspect).addScaledVector(up, ((y0 + y1) / 2 - lift) * d * HALF);
      d *= Math.max((x1 - x0) / 2 / .95, (y1 - y0) / 2 / free);
    }
    this.far = d; this.mid.copy(at);
  }
  // Pulling the open reactor round with the pointer, 60 degrees each way at most.
  turn(dx, dy) { const keep = v => Math.max(-LIMIT, Math.min(LIMIT, v)); this.drag[0] = keep(this.drag[0] - dx * .006); this.drag[1] = Math.max(-40 * DEG, Math.min(LIMIT, this.drag[1] + dy * .005)); }
  // k: 0 whole, 1 apart. `push`: a small step closer while he listens.
  set(k, dt = .016, push = 0) {
    const s = k * k * (3 - 2 * k); this.side = s; if (s < .02) this.drag[0] = this.drag[1] = 0;
    for (const i of [0, 1]) this.dragged[i] += (this.drag[i] - this.dragged[i]) * (1 - Math.exp(-dt / .09));
    this.stand((SWING + this.dragged[0]) * s, (TILT + this.dragged[1]) * s, (this.near + (this.far - this.near) * s) * (1 - push * .02), this.at.copy(this.mid).multiplyScalar(s)); this.camera.position.y -= this.lift * (1 - s); this.camera.updateMatrixWorld(); this.camera.matrixWorldInverse.copy(this.camera.matrixWorld).invert();      // the words under him need room
  }
  // where a point is on the screen, 0 to 1 from the bottom left
  spot(v) { this.p.copy(v).project(this.camera); return [this.p.x * .5 + .5, this.p.y * .5 + .5]; }
}

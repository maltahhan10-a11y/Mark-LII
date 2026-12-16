// The names of the parts, with a line to each, once the reactor has finished coming apart.
import * as THREE from 'three';
import {LAYERS} from './helix.js';

const TOP = ['bezel', 'coil', 'balance', 'stator', 'base'], LOW = ['hud', 'iris', 'core', 'gears', 'turbine'];
const REACH = {base: .94, stator: .92, balance: .51, coil: .56, bezel: .87, hud: 1.27, iris: .76, core: .33, gears: .60, turbine: .90};
const NS = 'http://www.w3.org/2000/svg';

export class Callouts {
  constructor(host) {
    this.host = host; this.on = false; this.rows = {};
    this.svg = document.createElementNS(NS, 'svg'); host.append(this.svg);
    for (const [name, , , number, title, about] of LAYERS) {
      const b = document.createElement('div'); b.className = 'part';
      const t = document.createElement('b'), n = document.createElement('i'); n.textContent = number; t.append(n, ` ${title}`);
      const s = document.createElement('span'); s.textContent = about; b.append(t, s); host.append(b);
      const line = document.createElementNS(NS, 'path'), dot = document.createElementNS(NS, 'circle'); dot.setAttribute('r', 3.2); this.svg.append(line, dot);
      this.rows[name] = {b, line, dot};
    }
  }
  show(view, layers, w, h) {
    this.on = true; this.host.classList.toggle('brief', w < 860 || h < 520); this.host.classList.add('on');
    const p = new THREE.Vector3(), lay = (names, low) => {
      const col = w / names.length;
      names.forEach((name, i) => {
        const {b, line, dot} = this.rows[name], x = col * (i + .5), o = layers[name]; b.style.width = `${Math.round(Math.min(230, col - 14))}px`; b.style.left = `${Math.round(x)}px`; b.style[low ? 'bottom' : 'top'] = `${low ? 74 : 22}px`;
        p.set(0, low ? -REACH[name] : REACH[name], o.position.z).applyMatrix4(o.parent.matrixWorld);      // on the axis, whatever way the layer has turned
        const [u, v] = view.spot(p), px = u * w, py = (1 - v) * h, r = b.getBoundingClientRect(), y = low ? r.top - 7 : r.bottom + 7, knee = low ? Math.max(py + 14, y - 46) : Math.min(py - 14, y + 46);
        line.setAttribute('d', `M${x.toFixed(1)} ${y.toFixed(1)}L${px.toFixed(1)} ${knee.toFixed(1)}L${px.toFixed(1)} ${py.toFixed(1)}`); dot.setAttribute('cx', px); dot.setAttribute('cy', py);
      });
    };
    lay(TOP, false); lay(LOW, true);
  }
  hide() { if (this.on) { this.on = false; this.host.classList.remove('on'); } }
}

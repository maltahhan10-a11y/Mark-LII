// Public cameras on the globe. One batch of points, a tray of still pictures that
// refresh every 45 s while they can be seen, and up to four opened live.
// Uses globe.html's own scene: vec(), earth, cam, cvs, wake(), focusOn(), req().
(() => {
  const STILL_MS = 45000, TRAY = 12, MAX_OPEN = 4;
  const css = document.createElement('style');
  css.textContent = `
#cams{position:absolute;left:14px;right:14px;bottom:14px;display:none;flex-direction:column;gap:10px;z-index:7;pointer-events:none}
#cams.on{display:flex}
#cams .bar{display:flex;align-items:center;gap:10px;pointer-events:auto}
#cams .bar b{font-weight:600}#cams .bar span{opacity:.65;font-size:12px}
#cams button{margin-left:auto;background:var(--panel,#12161c);color:inherit;border:1px solid var(--border,#2a3038);border-radius:8px;padding:6px 12px;font:inherit;font-size:12px;cursor:pointer}
#cams .row{display:flex;gap:10px;overflow-x:auto;pointer-events:auto;padding-bottom:4px;scrollbar-width:thin}
#cams figure{margin:0;flex:0 0 190px;cursor:pointer;border-radius:8px;overflow:hidden;background:var(--panel,#12161c);border:1px solid var(--border,#2a3038)}
#cams figure:hover,#cams figure:focus-visible{border-color:var(--pri);outline:none}
#cams img{display:block;width:100%;aspect-ratio:4/3;object-fit:cover;background:#0b0d10}
#cams figcaption{padding:6px 8px;font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#cams .open{display:flex;gap:10px;flex-wrap:wrap;justify-content:flex-end}
#cams .open figure{flex:0 0 min(420px,46%);cursor:default;pointer-events:auto}
#cams .open figcaption{display:flex;gap:8px;align-items:center}
#cams .open figcaption i{font-style:normal;color:var(--pri);font-size:11px}`;
  document.head.append(css);
  const box = document.createElement('div');
  box.id = 'cams';
  box.innerHTML = '<div class="open"></div><div class="bar"><b></b><span></span><button>Close cameras</button></div><div class="row"></div>';
  document.body.append(box);
  const [openEl, bar, row] = box.children, title = bar.children[0], note = bar.children[1];
  let list = [], dots = null, timer = 0, seen = null, n = 0;
  const opened = new Map();
  const ask = m => { document.title = `req:cam:${m}:${++n}`; };

  function points() {
    if (dots) { earth.remove(dots); dots.geometry.dispose(); dots.material.dispose(); dots = null; }
    if (!list.length) return;
    const at = new Float32Array(list.length * 3);
    list.forEach((c, i) => { const v = vec(c.lat, c.lon, 1.0025); at.set([v.x, v.y, v.z], i * 3); });
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(at, 3));
    dots = new THREE.Points(g, new THREE.PointsMaterial({color: new THREE.Color(2.2, 1.35, .35), size: 7, sizeAttenuation: false, transparent: true, depthWrite: false}));
    earth.add(dots);
  }
  const still = c => c.image + (c.image.includes('?') ? '&' : '?') + 't=' + Math.floor(Date.now() / STILL_MS);
  const shown = new Set();                       // tray pictures on screen: only these are fetched again
  seen = new IntersectionObserver(es => es.forEach(e => { e.isIntersecting ? shown.add(e.target) : shown.delete(e.target);
    if (e.isIntersecting && !e.target.src) e.target.src = still(e.target._cam); }), {root: row});
  function refresh() {
    if (!visible || mapMode) return;
    for (const img of shown) img.src = still(img._cam);
    for (const o of opened.values()) if (!o.live) o.img.src = still(o.cam);
  }
  function fig(c) {
    const f = document.createElement('figure'), img = new Image(), cap = document.createElement('figcaption');
    img.alt = c.name; img._cam = c; img.onerror = () => { img.style.opacity = .25; }; img.onload = () => { img.style.opacity = 1; };
    cap.textContent = c.name; cap.title = c.name; f.append(img, cap);
    return [f, img, cap];
  }
  function tray() {
    seen.disconnect(); shown.clear(); row.textContent = '';
    for (const c of list.slice(0, TRAY)) {
      const [f, img] = fig(c);
      f.tabIndex = 0; f.setAttribute('role', 'button');
      f.onclick = () => open(c); f.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(c); } };
      row.append(f); seen.observe(img);
    }
  }
  function open(c) {
    if (opened.has(c.id)) return shut(c.id);
    if (opened.size >= MAX_OPEN) shut(opened.keys().next().value);
    const [f, img, cap] = fig(c), tag = document.createElement('i'), x = document.createElement('button');
    tag.textContent = c.video ? 'Connecting' : 'Still picture'; x.textContent = 'Close'; x.onclick = () => shut(c.id);
    cap.append(tag, x); img.src = still(c); openEl.append(f);
    opened.set(c.id, {cam: c, f, img, tag, live: false});
    if (c.video) ask('live:' + encodeURIComponent(c.id));
    if (!mapMode) focusOn(c.lat, c.lon, 1.25);
  }
  function shut(id) { const o = opened.get(id); if (!o) return; o.f.remove(); opened.delete(id); if (o.cam.video) ask('stop:' + encodeURIComponent(id)); }

  globe.cameras = {
    show(cams, place, lat, lon) {
      [...opened.keys()].forEach(shut);
      list = cams || []; points(); tray();
      box.classList.toggle('on', !!list.length);
      title.textContent = place ? `Cameras around ${place}` : 'Cameras';
      note.textContent = [...new Set(list.map(c => c.credit))].join(', ');
      clearInterval(timer); timer = list.length ? setInterval(refresh, STILL_MS) : 0;
      if (lat != null) { globe.setMode('3d'); focusOn(lat, lon, 1.35); }
      wake();
    },
    frame(id, url) { const o = opened.get(id); if (o) { o.live = true; o.tag.textContent = 'Live'; o.img.src = url; } },
    over(id) { const o = opened.get(id); if (o && !o.live) o.tag.textContent = 'Still picture'; },
    stats: () => ({cams: list.length, tray: row.children.length, open: opened.size, refreshing: shown.size}),
  };
  bar.children[2].onclick = () => { globe.cameras.show([]); ask('closed:all'); };
  // A click on a dot opens that camera; the globe's own picking still runs for planes.
  let down = 0;
  cvs.addEventListener('pointerdown', e => { down = e.clientX + e.clientY; });
  cvs.addEventListener('pointerup', e => {
    if (!list.length || Math.abs(e.clientX + e.clientY - down) > 5) return;
    let best = null, d = 14;
    for (const c of list) {
      const v = vec(c.lat, c.lon, 1.0025);
      if (v.dot(cam.position.clone().sub(v)) < 0) continue;            // round the back
      v.project(cam);
      const q = Math.hypot((v.x + 1) / 2 * innerWidth - e.clientX, (1 - v.y) / 2 * innerHeight - e.clientY);
      if (q < d) { d = q; best = c; }
    }
    if (best) open(best);
  });
})();

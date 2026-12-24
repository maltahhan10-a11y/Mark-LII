// Sketch Lab's 3D view: the last solid build123d made, to turn round, resize and put on the page.
// three.js is loaded the first time the drawer opens, and the view draws only when
// something changed: an open, still model costs nothing.
const cad = (() => {
  const el = $('cad'), view = $('cadView'), info = $('cadInfo'), form = $('cadForm'), nameEl = $('cadName'), ask = $('cadAsk'), none = view.querySelector('.none');
  let T3 = null, rd, scene, cam, group, model = null, busy = false, pend = false;
  let az = -.7, pol = 1.05, dist = 3, span = 1, target = null;

  const script = src => new Promise((ok, no) => { const s = document.createElement('script'); s.src = src; s.onload = ok; s.onerror = no; document.head.appendChild(s); });
  async function boot() {
    if (T3) return;
    if (!window.THREE) await script('../three.min.js');
    T3 = window.THREE;
    rd = new T3.WebGLRenderer({antialias: true, alpha: true}); rd.setPixelRatio(Math.min(devicePixelRatio, 2));
    view.prepend(rd.domElement);
    scene = new T3.Scene(); cam = new T3.PerspectiveCamera(32, 1, .01, 1000); cam.up.set(0, 0, 1); target = new T3.Vector3();
    scene.add(new T3.HemisphereLight(0xffffff, 0x3a4048, .85));
    const k = new T3.DirectionalLight(0xffffff, .75); k.position.set(2, -3, 4); scene.add(k);
    const f = new T3.DirectionalLight(0xffffff, .3); f.position.set(-3, 2, 1); scene.add(f);
    let drag = null;
    view.addEventListener('pointerdown', e => { drag = [e.clientX, e.clientY, e.shiftKey || e.button === 2]; view.setPointerCapture(e.pointerId); });
    view.addEventListener('pointermove', e => { if (!drag) return; const dx = e.clientX - drag[0], dy = e.clientY - drag[1]; drag[0] = e.clientX; drag[1] = e.clientY;
      if (drag[2]) { const r = new T3.Vector3().setFromMatrixColumn(cam.matrix, 0), u = new T3.Vector3().setFromMatrixColumn(cam.matrix, 1), k = dist * .0012; target.addScaledVector(r, -dx * k).addScaledVector(u, dy * k); }
      else { az -= dx * .008; pol = Math.max(.05, Math.min(Math.PI - .05, pol - dy * .008)); }
      draw(); });
    view.addEventListener('pointerup', () => { drag = null; });
    view.addEventListener('contextmenu', e => e.preventDefault());
    view.addEventListener('wheel', e => { e.preventDefault(); dist = Math.max(span * .4, Math.min(span * 12, dist * Math.exp(e.deltaY * .0012))); draw(); }, {passive: false});
    view.addEventListener('dblclick', () => { fit(); draw(); });
    new ResizeObserver(() => draw()).observe(view);
  }
  function draw() {
    if (pend || !rd || !el.classList.contains('on')) return;
    pend = true;
    requestAnimationFrame(() => { pend = false; const w = view.clientWidth, h = view.clientHeight; if (!w || !h) return;
      rd.setSize(w, h, false); cam.aspect = w / h; cam.near = span / 100; cam.far = span * 40; cam.updateProjectionMatrix();
      cam.position.set(target.x + dist * Math.sin(pol) * Math.sin(az), target.y - dist * Math.sin(pol) * Math.cos(az), target.z + dist * Math.cos(pol)); cam.lookAt(target);
      rd.render(scene, cam); });
  }
  const buf = (b64, C) => { const s = atob(b64), u = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) u[i] = s.charCodeAt(i); return new C(u.buffer); };
  function fit() { const [x, y, z] = model.size; span = Math.hypot(x, y, z) || 1; dist = span * 2.05; target.set(0, 0, z / 2); az = -.7; pol = 1.05; }
  function drop() { if (!group) return; scene.remove(group); group.traverse(o => { o.geometry && o.geometry.dispose(); o.material && o.material.dispose(); }); group = null; }
  function build(m, keep) {
    drop(); model = m; group = new T3.Group();
    const css = getComputedStyle(document.documentElement), pri = css.getPropertyValue('--pri').trim();
    const g = new T3.BufferGeometry(); g.setAttribute('position', new T3.BufferAttribute(buf(m.mesh.p, Float32Array), 3)); g.setIndex(new T3.BufferAttribute(buf(m.mesh.i, Uint32Array), 1));
    const flat = g.toNonIndexed(); g.dispose(); flat.computeVertexNormals();
    // faces are pushed back a hair so the edge lines sit on them without flickering
    group.add(new T3.Mesh(flat, new T3.MeshStandardMaterial({color: new T3.Color('#aab4c0'), metalness: .1, roughness: .62, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1})));
    const pts = []; for (const e of m.edges) for (let i = 0; i + 5 < e.length; i += 3) pts.push(e[i], e[i + 1], e[i + 2], e[i + 3], e[i + 4], e[i + 5]);
    const lg = new T3.BufferGeometry(); lg.setAttribute('position', new T3.Float32BufferAttribute(pts, 3));
    group.add(new T3.LineSegments(lg, new T3.LineBasicMaterial({color: 0x14171b})));
    const s = Math.max(m.size[0], m.size[1]) * 1.8, step = 10 ** Math.floor(Math.log10(s / 4)), n = Math.ceil(s / step);
    const gr = new T3.GridHelper(n * step, n, new T3.Color(pri), 0x3a414a); gr.rotation.x = Math.PI / 2; gr.material.opacity = .35; gr.material.transparent = true; group.add(gr);
    scene.add(group); if (!keep) fit();
    none.style.display = 'none';
  }
  function numbers(ps) {
    form.innerHTML = (ps || []).map(p => `<label title="${esc(p.note)}">${esc(p.name.replace(/_/g, ' '))}<input type="number" step="any" data-n="${esc(p.name)}" value="${p.value}"></label>`).join('');
  }
  form.addEventListener('change', () => { if (busy) return; const v = {}; form.querySelectorAll('input').forEach(i => { v[i.dataset.n] = i.value; }); wait('Resizing…'); J.cadResize(JSON.stringify(v)); });
  function wait(t) { busy = !!t; $('cadGo').disabled = busy; if (t) info.textContent = t; }
  const send = () => { const t = ask.value.trim(); if (!t || busy) return; ask.value = ''; wait('Working out the shape…'); J.cadMake(t, !!model); };
  $('cadGo').onclick = send; ask.addEventListener('keydown', e => { e.stopPropagation(); if (e.key === 'Enter') send(); });
  form.addEventListener('keydown', e => e.stopPropagation());
  $('cadNew').onclick = () => { if (busy) return; drop(); model = null; numbers([]); nameEl.textContent = '3D model'; info.textContent = ''; none.style.display = ''; $('cadGo').textContent = 'Make';
    ask.placeholder = 'What should I model?'; ask.focus(); draw(); };
  $('cadX').onclick = () => close(); $('cadFiles').onclick = () => J.cadFiles();
  $('cadDrop').onclick = () => { if (model) { J.cadDrawing(); close(); } };
  $('bCad').onclick = () => { if (el.classList.contains('on')) close(); else { open(); J && J.cadLast(); } };
  async function open() { el.classList.add('on'); $('bCad').classList.add('on'); await boot(); draw(); }
  function close() { el.classList.remove('on'); $('bCad').classList.remove('on'); }
  async function command(c) {
    if (c.do === 'busy') { await open(); wait(c.text); return; }
    if (c.do === 'failed') { await open(); wait(''); info.textContent = c.text; return; }
    if (c.do === 'show') { await open(); const keep = model && model.title === c.model.title; build(c.model, keep); wait(''); nameEl.textContent = c.model.title;
      info.textContent = c.summary; numbers(c.model.params); ask.placeholder = 'Change something, or ask for a new model'; $('cadGo').textContent = 'Change'; draw(); }
  }
  return window.cad = {command, open, close, _state: () => ({model, busy})};
})();

// Sketchlab: a page you and JARVIS both write on.
//
// Page space is 1600 units wide and grows downward; the page element is
// CSS-scaled to fit, and every coordinate stored is in page units, so a page
// looks the same at any window size. Strokes live on one canvas; text and
// images are DOM items above it (so maths can be real KaTeX). Python owns
// storage, the clipboard and the screen (hub_sketch.Bridge over QWebChannel).
const PW = 1600, $ = id => document.getElementById(id);
const COLORS = ['#e9ebee', '#6cb2eb', '#d8b25c', '#e4717a', '#58b98a', '#a78bfa', '#e89a62', '#e391b8'];
// what JARVIS wrote before the redesign keeps its meaning and loses its neon
const OLD_INK = {'#00d4ff': '#8cc3ee', '#ffe89a': '#e6cf8f', '#ffd23f': '#d8b25c'};
const SIZES = [2, 4, 8, 14];
let J = null, tree = {folders: []}, folder = 'Notes', page = null;
let tool = 'pen', color = COLORS[0], size = 4, scale = 1, dpr = Math.min(devicePixelRatio || 1, 2);
let undo = [], redo = [], saveT = 0, selected = null, jarvisColor = '#6cb2eb';
const ink = $('ink'), ctx = ink.getContext('2d'), itemsEl = $('items'), pageEl = $('page'), sizer = $('sizer'), scroller = $('scroller');
const call = (fn, ...a) => new Promise(res => J[fn](...a, r => { try { res(JSON.parse(r)); } catch (e) { res({ok: false}); } }));

// ── layout ───────────────────────────────────────────────────────────────
function layout() {
  const avail = scroller.clientWidth - 36; scale = Math.max(.3, Math.min(1.2, avail / PW));
  const H = page ? page.height : 2400;
  pageEl.style.height = H + 'px'; pageEl.style.transform = `scale(${scale})`;
  sizer.style.width = PW * scale + 'px'; sizer.style.height = H * scale + 'px';
  ink.style.height = H + 'px'; ink.width = Math.round(PW * scale * dpr); ink.height = Math.round(H * scale * dpr);
  redraw();
}
addEventListener('resize', layout);
function grow(y) { if (page && y > page.height - 400) { page.height = Math.ceil((y + 800) / 400) * 400; layout(); } }
function toPage(e) { const r = pageEl.getBoundingClientRect(); return [(e.clientX - r.left) / scale, (e.clientY - r.top) / scale]; }

// ── ink ──────────────────────────────────────────────────────────────────
function drawStroke(s) {
  const p = s.pts; if (!p.length) return;
  ctx.save(); ctx.setTransform(scale * dpr, 0, 0, scale * dpr, 0, 0);
  ctx.globalAlpha = s.hl ? .32 : 1; ctx.strokeStyle = s.c; ctx.lineWidth = s.w; ctx.lineCap = s.hl ? 'butt' : 'round'; ctx.lineJoin = 'round';
  ctx.beginPath(); ctx.moveTo(p[0][0], p[0][1]);
  if (p.length < 3) ctx.lineTo(p[p.length - 1][0] + .01, p[p.length - 1][1]);
  for (let i = 1; i < p.length - 1; i++) { const mx = (p[i][0] + p[i + 1][0]) / 2, my = (p[i][1] + p[i + 1][1]) / 2; ctx.quadraticCurveTo(p[i][0], p[i][1], mx, my); }
  if (p.length >= 3) ctx.lineTo(p[p.length - 1][0], p[p.length - 1][1]);
  ctx.stroke(); ctx.restore();
}
function redraw() { ctx.clearRect(0, 0, ink.width, ink.height); if (page) page.strokes.forEach(drawStroke); }
let live = null;
ink.addEventListener('pointerdown', e => {
  if (!page || e.button !== 0) return;
  const [x, y] = toPage(e);
  if (tool === 'text') { addText({x, y: y - 20, text: '', color, author: 'you'}, true); return; }
  if (tool === 'select') { select(null); return; }
  snapshot(); ink.setPointerCapture(e.pointerId);
  if (tool === 'erase') { live = {erase: true}; eraseAt(x, y); return; }
  live = {c: color, w: tool === 'hl' ? size * 5 : size, hl: tool === 'hl', pts: [[x, y]]};
  page.strokes.push(live);
});
ink.addEventListener('pointermove', e => {
  if (!live) return;
  for (const ev of (e.getCoalescedEvents ? e.getCoalescedEvents() : [e])) {
    const [x, y] = toPage(ev);
    if (live.erase) { eraseAt(x, y); continue; }
    const q = live.pts[live.pts.length - 1];
    if (Math.hypot(x - q[0], y - q[1]) > 1.2) live.pts.push([Math.round(x * 10) / 10, Math.round(y * 10) / 10]);
  }
  if (!live.erase) { redraw(); }
});
ink.addEventListener('pointerup', () => { if (live) { if (!live.erase) grow(Math.max(...live.pts.map(p => p[1]))); live = null; changed(); } });
function eraseAt(x, y) {
  const r = 14 + size * 2, before = page.strokes.length;
  page.strokes = page.strokes.filter(s => !s.pts.some(p => Math.hypot(p[0] - x, p[1] - y) < r + s.w / 2));
  if (page.strokes.length !== before) redraw();
}

// ── items: text (with maths) and images ─────────────────────────────────
function renderMath(el) { try { renderMathInElement(el, {delimiters: [{left: '$$', right: '$$', display: true}, {left: '$', right: '$', display: false}], throwOnError: false}); } catch (e) {} }
function place(el, it) { el.style.left = it.x + 'px'; el.style.top = it.y + 'px'; if (it.w && it.type === 'image') { el.style.width = it.w + 'px'; el.style.height = it.h + 'px'; } }
function mountItem(it) {
  const el = document.createElement('div'); el.className = 'it ' + (it.type === 'image' ? 'img' : 'txt') + (it.author === 'jarvis' ? ' jarvis' : '');
  el._it = it; place(el, it);
  if (it.type === 'image') { const im = new Image(); im.src = it.src; el.appendChild(im); }
  else {
    el.style.color = it.author === 'jarvis' && OLD_INK[(it.color || '').toLowerCase()] || it.color || '#e9ebee'; if (it.size) el.style.fontSize = it.size + 'px';
    if (it.html) el.innerHTML = it.author === 'jarvis' ? it.html.replace(/\*\*/g, '') : it.html; else { el.textContent = it.text || ''; renderMath(el); }
    if (it.author !== 'jarvis') {
      el.contentEditable = 'true';
      el.addEventListener('focus', () => { el.textContent = it.text || ''; });
      el.addEventListener('blur', () => { it.text = el.textContent; if (!it.text.trim()) { removeItem(it); return; } el.textContent = it.text; renderMath(el); changed(); });
    }
  }
  const grip = document.createElement('div'); grip.className = 'grip'; el.appendChild(grip);
  el.addEventListener('pointerdown', e => {
    if (tool !== 'select') return; e.stopPropagation(); select(el); snapshot();
    const [x0, y0] = toPage(e), ox = it.x, oy = it.y, ow = it.w, oh = it.h, resize = e.target === grip;
    const move = ev => { const [x, y] = toPage(ev);
      if (resize && it.type === 'image') { const k = Math.max(.1, (ow + x - x0) / ow); it.w = ow * k; it.h = oh * k; }
      else { it.x = ox + x - x0; it.y = oy + y - y0; }
      place(el, it); };
    const up = () => { removeEventListener('pointermove', move); removeEventListener('pointerup', up); grow(it.y + (it.h || 60)); changed(); };
    addEventListener('pointermove', move); addEventListener('pointerup', up);
  });
  itemsEl.appendChild(el); return el;
}
function addText(it, focus) { snapshot(); it.type = 'text'; page.items.push(it); const el = mountItem(it); if (focus) { setTool('text'); el.focus(); } changed(); return el; }
function addImage(src, x, y, maxW = 900) {
  return new Promise(res => { const im = new Image(); im.onload = () => { snapshot();
    const w = Math.min(maxW, im.naturalWidth), it = {type: 'image', src, x, y, w, h: w * im.naturalHeight / im.naturalWidth};
    page.items.push(it); mountItem(it); grow(y + it.h); changed(); res(it); }; im.src = src; });
}
function removeItem(it) { page.items = page.items.filter(i => i !== it); [...itemsEl.children].forEach(el => { if (el._it === it) el.remove(); }); changed(); }
function select(el) { if (selected) selected.classList.remove('sel'); selected = el; if (el) el.classList.add('sel'); }
function contentBottom() { let b = 60; for (const s of page.strokes) for (const p of s.pts) b = Math.max(b, p[1]);
  for (const el of itemsEl.children) b = Math.max(b, (el._it.y || 0) + el.offsetHeight); return b; }
function viewCenterY() { return (scroller.scrollTop + scroller.clientHeight * .35) / scale; }

// ── undo / save ─────────────────────────────────────────────────────────
const snap = () => JSON.stringify({strokes: page.strokes, items: page.items, height: page.height});
function snapshot() { if (!page) return; undo.push(snap()); if (undo.length > 60) undo.shift(); redo = []; }
function restore(s) { const o = JSON.parse(s); Object.assign(page, o); mountAll(); layout(); changed(); }
function doUndo() { if (undo.length) { redo.push(snap()); restore(undo.pop()); } }
function doRedo() { if (redo.length) { undo.push(snap()); restore(redo.pop()); } }
function changed() { clearTimeout(saveT); saveT = setTimeout(save, 700); }
async function save() { if (!page || !J) return; clearTimeout(saveT); await call('save', folder, JSON.stringify(page)); }
function mountAll() { itemsEl.innerHTML = ''; selected = null; page.items.forEach(mountItem); }

// ── pages & folders ─────────────────────────────────────────────────────
async function refreshTree() { const r = await call('tree'); if (r.ok) tree = r.data; drawTree(); }
function pagesOf(f) { const x = tree.folders.find(d => d.name === f); return x ? x.pages : []; }
function drawTree() {
  $('tree').innerHTML = tree.folders.map(f => `<div class="fold${f.archive ? ' closed' : ''}" data-f="${esc(f.name)}"><div class="fh"><i data-ic="chevron-right" data-s="12"></i>${esc(f.name)}<span>${f.pages.length}</span></div>` +
    f.pages.map(p => `<div class="pg${page && p.id === page.id ? ' on' : ''}" data-f="${esc(f.name)}" data-p="${p.id}"><span>${esc(p.title)}</span><i data-move="1" data-ic="folder" data-s="13" title="Move to another folder"></i>${f.archive ? '' : '<i data-arch="1" data-ic="archive" data-s="13" title="Archive"></i>'}</div>`).join('') + '</div>').join(''); UIcons($('tree'));
  const ps = pagesOf(folder), i = page ? ps.findIndex(p => p.id === page.id) : -1;
  $('pnum').textContent = ps.length ? `${i + 1} / ${ps.length}` : '–';
}
$('tree').addEventListener('click', async e => {
  const fh = e.target.closest('.fh'); if (fh) { fh.parentElement.classList.toggle('closed'); return; }
  const pg = e.target.closest('.pg'); if (!pg) return;
  const on = e.target.closest('i') || e.target;
  if (on.dataset.arch) { await call('archivePage', pg.dataset.f, pg.dataset.p); if (page && page.id === pg.dataset.p) await openNeighbour(); await refreshTree(); return; }
  if (on.dataset.move) { const to = prompt('Move to folder:', 'Notes'); if (to) { await call('movePage', pg.dataset.f, pg.dataset.p, to); if (page && page.id === pg.dataset.p) folder = to; await refreshTree(); } return; }
  openPage(pg.dataset.f, pg.dataset.p);
});
async function openPage(f, id) {
  await save(); const r = await call('load', f, id); if (!r.ok || !r.data) return;
  folder = f; page = Object.assign({strokes: [], items: [], height: 2400}, r.data); undo = []; redo = [];
  $('title').textContent = page.title || 'Untitled'; mountAll(); layout(); scroller.scrollTop = 0; drawTree();
}
async function newPage(title = '') { await save(); const r = await call('newPage', folder, title); if (r.ok) { await refreshTree(); await openPage(r.data.folder, r.data.id); } }
async function openNeighbour(dir = 0) {
  const ps = pagesOf(folder), i = page ? ps.findIndex(p => p.id === page.id) : -1;
  const n = ps[Math.max(0, Math.min(ps.length - 1, i + dir))];
  if (n && (!page || n.id !== page.id)) await openPage(folder, n.id); else if (!ps.length) await newPage();
}
$('bPage').onclick = () => newPage();
$('bFolder').onclick = async () => { const n = prompt('New folder name:'); if (n) { const r = await call('newFolder', n); if (r.ok) { folder = r.data; await refreshTree(); newPage(); } } };
$('bPrev').onclick = async () => { await refreshTree(); openNeighbour(-1); };
$('bNext').onclick = async () => { await refreshTree(); const ps = pagesOf(folder), i = ps.findIndex(p => p.id === page.id); if (i === ps.length - 1) newPage(); else openNeighbour(1); };
$('bArchive').onclick = async () => { if (!page) return; await save(); const id = page.id; await call('archivePage', folder, id); page = null; await refreshTree(); openNeighbour(0); };
$('bSide').onclick = () => { $('side').classList.toggle('hide'); layout(); };
$('title').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); e.target.blur(); } });
$('title').addEventListener('blur', async () => { if (!page) return; page.title = $('title').textContent.trim() || 'Untitled'; await save(); refreshTree(); });

// ── toolbar ─────────────────────────────────────────────────────────────
function setTool(t) { tool = t; document.body.className = t; document.querySelectorAll('#tools button').forEach(b => b.classList.toggle('on', b.dataset.t === t)); if (t !== 'select') select(null); }
$('tools').addEventListener('click', e => { const b = e.target.closest('button'); if (b) setTool(b.dataset.t); });
$('colors').innerHTML = COLORS.map((c, i) => `<div class="sw${i ? '' : ' on'}" data-c="${c}" style="background:${c};color:${c}"></div>`).join('');
$('colors').addEventListener('click', e => { const s = e.target.closest('.sw'); if (!s) return; color = s.dataset.c;
  document.querySelectorAll('.sw').forEach(x => x.classList.toggle('on', x === s)); if (tool === 'erase' || tool === 'select') setTool('pen'); });
$('sizes').innerHTML = SIZES.map(s => `<div class="sz${s === size ? ' on' : ''}" data-s="${s}"><b style="width:${4 + s}px;height:${4 + s}px"></b></div>`).join('');
$('sizes').addEventListener('click', e => { const s = e.target.closest('.sz'); if (!s) return; size = +s.dataset.s; document.querySelectorAll('.sz').forEach(x => x.classList.toggle('on', x === s)); });
$('bUndo').onclick = doUndo; $('bRedo').onclick = doRedo;
$('bCopy').onclick = async () => { await save(); J.copyView(r => status('Copied the page as an image', false, 1800)); };
$('bPaste').onclick = async () => { const r = await call('clipboard'); if (r.ok) pasteThing(r.data); };
$('bImport').onclick = () => { status('Grabbing your screen…', true); J.importScreen(); };
$('bAsk').onclick = () => {
  const onPage = pageHasContent();
  const q = prompt(onPage ? 'What should I do with this page? (solve, graph it, check my work, draw a blueprint…) — leave empty to solve it'
                          : 'What should I explain or draw? (leave empty for the problem on your screen)', '');
  if (q === null) return;
  J.ask(q, onPage ? 'page' : (q.trim() ? 'auto' : 'screen'), () => {});
};
async function pasteThing(d) {
  if (!d || !page) return; const y = viewCenterY();
  if (d.type === 'image' && d.src) await addImage(d.src, 80, y);
  else if (d.text && d.text.trim()) addText({x: 80, y, text: d.text.trim(), color, author: 'you'});
}
document.addEventListener('paste', e => {
  if (document.activeElement && document.activeElement.isContentEditable) return;
  const items = [...(e.clipboardData ? e.clipboardData.items : [])]; const img = items.find(i => i.type.startsWith('image/'));
  e.preventDefault();
  if (img) { const r = new FileReader(); r.onload = () => pasteThing({type: 'image', src: r.result}); r.readAsDataURL(img.getAsFile()); }
  else { const t = e.clipboardData.getData('text'); if (t) pasteThing({type: 'text', text: t}); else $('bPaste').onclick(); }
});
document.addEventListener('keydown', e => {
  if (document.activeElement && document.activeElement.isContentEditable) return;
  const k = e.key.toLowerCase(), mod = e.metaKey || e.ctrlKey;
  if (mod && k === 'z') { e.preventDefault(); e.shiftKey ? doRedo() : doUndo(); return; }
  if (mod && k === 'c') { e.preventDefault(); $('bCopy').onclick(); return; }
  if (!mod && ({p: 'pen', h: 'hl', e: 'erase', t: 'text', v: 'select'})[k]) setTool({p: 'pen', h: 'hl', e: 'erase', t: 'text', v: 'select'}[k]);
  if ((k === 'backspace' || k === 'delete') && selected) { snapshot(); removeItem(selected._it); selected = null; }
});

// ── screen snip ─────────────────────────────────────────────────────────
function snip(src) {
  return new Promise(res => {
    const box = $('snip'), im = box.querySelector('img'), sel = box.querySelector('.sel'); let a = null;
    im.src = src; box.style.display = 'block'; sel.style.display = 'none';
    const done = v => { box.style.display = 'none'; box.onpointerdown = box.onpointermove = box.onpointerup = null; removeEventListener('keydown', key); res(v); };
    const key = e => { if (e.key === 'Escape') done(null); if (e.key === 'Enter') done(src); };
    addEventListener('keydown', key);
    box.onpointerdown = e => { a = [e.clientX, e.clientY]; sel.style.display = 'block'; };
    box.onpointermove = e => { if (!a) return; const x = Math.min(a[0], e.clientX), y = Math.min(a[1], e.clientY);
      Object.assign(sel.style, {left: x + 'px', top: y + 'px', width: Math.abs(e.clientX - a[0]) + 'px', height: Math.abs(e.clientY - a[1]) + 'px'}); };
    box.onpointerup = e => { if (!a) return; const r = im.getBoundingClientRect(), k = im.naturalWidth / r.width;
      const x0 = (Math.min(a[0], e.clientX) - r.left) * k, y0 = (Math.min(a[1], e.clientY) - r.top) * k;
      const w = Math.abs(e.clientX - a[0]) * k, h = Math.abs(e.clientY - a[1]) * k; a = null;
      if (w < 12 || h < 12) return;
      const c = document.createElement('canvas'); c.width = w; c.height = h; c.getContext('2d').drawImage(im, x0, y0, w, h, 0, 0, w, h);
      done(c.toDataURL('image/jpeg', .9)); };
  });
}

// ── JARVIS writing ──────────────────────────────────────────────────────
const sleep = ms => new Promise(r => setTimeout(r, ms));
function follow(y) { const target = y * scale - scroller.clientHeight * .55; if (target > scroller.scrollTop) scroller.scrollTo({top: target, behavior: 'smooth'}); }
async function typeInto(el, text, cps = 55) {
  const parts = String(text || '').split(/(\$[^$]+\$)/);
  el.classList.add('caret');
  for (const part of parts) {
    if (!part) continue;
    if (part.startsWith('$') && part.endsWith('$') && part.length > 2) {
      const s = document.createElement('span'); s.innerHTML = katex.renderToString(part.slice(1, -1), {throwOnError: false}); el.appendChild(s); await sleep(120);
    } else { for (const ch of part) { el.appendChild(document.createTextNode(ch)); await sleep(1000 / cps); } }
  }
  el.classList.remove('caret');
}
// The models write Markdown whatever they are told; on a hand-written page the asterisks are noise.
const plain = t => String(t || '').replace(/\*\*|__/g, '').replace(/(^|\s)\*(?=\S)|(\S)\*(?=\s|$|[.,:;)])/g, '$1$2');
async function jarvisBlock(y, text, math, extraClass) {
  text = plain(text);
  const it = {type: 'text', x: 80, y, text, math: math || '', author: 'jarvis', color: jarvisColor};
  page.items.push(it); const el = mountItem(it); el.textContent = ''; if (extraClass) el.classList.add(extraClass);
  follow(y + 80);
  if (text) await typeInto(el, text);
  if (math) { const m = document.createElement('div'); m.className = 'math'; m.innerHTML = katex.renderToString(math, {displayMode: true, throwOnError: false}); m.style.opacity = 0; el.appendChild(m);
    m.animate([{opacity: 0, transform: 'translateY(6px)'}, {opacity: 1, transform: 'none'}], {duration: 350, fill: 'forwards'}); await sleep(260); }
  const grip = document.createElement('div'); grip.className = 'grip'; el.appendChild(grip);
  it.html = el.innerHTML.replace(/<div class="grip"><\/div>/g, '');
  grow(y + el.offsetHeight + 40); return y + el.offsetHeight + 22;
}
// A figure from Python (sketch_figures): paths traced as real ink, then labels.
// Everything lands as ordinary strokes/text, so it can be erased or drawn on.
async function drawFigure(fig, y) {
  const x0 = 80, k = Math.min(1.25, 1300 / fig.w);
  if (fig.title) y = await jarvisBlock(y, fig.title, '', null);
  const box = {c: '#3a414a', w: 1, hl: false, pts: [[x0 - 6, y - 6], [x0 + fig.w * k + 6, y - 6], [x0 + fig.w * k + 6, y + fig.h * k + 6], [x0 - 6, y + fig.h * k + 6], [x0 - 6, y - 6]]};
  page.strokes.push(box); grow(y + fig.h * k + 60); follow(y + fig.h * k * .6);
  const total = fig.paths.reduce((n, p) => n + p.pts.length, 0), budget = Math.min(2600, 600 + total * 3);
  const t0 = performance.now();
  let done = 0;
  for (const p of fig.paths) {
    const st = {c: p.c, w: p.w || 2.5, hl: false, pts: []};
    page.strokes.push(st);
    for (const q of p.pts) {
      st.pts.push([x0 + q[0] * k, y + q[1] * k]); done++;
      if (done % 12 === 0 && performance.now() - t0 < budget * done / total) { redraw(); await sleep(8); }
    }
  }
  redraw();
  for (const l of fig.labels || []) {
    const it = {type: 'text', x: x0 + l.x * k, y: y + l.y * k, text: l.text, author: 'jarvis', color: l.c || jarvisColor, size: Math.round((l.size || 20) * k * 1.3)};
    page.items.push(it); mountItem(it);
  }
  return y + fig.h * k + 34;
}

// The whole page as one picture (ink, highlights, images, text) plus the
// exact text, so JARVIS can read what is on it -- even with the hub hidden.
window.snapshotPage = function () {
  if (!page || (!page.strokes.length && !page.items.length)) return JSON.stringify({empty: true});
  let x0 = 1e9, y0 = 1e9, x1 = 0, y1 = 0;
  const grow2 = (x, y) => { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); };
  for (const st of page.strokes) for (const p of st.pts) grow2(p[0], p[1]);
  const els = [...itemsEl.children];
  for (const el of els) { const it = el._it; grow2(it.x, it.y); grow2(it.x + (it.w || el.offsetWidth || 200), it.y + (it.h || el.offsetHeight || 40)); }
  const pad = 30; x0 = Math.max(0, x0 - pad); y0 = Math.max(0, y0 - pad); x1 = Math.min(PW, x1 + pad); y1 += pad;
  const w = x1 - x0, h = y1 - y0, k = Math.min(1, 1600 / w, 2600 / h);
  const c = document.createElement('canvas'); c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
  const g = c.getContext('2d'); g.fillStyle = '#14171b'; g.fillRect(0, 0, c.width, c.height);
  g.setTransform(k, 0, 0, k, -x0 * k, -y0 * k);
  for (const st of page.strokes) { if (!st.pts.length) continue;
    g.globalAlpha = st.hl ? .35 : 1; g.strokeStyle = st.c; g.lineWidth = st.w; g.lineCap = 'round'; g.lineJoin = 'round';
    g.beginPath(); g.moveTo(st.pts[0][0], st.pts[0][1]); for (const p of st.pts) g.lineTo(p[0], p[1]); if (st.pts.length === 1) g.lineTo(st.pts[0][0] + .5, st.pts[0][1]); g.stroke(); }
  g.globalAlpha = 1;
  const texts = [];
  for (const el of els) { const it = el._it;
    if (it.type === 'image') { const im = el.querySelector('img'); if (im && im.complete) g.drawImage(im, it.x, it.y, it.w, it.h); continue; }
    const raw = (it.text || '') + (it.math ? `  $$${it.math}$$` : '');
    if (!raw.trim()) continue;
    texts.push((it.author === 'jarvis' ? 'JARVIS: ' : 'User: ') + raw);
    g.fillStyle = it.color || '#e9ebee'; g.font = `${it.size || 34}px Caveat, cursive`;
    raw.split('\n').forEach((ln, i) => g.fillText(ln, it.x + 6, it.y + (it.size || 34) * (1.05 + i * 1.2)));
  }
  return JSON.stringify({empty: false, image: c.toDataURL('image/jpeg', .85), text: texts.join('\n'), w: c.width, h: c.height});
};
function pageHasContent() { return !!page && (page.strokes.length > 0 || page.items.length > 0); }

async function explain(cmd) {
  if (!page) await newPage('Explained');
  status('Writing it out…', true); snapshot();
  let y = contentBottom() + 60;
  const tag = {type: 'text', x: 80, y, text: 'JARVIS, ' + new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}), author: 'jarvis', color: jarvisColor, size: 20};
  page.items.push(tag); mountItem(tag).classList.add('tag'); y += 40;
  if (cmd.image) { const im = await addImage(cmd.image, 80, y, 1000); y += im.h + 26; follow(y); }
  if (cmd.question) y = await jarvisBlock(y, cmd.question, '', null);
  for (const s of cmd.steps || []) { y = await jarvisBlock(y, s.text, s.math, null); await sleep(160); }
  for (const b of cmd.blocks || []) {
    if (b.type === 'figure') y = await drawFigure(b, y + 10);
    else if (b.type === 'math') y = await jarvisBlock(y, '', b.latex, null);
    else if (b.type === 'answer') cmd.answer = b.latex;
    else if (b.type === 'text') y = await jarvisBlock(y, b.text, '', null);
    await sleep(140);
  }
  if (cmd.answer) {
    const ans = {type: 'text', x: 80, y: y + 6, text: '', author: 'jarvis', color: '#e9ebee'};
    page.items.push(ans); const el = mountItem(ans); el.textContent = ''; el.classList.add('answer'); follow(y + 80);
    await typeInto(el, 'Answer: '); const s = document.createElement('span'); s.innerHTML = katex.renderToString(cmd.answer, {throwOnError: false}); el.appendChild(s);
    ans.html = el.innerHTML; ans.text = 'Answer: $' + cmd.answer + '$'; y += el.offsetHeight + 30;
  }
  grow(y); status('', false); save();
}
async function onCommand(raw) {
  let c; try { c = JSON.parse(raw); } catch (e) { return; }
  if (c.op === 'theme') { applyTheme(c.theme); jarvisColor = c.theme.light ? '#6cb2eb' : c.theme.pri; return; }      // the paper stays dark: ink is light
  if (c.op === 'cad') { window.cad && cad.command(c); return; }
  if (c.op === 'status') { status(c.text, !!c.busy, c.busy ? 0 : 3500); return; }
  if (c.op === 'explain') { await explain(c); return; }
  if (c.op === 'write') { if (!page) await newPage(); const y = contentBottom() + 40; snapshot(); await jarvisBlock(y, c.text, c.math, null); save(); return; }
  if (c.op === 'new_page') { await newPage(c.title || ''); return; }
  if (c.op === 'import_screen') { $('bImport').onclick(); return; }
}
let stT = 0;
function status(text, busy, ms = 0) { const s = $('status'); clearTimeout(stT);
  if (!text) { s.style.display = 'none'; return; } s.textContent = text; s.className = busy ? 'busy' : ''; s.style.display = 'flex';
  if (ms) stT = setTimeout(() => { s.style.display = 'none'; }, ms); }
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));

// ── start ───────────────────────────────────────────────────────────────
layout();
new QWebChannel(qt.webChannelTransport, async ch => {
  J = ch.objects.jarvis;
  J.command.connect(onCommand);
  J.screenReady.connect(async src => { status('', false); if (!src) { status('Screen import failed', false, 2500); return; } const cut = await snip(src); if (cut) { if (!page) await newPage(); await addImage(cut, 80, viewCenterY(), 1000); } });
  await refreshTree();
  const first = tree.folders.find(f => !f.archive && f.pages.length);
  if (first) await openPage(first.name, first.pages[first.pages.length - 1].id); else await newPage('First page');
  J.hello();
});

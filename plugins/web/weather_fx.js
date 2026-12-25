// Weather FX: the real weather outside, as the hub's ambience.
// One 2D canvas over the 3D scene, drawn in the hub's own frame. The page is
// a small square round the reactor, so the weather is seen through the reactor's
// own round glass and fades out before the edges of the square. The words
// ("DUST 12°") are in the hub's header. Python sends {kind, intensity 0..1, wind -1..1, day}:
// rain / thunder / snow / fog / clouds / clear / dust.
JP.register("weather_fx", (() => {
  "use strict";
  let cv = null, g = null, W = 0, H = 0, w = {kind: "clear", intensity: 0, wind: 0, day: true};
  let drops = [], flakes = [], motes = [], stars = [], bolt = null, flash = 0, nextStrike = 4;
  const GLASS = "radial-gradient(circle closest-side, #000 62%, transparent 94%)";   // the housing ends at 79%
  const rnd = (a, b) => a + Math.random() * (b - a);

  function size() {
    if (!cv) return;
    W = cv.width = Math.round(innerWidth * .75); H = cv.height = Math.round(innerHeight * .75);   // soft, and cheap
    seed();                                            // spread over the new size, not left in a corner of it
  }
  function seed() {
    const k = w.kind, n = w.intensity;
    drops = (k === "rain" || k === "thunder") ? Array.from({length: Math.round(70 + 380 * n)}, () => ({x: rnd(0, W), y: rnd(-H, H), v: rnd(.8, 1.4), l: rnd(.6, 1.2)})) : [];
    flakes = k === "snow" ? Array.from({length: Math.round(60 + 260 * n)}, () => ({x: rnd(0, W), y: rnd(-H, H), r: rnd(.8, 2.6), p: rnd(0, 6.3)})) : [];
    motes = k === "dust" ? Array.from({length: Math.round(90 + 200 * n)}, () => ({x: rnd(0, W), y: rnd(0, H), r: rnd(.6, 2.2), v: rnd(.5, 1.5)})) : [];
    stars = (k === "clear" && !w.day) ? Array.from({length: 60}, () => ({x: rnd(0, W), y: rnd(0, H * .45), p: rnd(0, 6.3), s: rnd(.4, 1.3)})) : [];
  }
  function strike() {                                   // a branching bolt from the top
    const pts = [[rnd(W * .15, W * .85), 0]], branches = [];
    while (pts[pts.length - 1][1] < H * rnd(.55, .8)) {
      const [x, y] = pts[pts.length - 1], nx = x + rnd(-38, 38) + w.wind * 12, ny = y + rnd(18, 42);
      pts.push([nx, ny]);
      if (Math.random() < .18) branches.push([[nx, ny], [nx + rnd(-90, 90), ny + rnd(40, 110)]]);
    }
    bolt = {pts, branches, life: 1}; flash = 1;
    if (window.hub && window.hub.pulse) window.hub.pulse();   // the reactor feels it
  }

  function draw(t, dt) {
    const k = w.kind, n = w.intensity;
    g.clearRect(0, 0, W, H);
    if (k === "clear" && w.day) {                       // sun shafts from the top-right, slowly sweeping
      g.save(); g.globalCompositeOperation = "lighter";
      const ox = W * 1.02, oy = -H * .08;
      for (let i = 0; i < 5; i++) {
        const a = 2.15 + i * .16 + .05 * Math.sin(t * .11 + i * 1.7), len = Math.hypot(W, H) * 1.1, sp = .035 + .02 * Math.sin(t * .2 + i);
        const gr = g.createLinearGradient(ox, oy, ox + Math.cos(a) * len, oy + Math.sin(a) * len);
        const al = (.05 + .03 * Math.sin(t * .37 + i * 2.1)) * (.6 + .4 * n);
        gr.addColorStop(0, `rgba(255,214,150,${al * 1.6})`); gr.addColorStop(.5, `rgba(255,196,120,${al * .5})`); gr.addColorStop(1, "rgba(255,190,110,0)");
        g.fillStyle = gr; g.beginPath(); g.moveTo(ox, oy);
        g.lineTo(ox + Math.cos(a - sp) * len, oy + Math.sin(a - sp) * len); g.lineTo(ox + Math.cos(a + sp) * len, oy + Math.sin(a + sp) * len); g.fill();
      }
      const glow = g.createRadialGradient(ox, oy, 0, ox, oy, H * .7);
      glow.addColorStop(0, "rgba(255,220,160,.22)"); glow.addColorStop(1, "rgba(255,200,120,0)");
      g.fillStyle = glow; g.fillRect(0, 0, W, H); g.restore();
    }
    if (stars.length) for (const s of stars) {
      const a = .25 + .5 * Math.max(0, Math.sin(t * s.s * 2 + s.p));
      g.fillStyle = `rgba(210,230,255,${a})`; g.fillRect(s.x, s.y, 1.4, 1.4);
    }
    if (k === "clouds" || k === "fog" || k === "thunder" || k === "dust") {   // drifting banks
      const tint = k === "dust" ? "200,150,90" : k === "fog" ? "190,205,220" : "20,28,40";
      const amt = (k === "fog" ? .13 : k === "dust" ? .3 : .22) * (.5 + .5 * n);
      for (let i = 0; i < 4; i++) {
        const x = ((t * (8 + i * 5) * (1 + w.wind) + i * W * .37) % (W * 1.6)) - W * .3, y = H * (.15 + .22 * i);
        const r = W * (.35 + .1 * i), gr = g.createRadialGradient(x, y, 0, x, y, r);
        gr.addColorStop(0, `rgba(${tint},${amt})`); gr.addColorStop(1, `rgba(${tint},0)`);
        g.fillStyle = gr; g.fillRect(0, 0, W, H);
      }
    }
    if (drops.length) {                                 // rain: one batched path of streaks
      const slant = w.wind * .35, fall = (520 + 380 * n) * dt;
      g.strokeStyle = `rgba(190,220,255,${.3 + .25 * n})`; g.lineWidth = 1.2; g.beginPath();
      for (const d of drops) {
        d.y += fall * d.v; d.x += fall * d.v * slant;
        if (d.y > H) { d.y = rnd(-40, 0); d.x = rnd(-W * .1, W * 1.1); }
        const L = (12 + 16 * n) * d.l * Math.min(1, Math.max(.4, H / 500)); g.moveTo(d.x, d.y); g.lineTo(d.x - slant * L, d.y - L);
      }
      g.stroke();
    }
    if (flakes.length) {
      g.fillStyle = "rgba(235,245,255,.75)";
      for (const f of flakes) {
        f.y += (22 + 30 * f.r) * dt; f.x += (Math.sin(t + f.p) * 14 + w.wind * 30) * dt;
        if (f.y > H) { f.y = -4; f.x = rnd(0, W); }
        g.beginPath(); g.arc(f.x, f.y, f.r, 0, 6.283); g.fill();
      }
    }
    if (motes.length) {
      g.fillStyle = "rgba(235,190,125,.75)";
      for (const m of motes) { m.x += (60 + 80 * n) * m.v * dt * (w.wind < 0 ? -1 : 1); m.y += Math.sin(t * 2 + m.x * .01) * 6 * dt;
        if (m.x > W + 5) m.x = -5; if (m.x < -5) m.x = W + 5; g.fillRect(m.x, m.y, m.r, m.r); }
    }
    if (k === "thunder") {
      nextStrike -= dt;
      if (nextStrike < 0) { strike(); nextStrike = rnd(3.5, 11) / (.6 + n); }
    }
    if (flash > 0) { g.fillStyle = `rgba(200,220,255,${flash * .28})`; g.fillRect(0, 0, W, H); flash = Math.max(0, flash - dt * 3.2); }
    if (bolt) {
      g.save(); g.globalCompositeOperation = "lighter"; g.shadowColor = "#9fc8ff"; g.shadowBlur = 18;
      g.strokeStyle = `rgba(235,245,255,${bolt.life})`; g.lineWidth = 2.2; g.beginPath();
      bolt.pts.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y));
      for (const [[a, b], [c, d]] of bolt.branches) { g.moveTo(a, b); g.lineTo(c, d); }
      g.stroke(); g.restore(); bolt.life -= dt * 5; if (bolt.life <= 0) bolt = null;
    }
  }

  return {
    enable(ctx) {
      cv = document.createElement("canvas"); cv.id = "wxfx";
      cv.style.cssText = "position:fixed;inset:0;width:100%;height:100%;pointer-events:none;-webkit-mask-image:" + GLASS + ";mask-image:" + GLASS;
      ctx.renderer.domElement.after(cv); g = cv.getContext("2d");
      addEventListener("resize", size); size();
    },
    disable() { removeEventListener("resize", size); cv && cv.remove(); cv = g = null; },
    set(ctx, d) {
      w = Object.assign({kind: "clear", intensity: .3, wind: 0, day: true}, d || {});
      w.intensity = Math.max(0, Math.min(1, +w.intensity || 0)); w.wind = Math.max(-1, Math.min(1, +w.wind || 0));
      seed();
    },
    frame(ctx, t, dt) {
      if (!g) return false;
      draw(t, dt);
      return drops.length > 0 || flakes.length > 0 || !!bolt || flash > 0;   // precipitation wants full frame rate
    },
  };
})());
